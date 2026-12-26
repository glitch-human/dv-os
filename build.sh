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

# 1. Custom ISO name & clean ZSTD compression
sed -i 's/iso_name="archlinux"/iso_name="dv-os"/' "$BUILD_DIR/profiledef.sh"
sed -i "s/^airootfs_image_tool_options=.*/airootfs_image_tool_options=('-comp' 'zstd' '-Xcompression-level' '3')/" "$BUILD_DIR/profiledef.sh"

# 2. Inject DV OS identity, scripts, tactical map & UI configs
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
mkdir -p "$BUILD_DIR/airootfs/opt/dv-sitrep/vendor"
curl -fsSL https://unpkg.com/leaflet@1.9.4/dist/leaflet.js  -o "$BUILD_DIR/airootfs/opt/dv-sitrep/vendor/leaflet.js"  || true
curl -fsSL https://unpkg.com/leaflet@1.9.4/dist/leaflet.css -o "$BUILD_DIR/airootfs/opt/dv-sitrep/vendor/leaflet.css" || true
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

cat << 'XINIT' > "$BUILD_DIR/airootfs/etc/skel/.xinitrc"
#!/bin/sh
exec dbus-launch --exit-with-session i3
XINIT
chmod +x "$BUILD_DIR/airootfs/etc/skel/.xinitrc"

cat << 'PROF' > "$BUILD_DIR/airootfs/etc/skel/.bash_profile"
[[ -f ~/.bashrc ]] && . ~/.bashrc
if [ -z "$DISPLAY" ] && [ "$XDG_VTNR" = 1 ]; then
  exec startx
fi
PROF

# === ROOT HOME FIX (live ISO logs in as root) ===
mkdir -p "$BUILD_DIR/airootfs/root/.config/i3" \
         "$BUILD_DIR/airootfs/root/.config/polybar" \
         "$BUILD_DIR/airootfs/root/.config/kitty" \
         "$BUILD_DIR/airootfs/root/.local/bin" \
         "$BUILD_DIR/airootfs/root/.config/xfce4/xfconf/xfce-perchannel-xml"

cp "$SCRIPT_DIR/configs/i3/config"          "$BUILD_DIR/airootfs/root/.config/i3/"
cp "$SCRIPT_DIR/configs/polybar/config.ini" "$BUILD_DIR/airootfs/root/.config/polybar/"
cp "$SCRIPT_DIR/configs/kitty/kitty.conf"   "$BUILD_DIR/airootfs/root/.config/kitty/"
cp "$SCRIPT_DIR/bin/dv-launcher"            "$BUILD_DIR/airootfs/root/.local/bin/"
chmod +x "$BUILD_DIR/airootfs/root/.local/bin/"*

cat << 'ROOTXINIT' > "$BUILD_DIR/airootfs/root/.xinitrc"
#!/bin/sh
exec dbus-launch --exit-with-session i3
ROOTXINIT
chmod +x "$BUILD_DIR/airootfs/root/.xinitrc"

cat << 'ROOTPROF' > "$BUILD_DIR/airootfs/root/.bash_profile"
[[ -f ~/.bashrc ]] && . ~/.bashrc
if [ -z "$DISPLAY" ] && [ "$XDG_VTNR" = 1 ]; then
  exec startx
fi
ROOTPROF

# Disable thumbnailers (fixes CPU spike when opening thunar/Files)
cat << 'XFTHUNAR' > "$BUILD_DIR/airootfs/root/.config/xfce4/xfconf/xfce-perchannel-xml/thunar.xml"
<?xml version="1.0" encoding="UTF-8"?>
<channel name="thunar" version="1.0">
  <property name="misc-thumbnail-mode" type="string" value="THUNAR_THUMBNAIL_MODE_NEVER"/>
</channel>
XFTHUNAR

mkdir -p "$BUILD_DIR/airootfs/etc/xdg/tumbler"
cat << 'TUMBLER' > "$BUILD_DIR/airootfs/etc/xdg/tumbler/tumbler.rc"
[DesktopThumbnailer-1]
Disabled=true
[FontThumbnailer-1]
Disabled=true
[GstThumbnailer-1]
Disabled=true
[JpegThumbnailer-1]
Disabled=true
[PixbufThumbnailer-1]
Disabled=true
[RawThumbnailer-1]
Disabled=true
[FFmpegThumbnailer-1]
Disabled=true
[PopplerThumbnailer-1]
Disabled=true
[ODFThumbnailer-1]
Disabled=true
TUMBLER
# === END ROOT HOME FIX ===

# 3. Swap kernel to linux-hardened
sed -i 's/^linux$/linux-hardened/' "$BUILD_DIR/packages.x86_64"
sed -i 's/vmlinuz-linux/vmlinuz-linux-hardened/g' "$BUILD_DIR/efiboot/loader/entries/"*.conf "$BUILD_DIR/syslinux/"*.cfg
sed -i 's/initramfs-linux/initramfs-linux-hardened/g' "$BUILD_DIR/efiboot/loader/entries/"*.conf "$BUILD_DIR/syslinux/"*.cfg

if [ -f "$BUILD_DIR/airootfs/etc/mkinitcpio.d/linux.preset" ]; then
  mv "$BUILD_DIR/airootfs/etc/mkinitcpio.d/linux.preset" "$BUILD_DIR/airootfs/etc/mkinitcpio.d/linux-hardened.preset"
  sed -i 's/vmlinuz-linux/vmlinuz-linux-hardened/g' "$BUILD_DIR/airootfs/etc/mkinitcpio.d/linux-hardened.preset"
  sed -i 's/initramfs-linux/initramfs-linux-hardened/g' "$BUILD_DIR/airootfs/etc/mkinitcpio.d/linux-hardened.preset"
fi

# 4. Add verified packages (DV-MAP, RF/Drone, OSINT & C2 UI)
cat << PKGS >> "$BUILD_DIR/packages.x86_64"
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
nmap
wireshark-cli
perl-image-exiftool
whois
bind
mtr
python-pip
gpsd
archinstall
dbus
thunar
pavucontrol
pipewire
pipewire-pulse
pipewire-alsa
wireplumber
PKGS

# 5. Clean pacman cache before building so disk space stays high
pacman -Scc --noconfirm

# 6. Enable security & network services automatically
ln -sf /usr/lib/systemd/system/ufw.service "$BUILD_DIR/airootfs/etc/systemd/system/multi-user.target.wants/ufw.service"
ln -sf /usr/lib/systemd/system/dnscrypt-proxy.service "$BUILD_DIR/airootfs/etc/systemd/system/multi-user.target.wants/dnscrypt-proxy.service"
ln -sf /usr/lib/systemd/system/NetworkManager.service "$BUILD_DIR/airootfs/etc/systemd/system/multi-user.target.wants/NetworkManager.service"

mkarchiso -v -w "$WORK_DIR" -o "$OUT_DIR" "$BUILD_DIR"
