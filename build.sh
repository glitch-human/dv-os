#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/os-meta.conf"

BUILD_DIR="/tmp/dv-build"
WORK_DIR="/tmp/archiso-work"
OUT_DIR="$SCRIPT_DIR/out"

rm -rf "$BUILD_DIR" "$WORK_DIR"
mkdir -p "$OUT_DIR"

pacman -Syu --noconfirm archiso
cp -r /usr/share/archiso/configs/releng "$BUILD_DIR"

# 1. Inject DV OS identity & custom scripts
mkdir -p "$BUILD_DIR/airootfs/etc/dv-os" \
         "$BUILD_DIR/airootfs/usr/local/bin" \
         "$BUILD_DIR/airootfs/etc/NetworkManager/conf.d" \
         "$BUILD_DIR/airootfs/etc/systemd/system/multi-user.target.wants"

cp "$SCRIPT_DIR/os-meta.conf" "$BUILD_DIR/airootfs/etc/dv-os/"
cp "$SCRIPT_DIR/bin/"* "$BUILD_DIR/airootfs/usr/local/bin/"
cp "$SCRIPT_DIR/configs/networkmanager/00-macrandomize.conf" "$BUILD_DIR/airootfs/etc/NetworkManager/conf.d/"
chmod +x "$BUILD_DIR/airootfs/usr/local/bin/"*

echo "$OS_HOST" > "$BUILD_DIR/airootfs/etc/hostname"

cat << META > "$BUILD_DIR/airootfs/etc/os-release"
NAME="$OS_NAME"
PRETTY_NAME="$OS_NAME v$OS_VERSION ($OS_CODENAME)"
ID=$OS_SHORT
ID_LIKE=arch
BUILD_ID=$OS_VERSION-$OS_CODENAME
META

# 2. Swap default linux kernel for linux-hardened across packages, presets, and bootloaders
sed -i 's/^linux$/linux-hardened/' "$BUILD_DIR/packages.x86_64"
sed -i 's/vmlinuz-linux/vmlinuz-linux-hardened/g' "$BUILD_DIR/efiboot/loader/entries/"*.conf "$BUILD_DIR/syslinux/"*.cfg
sed -i 's/initramfs-linux/initramfs-linux-hardened/g' "$BUILD_DIR/efiboot/loader/entries/"*.conf "$BUILD_DIR/syslinux/"*.cfg

if [ -f "$BUILD_DIR/airootfs/etc/mkinitcpio.d/linux.preset" ]; then
  mv "$BUILD_DIR/airootfs/etc/mkinitcpio.d/linux.preset" "$BUILD_DIR/airootfs/etc/mkinitcpio.d/linux-hardened.preset"
  sed -i 's/vmlinuz-linux/vmlinuz-linux-hardened/g' "$BUILD_DIR/airootfs/etc/mkinitcpio.d/linux-hardened.preset"
  sed -i 's/initramfs-linux/initramfs-linux-hardened/g' "$BUILD_DIR/airootfs/etc/mkinitcpio.d/linux-hardened.preset"
fi

# 3. Add security & networking packages
cat << PKGS >> "$BUILD_DIR/packages.x86_64"
linux-hardened-headers
ufw
firejail
dnscrypt-proxy
networkmanager
PKGS

# 4. Enable security & network services on boot
ln -sf /usr/lib/systemd/system/ufw.service "$BUILD_DIR/airootfs/etc/systemd/system/multi-user.target.wants/ufw.service"
ln -sf /usr/lib/systemd/system/dnscrypt-proxy.service "$BUILD_DIR/airootfs/etc/systemd/system/multi-user.target.wants/dnscrypt-proxy.service"
ln -sf /usr/lib/systemd/system/NetworkManager.service "$BUILD_DIR/airootfs/etc/systemd/system/multi-user.target.wants/NetworkManager.service"

# 5. Compile the bootable ISO
mkarchiso -v -w "$WORK_DIR" -o "$OUT_DIR" "$BUILD_DIR"
