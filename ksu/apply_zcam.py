#!/usr/bin/env python3
"""Inject the zcam virtual-camera hook into the kernel tree (run by build-q.sh).

Usage: apply_zcam.py <kernel_dir>

- copies zcam.c / Makefile / Kconfig -> drivers/misc/zcam/
- copies zcam.h -> include/linux/zcam.h
- wires drivers/misc/{Kconfig,Makefile}
- inserts zcam_vb2_hook(vb, state) into vb2_buffer_done()

Idempotent: safe to run twice.
"""
import os
import sys
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(os.path.dirname(HERE), "zcam")   # <repo>/zcam


def read(p):
    with open(p, "r", encoding="utf-8", errors="surrogateescape") as f:
        return f.read()


def write(p, s):
    with open(p, "w", encoding="utf-8", errors="surrogateescape") as f:
        f.write(s)


def main():
    kdir = sys.argv[1]
    dst = os.path.join(kdir, "drivers", "misc", "zcam")
    os.makedirs(dst, exist_ok=True)
    for fn in ("zcam.c", "Makefile", "Kconfig"):
        shutil.copyfile(os.path.join(SRC, fn), os.path.join(dst, fn))
    shutil.copyfile(os.path.join(SRC, "zcam.h"),
                    os.path.join(kdir, "include", "linux", "zcam.h"))

    # drivers/misc/Kconfig: source our Kconfig before the closing endmenu
    kc = os.path.join(kdir, "drivers", "misc", "Kconfig")
    s = read(kc)
    if "drivers/misc/zcam/Kconfig" not in s:
        line = 'source "drivers/misc/zcam/Kconfig"\n'
        idx = s.rfind("endmenu")
        assert idx != -1, "no endmenu in drivers/misc/Kconfig"
        s = s[:idx] + line + s[idx:]
        write(kc, s)
        print("patched drivers/misc/Kconfig")

    # drivers/misc/Makefile: build the subdir
    mk = os.path.join(kdir, "drivers", "misc", "Makefile")
    s = read(mk)
    if "CONFIG_ZCAM" not in s:
        if not s.endswith("\n"):
            s += "\n"
        s += "obj-$(CONFIG_ZCAM) += zcam/\n"
        write(mk, s)
        print("patched drivers/misc/Makefile")

    # videobuf2-core.c: include + hook call
    vb = os.path.join(kdir, "drivers", "media", "v4l2-core", "videobuf2-core.c")
    s = read(vb)
    if "zcam_vb2_hook" not in s:
        inc_anchor = "#include <media/videobuf2-core.h>\n"
        assert inc_anchor in s, "videobuf2-core.c include anchor not found"
        s = s.replace(inc_anchor, inc_anchor + "#include <linux/zcam.h>\n", 1)

        hook_anchor = ('\tdprintk(4, "done processing on buffer %d, state: %d\\n",\n'
                       '\t\t\tvb->index, state);\n')
        assert hook_anchor in s, "videobuf2-core.c dprintk anchor not found"
        s = s.replace(hook_anchor,
                      hook_anchor + "\n\tzcam_vb2_hook(vb, state);\n", 1)
        write(vb, s)
        print("patched drivers/media/v4l2-core/videobuf2-core.c")
    print("apply_zcam: done")


if __name__ == "__main__":
    main()
