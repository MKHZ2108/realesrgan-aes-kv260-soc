#!/usr/bin/env bash
# Build script for PetaLinux 2025.2 Kiểu 1 (FAT32 4 boot files) on KV260
# Reuses ~/kv260_peta/kv260_ai warm sstate/downloads cache (~12.1 GB).
set -euo pipefail

PETA_SETTINGS="${PETA_SETTINGS:-$HOME/tools/petalinux/2025.2/settings.sh}"
WORK_DIR="${WORK_DIR:-$HOME/kv260_peta}"
PROJ_DIR="${PROJ_DIR:-$WORK_DIR/kv260_ai}"
BACKUP_DIR="${BACKUP_DIR:-$WORK_DIR/project-spec-before-realesrgan-kieu1}"
XSA_PATH="${XSA_PATH:-$HOME/kv260_transfer/realesrgan_aes_soc_wrapper.xsa}"
DTSI_SRC="${DTSI_SRC:-$HOME/kv260_transfer/system-user.dtsi}"
OUT_DIR="${OUT_DIR:-$HOME/kv260_transfer/sd_boot_files}"

if [ -d "$WORK_DIR/host-libs" ]; then
    export LIBRARY_PATH="$WORK_DIR/host-libs${LIBRARY_PATH:+:$LIBRARY_PATH}"
    export BB_ENV_PASSTHROUGH_ADDITIONS="${BB_ENV_PASSTHROUGH_ADDITIONS:-} LIBRARY_PATH"
fi

# shellcheck disable=SC1090
source "$PETA_SETTINGS"

if [ ! -f "$XSA_PATH" ]; then
    echo "ERROR: XSA not found at $XSA_PATH"
    exit 1
fi
if [ ! -d "$PROJ_DIR/project-spec" ]; then
    echo "ERROR: Existing PetaLinux project not found at $PROJ_DIR"
    exit 1
fi

mkdir -p "$OUT_DIR"

if [ ! -e "$BACKUP_DIR" ]; then
    echo ">>> Backing up project-spec -> $BACKUP_DIR"
    cp -a "$PROJ_DIR/project-spec" "$BACKUP_DIR"
fi

cd "$PROJ_DIR"

echo ">>> Switching project from overlay mode to flat DT + initrd Kiểu 1..."
BSP_CONF="project-spec/meta-user/conf/petalinuxbsp.conf"
if [ -f "$BSP_CONF" ]; then
    sed -i '/fpga-overlay/d' "$BSP_CONF"
fi

if [ -d "project-spec/meta-user/recipes-firmware/full-project-hw" ]; then
    rm -rf "project-spec/meta-user/recipes-firmware/full-project-hw"
fi

USER_RFS="project-spec/meta-user/conf/user-rootfsconfig"
if [ -f "$USER_RFS" ]; then
    sed -i '/CONFIG_full-project-hw/d' "$USER_RFS"
fi

CFG_FILE="project-spec/configs/config"
set_cfg_val() {
    python3 - "$CFG_FILE" "$1" "$2" << 'PYEOF'
import re, sys
path, key, val = sys.argv[1], sys.argv[2], sys.argv[3]
lines = open(path, "r", encoding="utf-8").read().splitlines(True)
pat = re.compile(rf"^(?:# )?{re.escape(key)}(?:=.*| is not set)\r?\n?$")
out = [l for l in lines if not pat.match(l)]
out.append(f"{key}={val}\n")
open(path, "w", encoding="utf-8").writelines(out)
PYEOF
}
unset_cfg_val() {
    python3 - "$CFG_FILE" "$1" << 'PYEOF'
import re, sys
path, key = sys.argv[1], sys.argv[2]
lines = open(path, "r", encoding="utf-8").read().splitlines(True)
pat = re.compile(rf"^(?:# )?{re.escape(key)}(?:=.*| is not set)\r?\n?$")
out = [l for l in lines if not pat.match(l)]
out.append(f"# {key} is not set\n")
open(path, "w", encoding="utf-8").writelines(out)
PYEOF
}

echo ">>> Importing hardware description: $XSA_PATH"
petalinux-config --get-hw-description="$XSA_PATH" --silentconfig

echo ">>> Configuring INITRD + flat DT + clk_ignore_unused..."
set_cfg_val "CONFIG_SUBSYSTEM_ROOTFS_INITRD" "y"
unset_cfg_val "CONFIG_SUBSYSTEM_ROOTFS_INITRAMFS"
unset_cfg_val "CONFIG_SUBSYSTEM_ROOTFS_EXT4"
unset_cfg_val "CONFIG_SUBSYSTEM_DTB_OVERLAY"
set_cfg_val "CONFIG_SUBSYSTEM_BOOTARGS_AUTO" "y"
set_cfg_val "CONFIG_SUBSYSTEM_EXTRA_BOOTARGS" '"clk_ignore_unused"'
petalinux-config --silentconfig

echo ">>> Copying system-user.dtsi (with UART1, SD1, GEM3, AFI, PL clocks, DDR pool)..."
DTSI_DST="project-spec/meta-user/recipes-bsp/device-tree/files/system-user.dtsi"
mkdir -p "$(dirname "$DTSI_DST")"
cp -f "$DTSI_SRC" "$DTSI_DST"

echo ">>> Enabling Python 3 stdlib + devmem2 in rootfs..."
touch "$USER_RFS"
for pkg in CONFIG_python3 CONFIG_python3-modules CONFIG_devmem2; do
    grep -qxF "$pkg" "$USER_RFS" || echo "$pkg" >> "$USER_RFS"
done

ROOTFS_CFG="project-spec/configs/rootfs_config"
sed -i '/CONFIG_full-project-hw/d' "$ROOTFS_CFG" || true
for pkg in CONFIG_python3 CONFIG_python3-modules CONFIG_devmem2 CONFIG_imagefeature-debug-tweaks CONFIG_imagefeature-auto-serial-console; do
    python3 - "$ROOTFS_CFG" "$pkg" << 'PYEOF'
import re, sys
path, key = sys.argv[1], sys.argv[2]
lines = open(path, "r", encoding="utf-8").read().splitlines(True)
pat = re.compile(rf"^(?:# )?{re.escape(key)}(?:=.*| is not set)\r?\n?$")
out = [l for l in lines if not pat.match(l)]
out.append(f"{key}=y\n")
open(path, "w", encoding="utf-8").writelines(out)
PYEOF
done
petalinux-config -c rootfs --silentconfig

echo ">>> Cleaning stale XSA-dependent XSCT workspaces before building..."
for comp in fsbl-firmware pmu-firmware device-tree bitstream-extraction; do
    petalinux-build -c "$comp" -x cleansstate || true
done

echo ">>> Building PetaLinux images (kernel + dtb + rootfs + bootloaders)..."
petalinux-build

echo ">>> Packaging BOOT.BIN with FSBL + PMUFW + Bitstream + U-Boot..."
echo ">>> Updating images/linux/system.bit from fresh XSA bitstream before packaging..."
DEPLOY_BIT="build/tmp/deploy/images/zynqmp-generic-xck26/download-zynqmp-generic-xck26.bit"
if [ -f "$DEPLOY_BIT" ]; then
    cp -fL "$DEPLOY_BIT" images/linux/system.bit
else
    python3 - "$XSA_PATH" "images/linux/system.bit" << 'PYEOF'
import sys, zipfile
xsa, dst = sys.argv[1], sys.argv[2]
with zipfile.ZipFile(xsa, "r") as zf:
    bits = [n for n in zf.namelist() if n.endswith(".bit")]
    assert bits, "No .bit in XSA"
    with open(dst, "wb") as f:
        f.write(zf.read(bits[0]))
PYEOF
fi
BIT_FILE="images/linux/system.bit"

petalinux-package boot \
    --fsbl images/linux/zynqmp_fsbl.elf \
    --pmufw images/linux/pmufw.elf \
    --fpga "$BIT_FILE" \
    --u-boot images/linux/u-boot.elf \
    --force

echo ">>> Generating KV260 Type-1 boot.scr (loads system.bit + boots image.ub)..."
MKIMAGE="$(find "$HOME/tools/petalinux/2025.2" "$PROJ_DIR/build/tmp/sysroots-components" -name mkimage -type f 2>/dev/null | head -n 1 || true)"
if [ -z "$MKIMAGE" ]; then
    MKIMAGE="$(command -v mkimage || true)"
fi
if [ -z "$MKIMAGE" ]; then
    echo "ERROR: mkimage tool not found!"
    exit 1
fi

BOOT_CMD="$HOME/kv260_transfer/boot.cmd.kieu1"
cat > "$BOOT_CMD" << 'EOF'
# Kria KV260 Type-1 FAT32 Auto-Boot Script (Real-ESRGAN x2plus + AES-256-GCM)
setenv fdt_high 0x7FFFFFFF
setenv initrd_high 0x7FFFFFFF
for boot_target in ${boot_targets}; do
	echo "Scanning ${boot_target} for Real-ESRGAN Type-1 boot files..."
	if test "${boot_target}" = "mmc0" || test "${boot_target}" = "mmc1" || test "${boot_target}" = "usb0" || test "${boot_target}" = "usb1"; then
		if test -e ${devtype} ${devnum}:${distro_bootpart} /system.bit; then
			echo "Loading FPGA bitstream /system.bit ..."
			fatload ${devtype} ${devnum}:${distro_bootpart} 0x10000000 system.bit
			fpga loadb 0 0x10000000 ${filesize}
		fi
		if test -e ${devtype} ${devnum}:${distro_bootpart} /image.ub; then
			echo "Booting /image.ub ..."
			fatload ${devtype} ${devnum}:${distro_bootpart} 0x10000000 image.ub
			bootm 0x10000000
		fi
	fi
done
EOF

"$MKIMAGE" -c none -A arm -T script -d "$BOOT_CMD" "$OUT_DIR/boot.scr"

echo ">>> Copying 4 Kiểu 1 boot files to $OUT_DIR..."
cp -f images/linux/BOOT.BIN "$OUT_DIR/BOOT.BIN"
cp -f images/linux/image.ub "$OUT_DIR/image.ub"
cp -f "$BIT_FILE" "$OUT_DIR/system.bit"

ls -lh "$OUT_DIR"
sha256sum "$OUT_DIR"/*
echo ">>> PETALINUX KIỂU 1 BUILD COMPLETE!"
