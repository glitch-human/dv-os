#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/os-meta.conf"

BUILD_DIR="/tmp/dv-build"
WORK_DIR="/tmp/archiso-work"
OUT_DIR="$SCRIPT_DIR/out"

rm -rf "$BUILD_DIR" "$WORK_DIR"
mkdir -p "$OUT_DIR"

pacman -Syu --noconfirm archiso curl
cp -r /usr/share/archiso/configs/releng "$BUILD_DIR"
sed -i "s/iso_name=\"archlinux\"/iso_name=\"dv-os\"/" "$BUILD_DIR/profiledef.sh"

# 1. Inject DV OS identity, scripts, tactical map & UI configs
mkdir -p "$BUILD_DIR/airootfs/etc/dv-os" \
         "$BUILD_DIR/airootfs/usr/local/bin" \
         "$BUILD_DIR/airootfs/opt/dv-sitrep" \
         "$BUILD_DIR/airootfs/etc/skel/.config/i3" \
         "$BUILD_DIR/airootfs/etc/skel/.config/polybar" \
         "$BUILD_DIR/airootfs/etc/skel/.config/kitty" \
         "$BUILD_DIR/airootfs/etc/skel/.local/bin" \
         "$BUILD_DIR/airootfs/etc/NetworkManager/conf.d" \
         "$BUILD_DIR/airootfs/etc/systemd/system/multi-user.target.wants"

cp "$SCRIPT_DIR/os-meta.conf" "$BUILD_DIR/airootfs/etc/dv-os/"
cp "$SCRIPT_DIR/bin/"* "$BUILD_DIR/airootfs/usr/local/bin/"
cp "$SCRIPT_DIR/bin/dv-launcher" "$BUILD_DIR/airootfs/etc/skel/.local/bin/"
cp "$SCRIPT_DIR/modules/dv-sitrep/index.html" "$BUILD_DIR/airootfs/opt/dv-sitrep/"
cp "$SCRIPT_DIR/configs/i3/config" "$BUILD_DIR/airootfs/etc/skel/.config/i3/"
cp "$SCRIPT_DIR/configs/polybar/config.ini" "$BUILD_DIR/airootfs/etc/skel/.config/polybar/"
cp "$SCRIPT_DIR/configs/kitty/kitty.conf" "$BUILD_DIR/airootfs/etc/skel/.config/kitty/"
cp "$SCRIPT_DIR/configs/networkmanager/00-macrandomize.conf" "$BUILD_DIR/airootfs/etc/NetworkManager/conf.d/"
chmod +x "$BUILD_DIR/airootfs/usr/local/bin/"* "$BUILD_DIR/airootfs/etc/skel/.local/bin/"*

echo "$OS_HOST" > "$BUILD_DIR/airootfs/etc/hostname"
cat << META > "$BUILD_DIR/airootfs/etc/os-release"
NAME="$OS_NAME"
PRETTY_NAME="$OS_NAME v$OS_VERSION ($OS_CODENAME)"
ID=$OS_SHORT
ID_LIKE=arch
BUILD_ID=$OS_VERSION-$OS_CODENAME
META

# Auto-start X11 + i3wm on TTY1 login
cat << 'XINIT' > "$BUILD_DIR/airootfs/etc/skel/.xinitrc"
#!/bin/sh
exec i3
XINIT
chmod +x "$BUILD_DIR/airootfs/etc/skel/.xinitrc"

cat << 'PROF' > "$BUILD_DIR/airootfs/etc/skel/.bash_profile"
[[ -f ~/.bashrc ]] && . ~/.bashrc
if [ -z "$DISPLAY" ] && [ "$XDG_VTNR" = 1 ]; then
  exec startx
fi
PROF

# 2. Swap kernel to linux-hardened
sed -i 's/^linux$/linux-hardened/' "$BUILD_DIR/packages.x86_64"
sed -i 's/vmlinuz-linux/vmlinuz-linux-hardened/g' "$BUILD_DIR/efiboot/loader/entries/"*.conf "$BUILD_DIR/syslinux/"*.cfg
sed -i 's/initramfs-linux/initramfs-linux-hardened/g' "$BUILD_DIR/efiboot/loader/entries/"*.conf "$BUILD_DIR/syslinux/"*.cfg

if [ -f "$BUILD_DIR/airootfs/etc/mkinitcpio.d/linux.preset" ]; then
  mv "$BUILD_DIR/airootfs/etc/mkinitcpio.d/linux.preset" "$BUILD_DIR/airootfs/etc/mkinitcpio.d/linux-hardened.preset"
  sed -i 's/vmlinuz-linux/vmlinuz-linux-hardened/g' "$BUILD_DIR/airootfs/etc/mkinitcpio.d/linux-hardened.preset"
  sed -i 's/initramfs-linux/initramfs-linux-hardened/g' "$BUILD_DIR/airootfs/etc/mkinitcpio.d/linux-hardened.preset"
fi

# 3. Attach BlackArch repository to pacman.conf
curl -s https://blackarch.org -o /tmp/strap.sh
chmod +x /tmp/strap.sh
/tmp/strap.sh || true
cp /etc/pacman.conf "$BUILD_DIR/pacman.conf"

# 4. Add Hardening, C2 UI, Intel GPU drivers, Satellite GIS & Ethical OSINT tools
cat << PKGS >> "$BUILD_DIR/packages.x86_64"
linux-hardened-headers
ufw
firejail
dnscrypt-proxy
networkmanager
xorg-server
xorg-xinit
mesa
vulkan-intel
i3-wm
polybar
rofi
kitty
ttf-jetbrains-mono-nerd
chromium
firefox
qgis
nmap
wireshark-qt
perl-image-exiftool
whois
bind
mtr
theharvester
qgroundcontrol
gqrx
rtl-sdr
kismet
python-pymavlink
archinstall
PKGS

# 5. Fast ZSTD compression so ISO builds in ~1 minute
sed -i "s/-Xbcj x86/-Xcompression-level 3/" "$BUILD_DIR/profiledef.sh" || true

# 6. Enable security & network services automatically
ln -sf /usr/lib/systemd/system/ufw.service "$BUILD_DIR/airootfs/etc/systemd/system/multi-user.target.wants/ufw.service"
ln -sf /usr/lib/systemd/system/dnscrypt-proxy.service "$BUILD_DIR/airootfs/etc/systemd/system/multi-user.target.wants/dnscrypt-proxy.service"
ln -sf /usr/lib/systemd/system/NetworkManager.service "$BUILD_DIR/airootfs/etc/systemd/system/multi-user.target.wants/NetworkManager.service"

mkarchiso -v -w "$WORK_DIR" -o "$OUT_DIR" "$BUILD_DIR"
