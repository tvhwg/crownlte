#!/usr/bin/env python3
"""Inject the zmic virtual-microphone hook into the kernel tree (run by build-q.sh).

Usage: apply_zmic.py <kernel_dir>

- copies zmic.c / Makefile / Kconfig -> drivers/misc/zmic/
- copies zmic.h -> include/linux/zmic.h
- wires drivers/misc/{Kconfig,Makefile}
- inserts zmic_pcm_hook(substream, buf, bytes) into snd_pcm_lib_read_transfer()
  (sound/core/pcm_lib.c), after the capture bytes are copied to userspace.

Idempotent: safe to run twice.
"""
import os
import sys
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(os.path.dirname(HERE), "zmic")   # <repo>/zmic


def read(p):
    with open(p, "r", encoding="utf-8", errors="surrogateescape") as f:
        return f.read()


def write(p, s):
    with open(p, "w", encoding="utf-8", errors="surrogateescape") as f:
        f.write(s)


def main():
    kdir = sys.argv[1]
    dst = os.path.join(kdir, "drivers", "misc", "zmic")
    os.makedirs(dst, exist_ok=True)
    for fn in ("zmic.c", "Makefile", "Kconfig"):
        shutil.copyfile(os.path.join(SRC, fn), os.path.join(dst, fn))
    shutil.copyfile(os.path.join(SRC, "zmic.h"),
                    os.path.join(kdir, "include", "linux", "zmic.h"))

    # drivers/misc/Kconfig: source our Kconfig before the closing endmenu
    kc = os.path.join(kdir, "drivers", "misc", "Kconfig")
    s = read(kc)
    if "drivers/misc/zmic/Kconfig" not in s:
        line = 'source "drivers/misc/zmic/Kconfig"\n'
        idx = s.rfind("endmenu")
        assert idx != -1, "no endmenu in drivers/misc/Kconfig"
        s = s[:idx] + line + s[idx:]
        write(kc, s)
        print("patched drivers/misc/Kconfig")

    # drivers/misc/Makefile: build the subdir
    mk = os.path.join(kdir, "drivers", "misc", "Makefile")
    s = read(mk)
    if "CONFIG_ZMIC" not in s:
        if not s.endswith("\n"):
            s += "\n"
        s += "obj-$(CONFIG_ZMIC) += zmic/\n"
        write(mk, s)
        print("patched drivers/misc/Makefile")

    # sound/core/pcm_lib.c: include + hook call at the end of the capture transfer
    pl = os.path.join(kdir, "sound", "core", "pcm_lib.c")
    s = read(pl)
    if "zmic_pcm_hook" not in s:
        inc_anchor = "#include <sound/pcm_params.h>\n"
        if inc_anchor not in s:
            inc_anchor = "#include <sound/pcm.h>\n"
        assert inc_anchor in s, "pcm_lib.c include anchor not found"
        s = s.replace(inc_anchor, inc_anchor + "#include <linux/zmic.h>\n", 1)

        # The unique tail of snd_pcm_lib_read_transfer(): add the hook before return.
        hook_anchor = (
            "\t\tif (copy_to_user(buf, hwbuf, frames_to_bytes(runtime, frames)))\n"
            "\t\t\treturn -EFAULT;\n"
            "\t}\n"
            "\treturn 0;\n")
        assert hook_anchor in s, "pcm_lib.c read_transfer anchor not found"
        s = s.replace(
            hook_anchor,
            "\t\tif (copy_to_user(buf, hwbuf, frames_to_bytes(runtime, frames)))\n"
            "\t\t\treturn -EFAULT;\n"
            "\t}\n"
            "\tzmic_pcm_hook(substream, buf, frames_to_bytes(runtime, frames));\n"
            "\treturn 0;\n", 1)
        write(pl, s)
        print("patched sound/core/pcm_lib.c")
    print("apply_zmic: done")


if __name__ == "__main__":
    main()
