#!/bin/bash
# Runs inside ubuntu:20.04 (GCC 9, same major as the 9.2.0 the running kernel was built with).
set -euxo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq --no-install-recommends build-essential gcc-aarch64-linux-gnu \
    bc bison flex libssl-dev python2 python3 perl git cpio kmod ca-certificates lz4 xz-utils
ln -sf /usr/bin/python2 /usr/bin/python
git config --global --add safe.directory '*'

cd /w/kernel
export ARCH=arm64 SUBARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu-
aarch64-linux-gnu-gcc --version | head -1

python3 /w/ksu/apply_ksu.py /w/kernel

make exynos9810-star2lte_defconfig
scripts/config --set-str LOCALVERSION "-Endurance-Kernel-S9+-2.0.27-KSUN" --enable KSU
make olddefconfig
touch .scmversion
grep -E "CONFIG_KSU|CONFIG_KPROBES|CONFIG_LOCALVERSION=|CONFIG_MODULES[= ]" .config || true
grep -q '^CONFIG_KSU=y' .config
grep -q '^CONFIG_KSU_MANUAL_HOOK=y' .config

# KernelSU's Kbuild rewrites a few kernel files (path_umount, seccomp filter_count,
# selinux_cred/selinux_inode) when it is first parsed. Do that before anything else is compiled.
make -j"$(nproc)" prepare scripts
make -j"$(nproc)" drivers/kernelsu/ 2>&1 | tee /w/out/ksu.log
git status --short | head -40

make -j"$(nproc)" 2>&1 | tee /w/out/build.log | grep -v -E '^\s+(CC|LD|AR|AS|HOSTCC|HOSTLD|CHK|UPD|GEN|DTC|OBJCOPY|WRAP|INSTALL|SHIPPED|LEX|YACC|MKELF|VDSO[A-Z]*|SORTEX|SYSMAP|KSYM|MODPOST|GZIP|LDS|CALL|TIMEC|PERLASM|CPP|CONMK|LOGO|BC|UNROLL|TABLE|MKCAP|EXPORTS|NM)\b' || true
test -f arch/arm64/boot/Image

cp arch/arm64/boot/Image /w/out/Image
cp arch/arm64/boot/dtb.img /w/out/dtb.img 2>/dev/null || true
cp .config /w/out/config
cp System.map /w/out/System.map
strings arch/arm64/boot/Image | grep -m1 "Linux version" | tee /w/out/version.txt
git diff > /w/out/kernel.diff
sha256sum /w/out/Image | tee /w/out/Image.sha256
chmod -R a+rwX /w/out
