#!/usr/bin/env bash
# Build the DV OS installer-only ISO. The installed desktop is deployed by
# dv-install-engine.py from the offline package repository and target overlay.
set -Eeuo pipefail
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
WORK="/tmp/dv-installer-build"
PROFILE="$WORK/profile"
CACHE="$WORK/pkgcache"
REPO="$WORK/repo"
OUT="$SCRIPT_DIR/out"
TARGET="$WORK/target-rootfs"
trap 'rc=$?; echo "DV installer build failed at line $LINENO (exit $rc)" >&2; exit "$rc"' ERR
[[ $EUID -eq 0 ]] || { echo "Run this build inside the privileged Arch container." >&2; exit 1; }
rm -rf "$WORK"
mkdir -p "$PROFILE" "$CACHE" "$REPO" "$TARGET" "$OUT"
pacman -Sy --noconfirm archiso python repo-add
cp -a /usr/share/archiso/configs/releng/. "$PROFILE/"
sed -i 's/iso_name="archlinux"/iso_name="dv-os-installer"/' "$PROFILE/profiledef.sh"
sed -i 's/iso_label=.*/iso_label="DVOS_INSTALLER"/' "$PROFILE/profiledef.sh"
sed -i "s/^airootfs_image_tool_options=.*/airootfs_image_tool_options=(' -comp' 'zstd' '-Xcompression-level' '3')/" "$PROFILE/profiledef.sh"

# Packages needed by the installer environment itself.
cat >> "$PROFILE/packages.x86_64" <<'PKGS'
linux-hardened
linux-firmware
networkmanager
python
xorg-server
xorg-xinit
openbox
chromium
ttf-jetbrains-mono
ttf-dejavu
gtk3
parted
gptfdisk
dosfstools
e2fsprogs
cryptsetup
grub
efibootmgr
arch-install-scripts
mkinitcpio
PKGS

# Complete offline package closure for the installed DV OS.
TARGET_PACKAGES=(
  base linux-hardened linux-firmware grub efibootmgr networkmanager sudo
  python git openssh
  xorg-server xorg-xinit openbox tint2 rofi kitty chromium thunar pcmanfm
  dbus dbus-x11 mesa
  ttf-jetbrains-mono-nerd ttf-dejavu
  ufw firejail dnscrypt-proxy apparmor
  nmap whois bind mtr tcpdump wireshark-cli perl-image-exiftool
  gpsd pavucontrol pipewire pipewire-pulse pipewire-alsa wireplumber
  dosfstools e2fsprogs cryptsetup gptfdisk parted arch-install-scripts
)
pacman -Sw --noconfirm --cachedir "$CACHE" "${TARGET_PACKAGES[@]}"
shopt -s nullglob
PKGS=( "$CACHE"/*.pkg.tar.zst "$CACHE"/*.pkg.tar.xz )
(("${#PKGS[@]}" > 0))
repo-add "$REPO/dv-os.db.tar.gz" "${PKGS[@]}"
mkdir -p "$PROFILE/airootfs/opt/dv-os/repo" "$PROFILE/airootfs/etc/dv-os"
cp -a "$REPO/." "$PROFILE/airootfs/opt/dv-os/repo/"
cat > "$PROFILE/airootfs/etc/dv-os/installer-pacman.conf" <<'PACCONF'
[options]
Architecture = auto
SigLevel = Optional TrustAll
LocalFileSigLevel = Optional TrustAll
[dv-os]
Server = file:///opt/dv-os/repo
PACCONF

# Installer engine, API and GUI.
install -Dm755 "$SCRIPT_DIR/bin/dv-install-engine.py" "$PROFILE/airootfs/usr/local/bin/dv-install-engine.py"
install -Dm755 "$SCRIPT_DIR/bin/dv-installer-server.py" "$PROFILE/airootfs/usr/local/bin/dv-installer-server.py"
install -Dm644 "$SCRIPT_DIR/modules/dv-install/gui/index.html" "$PROFILE/airootfs/opt/dv-installer/index.html"
install -Dm644 "$SCRIPT_DIR/os-meta.conf" "$PROFILE/airootfs/etc/dv-os/os-meta.conf"

# Kiosk boot: no general-purpose live desktop. It starts only the installer UI.
mkdir -p "$PROFILE/airootfs/root/.config/openbox" "$PROFILE/airootfs/etc/systemd/system/getty@tty1.service.d" "$PROFILE/airootfs/etc/systemd/system/multi-user.target.wants"
cat > "$PROFILE/airootfs/root/.bash_profile" <<'BASH'
if [[ -z "${DISPLAY:-}" && "$(tty 2>/dev/null)" == /dev/tty1 ]]; then
  exec startx
fi
BASH
cat > "$PROFILE/airootfs/root/.xinitrc" <<'XINIT'
exec dbus-launch --exit-with-session openbox-session
XINIT
cat > "$PROFILE/airootfs/root/.config/openbox/autostart" <<'AUTO'
#!/bin/bash
/usr/local/bin/dv-installer-server.py >/var/log/dv-installer-server.log 2>&1 &
for i in $(seq 1 50); do
  curl -fsS http://127.0.0.1:8789/ >/dev/null && break
  sleep 0.2
done
exec chromium --no-sandbox --kiosk --disable-session-crashed-bubble http://127.0.0.1:8789/
AUTO
chmod 755 "$PROFILE/airootfs/root/.config/openbox/autostart" "$PROFILE/airootfs/root/.xinitrc"
cat > "$PROFILE/airootfs/etc/systemd/system/getty@tty1.service.d/autologin.conf" <<'GETTY'
[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin root --noclear %I $TERM
GETTY
cat > "$PROFILE/airootfs/etc/systemd/system/dv-installer.service" <<'SERVICE'
[Unit]
Description=DV OS Installer API
After=network.target
[Service]
Type=simple
ExecStart=/usr/local/bin/dv-installer-server.py
Restart=on-failure
[Install]
WantedBy=multi-user.target
SERVICE
# Server starts before the kiosk browser and is not launched twice.
sed -i '/dv-installer-server.py/d' "$PROFILE/airootfs/root/.config/openbox/autostart"
ln -sf /etc/systemd/system/dv-installer.service "$PROFILE/airootfs/etc/systemd/system/multi-user.target.wants/dv-installer.service"
ln -sf /usr/lib/systemd/system/NetworkManager.service "$PROFILE/airootfs/etc/systemd/system/multi-user.target.wants/NetworkManager.service"
# Keep the installer network-optional; wired networking is available when present.
ln -sf /usr/lib/systemd/system/systemd-timesyncd.service "$PROFILE/airootfs/etc/systemd/system/multi-user.target.wants/systemd-timesyncd.service"

# Do not run the legacy live-desktop build script.
mkarchiso -v -w "$WORK/archiso-work" -o "$OUT" "$PROFILE"
