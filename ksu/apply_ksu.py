#!/usr/bin/env python3
"""Insert the KernelSU-Next manual hooks into the Endurance (Eamo5/starlte) 4.9 tree.

Hook set and placement mirror duhansysl/exynos9810-kernel (DS-ACK), which ships
the same KernelSU-Next v3.1.0-legacy sources on the same Samsung 4.9 base.
Every anchor must match exactly once, otherwise the script aborts.
"""
import sys, os

root = sys.argv[1]
GUARD = "#if defined(CONFIG_KSU) && !defined(CONFIG_KPROBES)\n"


def edit(path, steps, guard=True):
    p = os.path.join(root, path)
    with open(p, encoding="utf-8", errors="surrogateescape", newline="") as f:
        s = f.read()
    if guard and ("ksu_handle_" in s or "kernelsu" in s):
        sys.exit("already patched: " + path)
    for where, anchor, new in steps:
        n = s.count(anchor)
        if n != 1:
            sys.exit("%s: anchor matched %d times: %r" % (path, n, anchor[:70]))
        s = s.replace(anchor, new + anchor if where == "before" else anchor + new)
    with open(p, "w", encoding="utf-8", errors="surrogateescape", newline="") as f:
        f.write(s)
    print("patched", path)


edit("fs/exec.c", [
    ("before",
     "/*\n * sys_execve() executes a new program.\n */\nstatic int do_execveat_common(",
     GUARD +
     "extern bool ksu_execveat_hook __read_mostly;\n"
     "extern int ksu_handle_execveat(int *fd, struct filename **filename_ptr, void *argv,\n"
     "\t\t\tvoid *envp, int *flags);\n"
     "extern int ksu_handle_execveat_sucompat(int *fd, struct filename **filename_ptr,\n"
     "\t\t\t\t void *argv, void *envp, int *flags);\n"
     "#endif\n\n"),
    ("after",
     "\tstruct files_struct *displaced;\n\tint retval;\n",
     "\n" + GUARD +
     "\tif (unlikely(ksu_execveat_hook))\n"
     "\t\tksu_handle_execveat(&fd, &filename, &argv, &envp, &flags);\n"
     "\telse\n"
     "\t\tksu_handle_execveat_sucompat(&fd, &filename, &argv, &envp, &flags);\n"
     "#endif\n"),
])

edit("fs/open.c", [
    ("before",
     "/*\n * access() needs to use the real uid/gid, not the effective uid/gid.\n",
     GUARD +
     "extern int ksu_handle_faccessat(int *dfd, const char __user **filename_user, int *mode,\n"
     "\t\t\t int *flags);\n"
     "#endif\n\n"),
    ("before",
     "\tif (mode & ~S_IRWXO)\t/* where's F_OK, X_OK, W_OK, R_OK? */\n",
     GUARD +
     "\tksu_handle_faccessat(&dfd, &filename, &mode, NULL);\n"
     "#endif\n\n"),
])

edit("fs/read_write.c", [
    ("before",
     "ssize_t vfs_read(struct file *file, char __user *buf, size_t count, loff_t *pos)\n{\n\tssize_t ret;\n",
     GUARD +
     "extern bool ksu_vfs_read_hook __read_mostly;\n"
     "extern int ksu_handle_vfs_read(struct file **file_ptr, char __user **buf_ptr,\n"
     "\t\t\tsize_t *count_ptr, loff_t **pos);\n"
     "#endif\n\n"),
    ("after",
     "ssize_t vfs_read(struct file *file, char __user *buf, size_t count, loff_t *pos)\n{\n\tssize_t ret;\n",
     "\n" + GUARD +
     "\tif (unlikely(ksu_vfs_read_hook))\n"
     "\t\tksu_handle_vfs_read(&file, &buf, &count, &pos);\n"
     "#endif\n"),
])

edit("fs/stat.c", [
    ("before",
     "int vfs_fstatat(int dfd, const char __user *filename, struct kstat *stat,\n\t\tint flag)\n{\n",
     GUARD +
     "extern int ksu_handle_stat(int *dfd, const char __user **filename_user, int *flags);\n"
     "#endif\n\n"),
    ("after",
     "int vfs_fstatat(int dfd, const char __user *filename, struct kstat *stat,\n\t\tint flag)\n{\n"
     "\tstruct path path;\n\tint error = -EINVAL;\n\tunsigned int lookup_flags = 0;\n",
     "\n" + GUARD +
     "\tksu_handle_stat(&dfd, &filename, &flag);\n"
     "#endif\n"),
])

edit("drivers/input/input.c", [
    ("before",
     "static void input_handle_event(struct input_dev *dev,\n",
     GUARD +
     "extern bool ksu_input_hook __read_mostly;\n"
     "extern int ksu_handle_input_handle_event(unsigned int *type, unsigned int *code, int *value);\n"
     "#endif\n\n"),
    ("after",
     "\tint disposition = input_get_disposition(dev, type, code, &value);\n",
     "\n" + GUARD +
     "\tif (unlikely(ksu_input_hook))\n"
     "\t\tksu_handle_input_handle_event(&type, &code, &value);\n"
     "#endif\n"),
])

edit("kernel/reboot.c", [
    ("before",
     "SYSCALL_DEFINE4(reboot, int, magic1, int, magic2, unsigned int, cmd,\n",
     "#ifdef CONFIG_KSU\n"
     "extern int ksu_handle_sys_reboot(int magic1, int magic2, unsigned int cmd, void __user **arg);\n"
     "#endif\n\n"),
    ("after",
     "\t/* We only trust the superuser with rebooting the system. */\n",
     "#ifdef CONFIG_KSU\n"
     "\tif (system_state == SYSTEM_RUNNING) {\n"
     "\t\tksu_handle_sys_reboot(magic1, magic2, cmd, &arg);\n"
     "\t}\n"
     "#endif\n\n"),
])

edit("kernel/sys.c", [
    ("before",
     "SYSCALL_DEFINE3(setresuid, uid_t, ruid, uid_t, euid, uid_t, suid)\n",
     "#ifdef CONFIG_KSU\n"
     "extern int ksu_handle_setresuid(uid_t ruid, uid_t euid, uid_t suid);\n"
     "#endif\n\n"),
    ("after",
     "\tkuid_t kruid, keuid, ksuid;\n",
     "#ifdef CONFIG_KSU\n"
     "\t(void)ksu_handle_setresuid(ruid, euid, suid);\n"
     "#endif\n"),
])

edit("security/selinux/hooks.c", [
    ("after",
     "\tint nosuid = !mnt_may_suid(bprm->file->f_path.mnt);\n\tint rc;\n",
     "\n#ifdef CONFIG_KSU\n"
     "\tstatic u32 ksu_sid;\n"
     "\tchar *secdata;\n"
     "\tint error;\n"
     "\tu32 seclen;\n"
     "#endif\n"),
    ("after",
     "\tif (new_tsec->sid == old_tsec->sid)\n\t\treturn 0; /* No change in credentials */\n",
     "\n#ifdef CONFIG_KSU\n"
     "\tif (!ksu_sid) {\n"
     "\t\tsecurity_secctx_to_secid(\"u:r:su:s0\", strlen(\"u:r:su:s0\"), &ksu_sid);\n"
     "\t}\n"
     "\terror = security_secid_to_secctx(old_tsec->sid, &secdata, &seclen);\n"
     "\tif (!error) {\n"
     "\t\trc = strcmp(\"u:r:init:s0\", secdata);\n"
     "\t\tsecurity_release_secctx(secdata, seclen);\n"
     "\t\tif (rc == 0 && new_tsec->sid == ksu_sid) {\n"
     "\t\t\treturn 0;\n"
     "\t\t}\n"
     "\t}\n"
     "#endif\n"),
])

# KernelSU-Next v3.1.0-legacy only loads its SELinux rules when Android 10+'s
# "/system/bin/init second_stage" is exec'd. Android 9 re-execs "/init" with
# INIT_SECOND_STAGE=true in the environment instead, so the rules were never
# loaded there (su domain had no permissions). Detect the Pie form as well, and
# fall back to the first zygote exec.
edit("KernelSU-Next/kernel/ksud.c", [
    ("before",
     "    if (unlikely(\n            first_zygote &&\n",
     "    /* Android 9: second stage is /init re-exec'd with INIT_SECOND_STAGE=true */\n"
     "    if (unlikely(!init_second_stage_executed && envp &&\n"
     "                 !strcmp(filename->name, \"/init\"))) {\n"
     "        char ebuf[32];\n"
     "        int ei, en = count(*envp, MAX_ARG_STRINGS);\n"
     "        for (ei = 0; ei < en && ei < 128; ei++) {\n"
     "            const char __user *ep = get_user_arg_ptr(*envp, ei);\n"
     "            if (!ep || IS_ERR(ep))\n"
     "                break;\n"
     "            if (strncpy_from_user_nofault(ebuf, ep, sizeof(ebuf)) <= 0)\n"
     "                continue;\n"
     "            ebuf[sizeof(ebuf) - 1] = 0;\n"
     "            if (!strcmp(ebuf, \"INIT_SECOND_STAGE=true\") ||\n"
     "                !strcmp(ebuf, \"INIT_SECOND_STAGE=1\")) {\n"
     "                pr_info(\"/init second stage (env) executed\\n\");\n"
     "                apply_kernelsu_rules();\n"
     "                setup_ksu_cred();\n"
     "                init_second_stage_executed = true;\n"
     "                break;\n"
     "            }\n"
     "        }\n"
     "    }\n\n"),
    ("after",
     "            pr_info(\"exec zygote, /data prepared, second_stage: %d\\n\",\n"
     "                    init_second_stage_executed);\n",
     "            if (!init_second_stage_executed) {\n"
     "                pr_info(\"second stage not seen, applying rules at zygote\\n\");\n"
     "                apply_kernelsu_rules();\n"
     "                setup_ksu_cred();\n"
     "                init_second_stage_executed = true;\n"
     "            }\n"),
], guard=False)

# Build glue: drivers/kernelsu -> ../KernelSU-Next/kernel
p = os.path.join(root, "drivers/Makefile")
with open(p, "a", newline="") as f:
    f.write("\nobj-$(CONFIG_KSU) += kernelsu/\n")
p = os.path.join(root, "drivers/Kconfig")
with open(p, newline="") as f:
    s = f.read()
i = s.rindex("endmenu")
s = s[:i] + 'source "drivers/kernelsu/Kconfig"\n\n' + s[i:]
with open(p, "w", newline="") as f:
    f.write(s)
link = os.path.join(root, "drivers/kernelsu")
if not os.path.lexists(link):
    os.symlink("../KernelSU-Next/kernel", link)

# The vendored KernelSU-Next sits inside the kernel's own git tree, so its Kbuild
# cannot count commits and falls back to version 1. Pin what it really is.
p = os.path.join(root, "KernelSU-Next/kernel/Kbuild")
with open(p, newline="") as f:
    s = f.read()
for a, b in (("KSU_VERSION_FALLBACK := 1\n", "KSU_VERSION_FALLBACK := 33024\n"),
             ("KSU_VERSION_TAG_FALLBACK := v0.0.1\n", "KSU_VERSION_TAG_FALLBACK := v3.1.0\n")):
    if s.count(a) != 1:
        sys.exit("Kbuild: anchor missing: " + a)
    s = s.replace(a, b)
# This tree compiles with -Werror; KernelSU-Next has GCC-only format warnings (it targets clang).
s += chr(10) + "ccflags-y += -Wno-error -Wno-format" + chr(10)
with open(p, "w", newline="") as f:
    f.write(s)
print("done")
