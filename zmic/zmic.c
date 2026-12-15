// SPDX-License-Identifier: GPL-2.0
/*
 * zmic - virtual microphone (capture PCM override).
 *
 * Userspace ABI (/dev/zmic):
 *   ioctl ZMIC_SET_ACTIVE(int)            - 1 = override on, 0 = pass real mic through
 *   ioctl ZMIC_SET_LOG(int)               - 1 = log every capture chunk (rate/ch/format)
 *   ioctl ZMIC_GET_FORMAT(struct zmic_format) - last seen capture rate/channels/format
 *   write(fd, pcm, len)                   - push PCM bytes into the ring (loops via the feeder)
 *
 * The hook (zmic_pcm_hook) runs from snd_pcm_lib_read_transfer(), AFTER the real
 * capture bytes were copied to the user buffer and OUTSIDE the PCM stream
 * spinlock (so copy_to_user + a mutex are safe). When armed it overwrites those
 * bytes with the next slice of the pushed PCM, consumed with a read cursor so the
 * pitch is exact. On underrun it leaves the real bytes (brief real mic) rather
 * than glitching. The feeder must push PCM in the capture format (see GET_FORMAT).
 */
#include <linux/module.h>
#include <linux/miscdevice.h>
#include <linux/fs.h>
#include <linux/uaccess.h>
#include <linux/vmalloc.h>
#include <linux/mutex.h>
#include <linux/ratelimit.h>
#include <linux/kernel.h>
#include <sound/core.h>
#include <sound/pcm.h>
#include <linux/zmic.h>

#define ZMIC_IOC_MAGIC 'M'

struct zmic_format {
	__u32 rate;		/* sample rate, Hz                 */
	__u32 channels;		/* channel count                   */
	__u32 format;		/* snd_pcm_format_t (e.g. S16_LE)  */
	__u32 frame_bytes;	/* bytes per frame (all channels)  */
	__u32 reserved0;
	__u32 reserved1;
};

#define ZMIC_SET_ACTIVE	_IOW(ZMIC_IOC_MAGIC, 1, int)
#define ZMIC_SET_LOG	_IOW(ZMIC_IOC_MAGIC, 2, int)
#define ZMIC_GET_FORMAT	_IOR(ZMIC_IOC_MAGIC, 3, struct zmic_format)

#define ZMIC_CAP (4u * 1024u * 1024u)		/* ring size (~21 s @ 48k stereo s16) */

static DEFINE_MUTEX(zmic_lock);
static int zmic_active;
static int zmic_log;
static u8 *zmic_ring;
static u32 zmic_w, zmic_r, zmic_fill;		/* byte positions / bytes available */
static struct zmic_format zmic_fmt;		/* last seen capture format */

/* ---- the hook, called from snd_pcm_lib_read_transfer() ---- */
void zmic_pcm_hook(struct snd_pcm_substream *substream, void __user *buf,
		   unsigned int bytes)
{
	struct snd_pcm_runtime *rt;
	u32 first;

	if (!substream || !buf || !bytes)
		return;
	if (substream->stream != SNDRV_PCM_STREAM_CAPTURE)
		return;
	rt = substream->runtime;
	if (!rt)
		return;

	WRITE_ONCE(zmic_fmt.rate, rt->rate);
	WRITE_ONCE(zmic_fmt.channels, rt->channels);
	WRITE_ONCE(zmic_fmt.format, (u32)rt->format);
	WRITE_ONCE(zmic_fmt.frame_bytes, rt->frame_bits / 8);

	if (READ_ONCE(zmic_log))
		printk_ratelimited(KERN_INFO
			"zmic: cap rate=%u ch=%u fmt=%d fbytes=%u bytes=%u\n",
			rt->rate, rt->channels, (int)rt->format,
			rt->frame_bits / 8, bytes);

	if (!READ_ONCE(zmic_active))
		return;

	mutex_lock(&zmic_lock);
	if (zmic_ring && zmic_fill >= bytes) {
		first = min(bytes, ZMIC_CAP - zmic_r);		/* up to wrap */
		if (copy_to_user(buf, zmic_ring + zmic_r, first) == 0 &&
		    (bytes == first ||
		     copy_to_user((u8 __user *)buf + first, zmic_ring,
				  bytes - first) == 0)) {
			zmic_r = (zmic_r + bytes) % ZMIC_CAP;
			zmic_fill -= bytes;
		}
	}
	mutex_unlock(&zmic_lock);
}
EXPORT_SYMBOL(zmic_pcm_hook);

/* ---- /dev/zmic ---- */
static long zmic_ioctl(struct file *fp, unsigned int cmd, unsigned long arg)
{
	int v;
	struct zmic_format f;

	switch (cmd) {
	case ZMIC_SET_ACTIVE:
		if (copy_from_user(&v, (void __user *)arg, sizeof(v)))
			return -EFAULT;
		mutex_lock(&zmic_lock);
		WRITE_ONCE(zmic_active, !!v);
		if (!v)					/* disarm -> drop stale PCM */
			zmic_w = zmic_r = zmic_fill = 0;
		mutex_unlock(&zmic_lock);
		return 0;
	case ZMIC_SET_LOG:
		if (copy_from_user(&v, (void __user *)arg, sizeof(v)))
			return -EFAULT;
		WRITE_ONCE(zmic_log, !!v);
		return 0;
	case ZMIC_GET_FORMAT:
		f.rate = READ_ONCE(zmic_fmt.rate);
		f.channels = READ_ONCE(zmic_fmt.channels);
		f.format = READ_ONCE(zmic_fmt.format);
		f.frame_bytes = READ_ONCE(zmic_fmt.frame_bytes);
		f.reserved0 = f.reserved1 = 0;
		if (copy_to_user((void __user *)arg, &f, sizeof(f)))
			return -EFAULT;
		return 0;
	}
	return -ENOTTY;
}

static ssize_t zmic_write(struct file *fp, const char __user *ubuf,
			  size_t len, loff_t *off)
{
	size_t done = 0;

	mutex_lock(&zmic_lock);
	if (!zmic_ring) {
		mutex_unlock(&zmic_lock);
		return -ENOMEM;
	}
	while (done < len && zmic_fill < ZMIC_CAP) {
		u32 space = ZMIC_CAP - zmic_fill;
		u32 chunk = (u32)min_t(size_t, len - done, space);
		u32 first = min(chunk, ZMIC_CAP - zmic_w);

		if (copy_from_user(zmic_ring + zmic_w, ubuf + done, first))
			break;
		if (chunk > first &&
		    copy_from_user(zmic_ring, ubuf + done + first, chunk - first))
			break;
		zmic_w = (zmic_w + chunk) % ZMIC_CAP;
		zmic_fill += chunk;
		done += chunk;
	}
	mutex_unlock(&zmic_lock);
	if (done)
		return done;
	return len ? -EAGAIN : 0;		/* ring full: feeder backs off */
}

static const struct file_operations zmic_fops = {
	.owner		= THIS_MODULE,
	.unlocked_ioctl	= zmic_ioctl,
	.compat_ioctl	= zmic_ioctl,
	.write		= zmic_write,
	.llseek		= noop_llseek,
};

static struct miscdevice zmic_misc = {
	.minor	= MISC_DYNAMIC_MINOR,
	.name	= "zmic",
	.fops	= &zmic_fops,
	.mode	= 0600,
};

static int __init zmic_init(void)
{
	zmic_ring = vmalloc(ZMIC_CAP);
	if (!zmic_ring)
		return -ENOMEM;
	pr_info("zmic: init\n");
	return misc_register(&zmic_misc);
}
device_initcall(zmic_init);
