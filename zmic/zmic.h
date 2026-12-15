/* SPDX-License-Identifier: GPL-2.0 */
/*
 * zmic - virtual microphone capture override hook.
 *
 * zmic_pcm_hook() is called from snd_pcm_lib_read_transfer() for every PCM
 * capture chunk delivered to userspace. When armed from userspace (/dev/zmic)
 * it overwrites the just-read capture bytes with PCM pushed from userspace, so
 * an app (AudioRecord / the audio HAL -> TikTok LIVE) hears our audio instead
 * of the real mic.
 *
 * It lives at the kernel layer for the same reason zcam does: on Android 10 the
 * bionic linker drops appended LOAD segments, so the A9 userspace audio-HAL
 * patch can't be ported; the kernel can rewrite the buffer directly.
 */
#ifndef _LINUX_ZMIC_H
#define _LINUX_ZMIC_H

struct snd_pcm_substream;

#ifdef CONFIG_ZMIC
void zmic_pcm_hook(struct snd_pcm_substream *substream, void __user *buf,
		   unsigned int bytes);
#else
static inline void zmic_pcm_hook(struct snd_pcm_substream *substream,
				 void __user *buf, unsigned int bytes) {}
#endif

#endif /* _LINUX_ZMIC_H */
