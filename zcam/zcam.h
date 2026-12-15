/* SPDX-License-Identifier: GPL-2.0 */
/*
 * zcam - virtual camera frame override hook.
 *
 * zcam_vb2_hook() is called from vb2_buffer_done() for every completed
 * videobuf2 buffer. When armed from userspace (/dev/zcam) it overwrites the
 * matching capture buffer's plane memory with a userspace-supplied frame, so
 * an app (e.g. the camera HAL -> TikTok) sees our video instead of the sensor.
 *
 * This lives at the kernel layer on purpose: the plane memory is ION/dma-buf
 * backed and cannot be written from another userspace process (access_process_vm
 * refuses dma-buf VMAs), but the kernel can write it directly.
 */
#ifndef _LINUX_ZCAM_H
#define _LINUX_ZCAM_H

struct vb2_buffer;

#ifdef CONFIG_ZCAM
void zcam_vb2_hook(struct vb2_buffer *vb, unsigned int state);
#else
static inline void zcam_vb2_hook(struct vb2_buffer *vb, unsigned int state) {}
#endif

#endif /* _LINUX_ZCAM_H */
