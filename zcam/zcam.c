// SPDX-License-Identifier: GPL-2.0
/*
 * zcam - virtual camera frame override.
 *
 * Userspace ABI (/dev/zcam):
 *   ioctl ZCAM_SET_FORMAT(struct zcam_format)  - describe the target buffer + copy sizes
 *   ioctl ZCAM_SET_ACTIVE(int)                 - 1 = override on, 0 = pass real camera through
 *   ioctl ZCAM_SET_LOG(int)                    - 1 = log every capture buffer_done (geometry probe)
 *   write(fd, frame, len)                      - push one frame (len = copy0 [+ copy1])
 *
 * The hook (zcam_vb2_hook) runs from vb2_buffer_done(). It matches a completed
 * CAPTURE buffer against the configured plane lengths and memcpy's the latest
 * pushed frame into the plane kernel mappings. Double-buffered, lock-free read:
 * write() fills the spare buffer then publishes its index atomically.
 */
#include <linux/module.h>
#include <linux/miscdevice.h>
#include <linux/fs.h>
#include <linux/uaccess.h>
#include <linux/vmalloc.h>
#include <linux/slab.h>
#include <linux/atomic.h>
#include <linux/ratelimit.h>
#include <linux/videodev2.h>
#include <media/videobuf2-core.h>
#include <linux/zcam.h>

#define ZCAM_IOC_MAGIC 'Z'

struct zcam_format {
	__u32 num_planes;	/* expected vb->num_planes to match (0 = any)        */
	__u32 p0_len;		/* expected planes[0].length to match (0 = any)      */
	__u32 p1_len;		/* expected planes[1].length to match (0 = any)      */
	__u32 copy0;		/* bytes to copy into plane 0                        */
	__u32 copy1;		/* bytes to copy into plane 1 (0 if single plane)    */
	__u32 reserved;
};

#define ZCAM_SET_FORMAT	_IOW(ZCAM_IOC_MAGIC, 1, struct zcam_format)
#define ZCAM_SET_ACTIVE	_IOW(ZCAM_IOC_MAGIC, 2, int)
#define ZCAM_SET_LOG	_IOW(ZCAM_IOC_MAGIC, 3, int)

static DEFINE_MUTEX(zcam_wlock);		/* serialises writers */
static int zcam_active;
static int zcam_log;
static struct zcam_format zcam_fmt;		/* match + copy sizes */

static u8 *zcam_buf[2];
static u32 zcam_cap;				/* allocation size of each buffer */
static atomic_t zcam_pub = ATOMIC_INIT(-1);	/* published buffer index, -1 = none */
static int zcam_wnext;				/* next buffer index to fill */

/* ---- the hook, called from vb2_buffer_done() ---- */
void zcam_vb2_hook(struct vb2_buffer *vb, unsigned int state)
{
	struct vb2_queue *q;
	u32 i, total = 0;
	int idx;
	const struct zcam_format *f = &zcam_fmt;

	if (state != VB2_BUF_STATE_DONE)
		return;
	q = vb->vb2_queue;
	if (!q)
		return;
	if (q->type != V4L2_BUF_TYPE_VIDEO_CAPTURE &&
	    q->type != V4L2_BUF_TYPE_VIDEO_CAPTURE_MPLANE)
		return;

	for (i = 0; i < vb->num_planes && i < VB2_MAX_PLANES; i++)
		total += vb->planes[i].length;

	if (READ_ONCE(zcam_log)) {
		printk_ratelimited(KERN_INFO
			"zcam: cap q=%p type=%u idx=%u nplanes=%u p0=%u p1=%u total=%u\n",
			q, q->type, vb->index, vb->num_planes,
			vb->planes[0].length,
			vb->num_planes > 1 ? vb->planes[1].length : 0, total);
	}

	if (!READ_ONCE(zcam_active))
		return;
	idx = atomic_read(&zcam_pub);
	if (idx < 0 || !zcam_buf[idx])
		return;

	/* match the configured geometry */
	if (f->num_planes && vb->num_planes != f->num_planes)
		return;
	if (f->p0_len && vb->planes[0].length != f->p0_len)
		return;
	if (f->p1_len && vb->num_planes > 1 && vb->planes[1].length != f->p1_len)
		return;

	if (vb->num_planes >= 2 && f->copy1) {
		void *v0 = vb2_plane_vaddr(vb, 0);
		void *v1 = vb2_plane_vaddr(vb, 1);
		if (v0 && f->copy0 <= vb->planes[0].length)
			memcpy(v0, zcam_buf[idx], f->copy0);
		if (v1 && f->copy1 <= vb->planes[1].length)
			memcpy(v1, zcam_buf[idx] + f->copy0, f->copy1);
	} else {
		void *v0 = vb2_plane_vaddr(vb, 0);
		if (v0 && f->copy0 <= vb->planes[0].length)
			memcpy(v0, zcam_buf[idx], f->copy0);
	}
}
EXPORT_SYMBOL(zcam_vb2_hook);

/* ---- /dev/zcam ---- */
static int zcam_ensure_cap(u32 need)
{
	int i;

	if (need <= zcam_cap)
		return 0;
	for (i = 0; i < 2; i++) {
		u8 *nb = vmalloc(need);
		if (!nb)
			return -ENOMEM;
		vfree(zcam_buf[i]);
		zcam_buf[i] = nb;
	}
	atomic_set(&zcam_pub, -1);
	zcam_cap = need;
	return 0;
}

static long zcam_ioctl(struct file *fp, unsigned int cmd, unsigned long arg)
{
	int v, ret = 0;
	struct zcam_format f;

	switch (cmd) {
	case ZCAM_SET_FORMAT:
		if (copy_from_user(&f, (void __user *)arg, sizeof(f)))
			return -EFAULT;
		mutex_lock(&zcam_wlock);
		ret = zcam_ensure_cap(f.copy0 + f.copy1);
		if (!ret)
			zcam_fmt = f;
		mutex_unlock(&zcam_wlock);
		return ret;
	case ZCAM_SET_ACTIVE:
		if (copy_from_user(&v, (void __user *)arg, sizeof(v)))
			return -EFAULT;
		WRITE_ONCE(zcam_active, !!v);
		return 0;
	case ZCAM_SET_LOG:
		if (copy_from_user(&v, (void __user *)arg, sizeof(v)))
			return -EFAULT;
		WRITE_ONCE(zcam_log, !!v);
		return 0;
	}
	return -ENOTTY;
}

static ssize_t zcam_write(struct file *fp, const char __user *ubuf,
			  size_t len, loff_t *off)
{
	int idx;

	mutex_lock(&zcam_wlock);
	if (!zcam_cap || len > zcam_cap) {
		mutex_unlock(&zcam_wlock);
		return -EINVAL;
	}
	idx = zcam_wnext & 1;
	if (!zcam_buf[idx]) {
		mutex_unlock(&zcam_wlock);
		return -ENOMEM;
	}
	if (copy_from_user(zcam_buf[idx], ubuf, len)) {
		mutex_unlock(&zcam_wlock);
		return -EFAULT;
	}
	atomic_set(&zcam_pub, idx);
	zcam_wnext++;			/* strict alternation: next write -> other buffer */
	mutex_unlock(&zcam_wlock);
	return len;
}

static const struct file_operations zcam_fops = {
	.owner		= THIS_MODULE,
	.unlocked_ioctl	= zcam_ioctl,
	.compat_ioctl	= zcam_ioctl,
	.write		= zcam_write,
	.llseek		= noop_llseek,
};

static struct miscdevice zcam_misc = {
	.minor	= MISC_DYNAMIC_MINOR,
	.name	= "zcam",
	.fops	= &zcam_fops,
	.mode	= 0600,
};

static int __init zcam_init(void)
{
	pr_info("zcam: init\n");
	return misc_register(&zcam_misc);
}
device_initcall(zcam_init);
