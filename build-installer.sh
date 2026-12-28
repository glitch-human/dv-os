#!/usr/bin/env bash
# Build the DV OS installer-only ISO. The installed desktop is deployed from
# the offline repository and target overlay by dv-install-engine.py.
set -Eeuo pipefail
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
WORK="/tmp/dv-installer-build"
PROFILE="$WORK/profile"
CACHE="$WORK/pkgcache"
REPO="$WORK/repo"
OUT="$SCRIPT_DIR/out"
rm -f "$OUT"/*.iso "$OUT"/*.iso.*
trap 'rc=$?; echo "DV installer build failed at line $LINENO (exit $rc)" >&2; exit "$rc"' ERR
[[ $EUID -eq 0 ]] || { echo "Run inside the privileged Arch build container." >&2; exit 1; }
rm -rf "$WORK"
mkdir -p "$PROFILE" "$CACHE" "$REPO" "$OUT"
pacman -Syu --noconfirm archiso python curl
cp -a /usr/share/archiso/configs/releng/. "$PROFILE/"
sed -i 's/iso_name="archlinux"/iso_name="dv-os-installer"/' "$PROFILE/profiledef.sh"

# Require legacy BIOS (Samsung RC730) and UEFI USB boot paths.
if ! grep -Eq "bios\\.syslinux" "$PROFILE/profiledef.sh"; then
  echo "ArchISO profile has no legacy BIOS Syslinux boot mode." >&2
  exit 1
fi
if ! grep -Eq "uefi.*systemd-boot" "$PROFILE/profiledef.sh"; then
  echo "ArchISO profile has no UEFI systemd-boot mode." >&2
  exit 1
fi
grep -qxF syslinux "$PROFILE/packages.x86_64" || echo syslinux >> "$PROFILE/packages.x86_64"


# Installer runtime: minimal X/Openbox kiosk, storage tools, network and pacstrap.
sed -i '/^linux$/d' "$PROFILE/packages.x86_64"
for f in "$PROFILE"/efiboot/loader/entries/*.conf "$PROFILE"/syslinux/*.cfg; do
  [[ -f "$f" ]] || continue
  sed -i 's/vmlinuz-linux/vmlinuz-linux-hardened/g; s/initramfs-linux/initramfs-linux-hardened/g' "$f"
  # RC730 is an Optimus-era laptop; use Intel HD graphics during installer startup.
  sed -i -E '/^(APPEND|options)[[:space:]]/ s/$/ modprobe.blacklist=nouveau i915.modeset=1/' "$f"
done
cat >> "$PROFILE/packages.x86_64" <<'PKGS'
linux-hardened
linux-firmware
intel-ucode
networkmanager
wpa_supplicant
python
curl
dbus
xorg-server
xorg-xinit
xorg-xauth
openbox
xterm
chromium
ttf-jetbrains-mono
ttf-dejavu
mesa
parted
gptfdisk
dosfstools
e2fsprogs
cryptsetup
grub
efibootmgr
arch-install-scripts
mkinitcpio
kbd
tzdata
xkeyboard-config
PKGS

# Complete offline dependency closure for the installed DV OS.
# This must cover every package named by dv-install-engine.py.
TARGET_PACKAGES=(
  base linux-hardened linux-firmware intel-ucode grub efibootmgr kbd tzdata xkeyboard-config networkmanager wpa_supplicant sudo
  python git openssh
  xorg-server xorg-xinit xorg-xauth xorg-xhost xorg-xrandr xorg-xinput libinput xf86-input-libinput xf86-input-evdev
  openbox obconf-qt tint2 wmctrl rofi kitty chromium thunar thunar-volman pcmanfm
  dbus mesa xfce4-settings xfconf xfce4-session exo
  xfce4-power-manager xfce4-notifyd network-manager-applet pasystray lxappearance
  udisks2 gvfs gvfs-mtp polkit polkit-gnome
  ttf-jetbrains-mono-nerd ttf-dejavu
  ufw firejail dnscrypt-proxy apparmor
  nmap whois bind mtr tcpdump wireshark-cli perl-image-exiftool
  gpsd pavucontrol pipewire pipewire-pulse pipewire-alsa wireplumber
  dosfstools e2fsprogs cryptsetup gptfdisk parted arch-install-scripts
  curl
)
# Resolve the target package closure against an empty pacman database.
# This prevents packages already installed in the build container from being
# omitted from the offline repository needed by pacstrap.
PACMAN_DB="$WORK/pacman-db"
mkdir -p "$PACMAN_DB"
pacman --config /etc/pacman.conf --dbpath "$PACMAN_DB" \
  --cachedir "$CACHE" -Sy --noconfirm
pacman --config /etc/pacman.conf --dbpath "$PACMAN_DB" \
  --cachedir "$CACHE" -Sw --noconfirm "${TARGET_PACKAGES[@]}"
shopt -s nullglob
PKGS=( "$CACHE"/*.pkg.tar.zst "$CACHE"/*.pkg.tar.xz )
(("${#PKGS[@]}" > 0))

# repo-add writes repository metadata; it does NOT copy the package archives.
# Copy every downloaded archive into the repository directory first, otherwise
# pacman sees package records but file:// lookups fail during offline install.
for package in "${PKGS[@]}"; do
  install -m 0644 "$package" "$REPO/"
done
REPO_PKGS=( "$REPO"/*.pkg.tar.zst "$REPO"/*.pkg.tar.xz )
[[ "${#REPO_PKGS[@]}" -eq "${#PKGS[@]}" ]] || {
  echo "Offline repository archive count does not match downloaded package count." >&2
  exit 1
}
repo-add "$REPO/dv-os.db.tar.gz" "${REPO_PKGS[@]}"
for package in "${PKGS[@]}"; do
  filename="$(basename "$package")"
  [[ -s "$REPO/$filename" ]] || {
    echo "Offline repository is missing package archive: $filename" >&2
    exit 1
  }
done

ROOT="$PROFILE/airootfs"
mkdir -p "$ROOT/opt/dv-os/repo" "$ROOT/etc/dv-os"
cp -a "$REPO/." "$ROOT/opt/dv-os/repo/"
cat > "$ROOT/etc/dv-os/installer-pacman.conf" <<'PACCONF'
[options]
Architecture = auto
SigLevel = Optional TrustAll
LocalFileSigLevel = Optional TrustAll
[dv-os]
Server = file:///opt/dv-os/repo
PACCONF

# Validate all Python entry points before packaging; mkarchiso does not validate them.
python3 -m py_compile "$SCRIPT_DIR/bin/dv-install-engine.py" "$SCRIPT_DIR/bin/dv-installer-server.py" "$SCRIPT_DIR/bin/dv-settings-server.py" "$SCRIPT_DIR/bin/dv-menu"
bash -n "$SCRIPT_DIR/configs/openbox/autostart" "$SCRIPT_DIR/bin/dv-settings-gui"
python3 - "$SCRIPT_DIR/configs/openbox/rc.xml" <<'PY'
import sys, xml.etree.ElementTree as ET
ET.parse(sys.argv[1])
PY
[[ -s "$SCRIPT_DIR/modules/dv-install/gui/index.html" ]]

# Installer engine/API and browser UI.
install -Dm755 "$SCRIPT_DIR/bin/dv-install-engine.py" "$ROOT/usr/local/bin/dv-install-engine.py"
install -Dm755 "$SCRIPT_DIR/bin/dv-installer-server.py" "$ROOT/usr/local/bin/dv-installer-server.py"
# Explicitly enforce and verify executable mode; systemd uses this file directly.
chmod 0755 "$ROOT/usr/local/bin/dv-installer-server.py" "$ROOT/usr/local/bin/dv-install-engine.py"
[[ -x "$ROOT/usr/local/bin/dv-installer-server.py" ]] || {
  echo "Installer API is not executable in the ISO root." >&2; exit 1;
}
install -Dm644 "$SCRIPT_DIR/modules/dv-install/gui/index.html" "$ROOT/opt/dv-installer/index.html"
install -Dm644 "$SCRIPT_DIR/os-meta.conf" "$ROOT/etc/dv-os/os-meta.conf"

# Target overlay is copied into the installed root after pacstrap.
OVERLAY="$ROOT/opt/dv-os/target-overlay"
mkdir -p "$OVERLAY/etc/skel/.config/openbox" "$OVERLAY/etc/skel/.config/tint2" \
  "$OVERLAY/etc/skel/.config/rofi" "$OVERLAY/etc/skel/Desktop" \
  "$OVERLAY/usr/local/bin" "$OVERLAY/usr/share/applications" \
  "$OVERLAY/opt/dv-sitrep/vendor/images" "$OVERLAY/opt/dv-settings/gui" "$OVERLAY/etc/dv-os"
install -Dm644 "$SCRIPT_DIR/configs/openbox/rc.xml" "$OVERLAY/etc/skel/.config/openbox/rc.xml"
install -Dm755 "$SCRIPT_DIR/configs/openbox/autostart" "$OVERLAY/etc/skel/.config/openbox/autostart"
install -Dm644 "$SCRIPT_DIR/configs/tint2/tint2rc" "$OVERLAY/etc/skel/.config/tint2/tint2rc"
install -Dm644 "$SCRIPT_DIR/configs/rofi/dv.rasi" "$OVERLAY/etc/skel/.config/rofi/dv.rasi"
install -Dm644 "$SCRIPT_DIR/modules/dv-sitrep/index.html" "$OVERLAY/opt/dv-sitrep/index.html"
# Bundle Leaflet and a world-country vector dataset so the map still renders
# and can be marked/exported with no network connection.
curl -fsSLo "$OVERLAY/opt/dv-sitrep/vendor/leaflet.js" https://unpkg.com/leaflet@1.9.4/dist/leaflet.js
curl -fsSLo "$OVERLAY/opt/dv-sitrep/vendor/leaflet.css" https://unpkg.com/leaflet@1.9.4/dist/leaflet.css
for asset in marker-icon.png marker-icon-2x.png marker-shadow.png; do
  curl -fsSLo "$OVERLAY/opt/dv-sitrep/vendor/images/$asset" "https://unpkg.com/leaflet@1.9.4/dist/images/$asset"
done
curl -fsSLo "$WORK/ne_110m_admin_0_countries.geojson" https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_110m_admin_0_countries.geojson
python3 - "$WORK/ne_110m_admin_0_countries.geojson" "$OVERLAY/opt/dv-sitrep/vendor/offline-countries.js" <<'PY'
import json,sys
with open(sys.argv[1],encoding="utf-8") as f: data=json.load(f)
with open(sys.argv[2],"w",encoding="utf-8") as f:
    f.write("window.DV_OFFLINE_COUNTRIES=")
    json.dump(data,f,separators=(",",":"),ensure_ascii=False)
    f.write(";\n")
PY
install -Dm644 "$SCRIPT_DIR/modules/dv-settings/gui/index.html" "$OVERLAY/opt/dv-settings/gui/index.html"
install -Dm755 "$SCRIPT_DIR/bin/dv-menu" "$OVERLAY/usr/local/bin/dv-menu"
chmod 0755 "$OVERLAY/usr/local/bin/dv-menu"
# Explicit Xorg libinput classes for laptop touchpads and external mice.
mkdir -p "$OVERLAY/etc/X11/xorg.conf.d"
cat > "$OVERLAY/etc/X11/xorg.conf.d/40-libinput.conf" <<'XORG'
Section "InputClass"
    Identifier "DV libinput touchpad"
    MatchIsTouchpad "on"
    Driver "libinput"
    Option "Tapping" "on"
    Option "NaturalScrolling" "false"
    Option "DisableWhileTyping" "true"
EndSection

Section "InputClass"
    Identifier "DV libinput mouse"
    MatchIsPointer "on"
    MatchIsTouchpad "off"
    Driver "libinput"
EndSection
XORG
install -Dm755 "$SCRIPT_DIR/bin/dv-sysinfo" "$OVERLAY/usr/local/bin/dv-sysinfo"
install -Dm755 "$SCRIPT_DIR/bin/dv-settings-server.py" "$OVERLAY/usr/local/bin/dv-settings-server.py"
install -Dm755 "$SCRIPT_DIR/bin/dv-settings-gui" "$OVERLAY/usr/local/bin/dv-settings-gui"
install -Dm755 "$SCRIPT_DIR/bin/dv-blackarch-setup" "$OVERLAY/usr/local/bin/dv-blackarch-setup"
for tool in dv-guard dv-check dv-osint dv-panic; do
  install -Dm755 "$SCRIPT_DIR/bin/$tool" "$OVERLAY/usr/local/bin/$tool"
done
for spec in "dv-guard:DV Guard:kitty -e dv-guard:dialog-password" "dv-osint:DV OSINT:kitty -e dv-osint:applications-internet" "dv-check:OPSEC Check:kitty -e dv-check:utilities-terminal" "dv-panic:DV Panic:kitty -e dv-panic:system-shutdown"; do
  IFS=: read -r id name command icon <<< "$spec"
  cat > "$OVERLAY/usr/share/applications/$id.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=$name
Exec=$command
Icon=$icon
Terminal=false
Categories=System;Security;
DESK
done
cat > "$OVERLAY/usr/share/applications/dv-blackarch-setup.desktop" <<'DESK'
[Desktop Entry]
Type=Application
Name=Enable BlackArch Repository
Name[fi]=Ota BlackArch-tietovarasto käyttöön
Name[uk]=Увімкнути репозиторій BlackArch
Comment=Configure the official BlackArch package repository (requires internet)
Comment[fi]=Määritä virallinen BlackArch-ohjelmistolähde (vaatii internetin)
Comment[uk]=Налаштувати офіційний репозиторій BlackArch (потрібен інтернет)
Exec=kitty -e sudo /usr/local/bin/dv-blackarch-setup
Icon=system-software-install
Terminal=false
Categories=System;Security;
DESK
mkdir -p "$OVERLAY/etc/systemd/system/multi-user.target.wants"
cat > "$OVERLAY/etc/systemd/system/dv-settings.service" <<'SERVICE'
[Unit]
Description=DV OS Settings API
After=NetworkManager.service
[Service]
Type=simple
ExecStart=/usr/local/bin/dv-settings-server.py
Restart=on-failure
[Install]
WantedBy=multi-user.target
SERVICE
ln -sf /etc/systemd/system/dv-settings.service "$OVERLAY/etc/systemd/system/multi-user.target.wants/dv-settings.service"
# Desktop launchers are data files, not shell scripts. Keep standard mode and
# mark them trusted for PCManFM after the graphical session starts.
for f in "$SCRIPT_DIR/configs/desktop/"*.desktop; do
  install -Dm644 "$f" "$OVERLAY/etc/skel/Desktop/$(basename "$f")"
done
# DV OS launcher identity and localized desktop entry names.
mkdir -p "$OVERLAY/usr/share/icons/hicolor/scalable/apps"
cat > "$OVERLAY/usr/share/icons/hicolor/scalable/apps/dv-os.svg" <<'SVG'
<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128" viewBox="0 0 128 128">
<rect x="4" y="4" width="120" height="120" rx="18" fill="#0a0e0a" stroke="#3d4a36" stroke-width="4"/>
<path d="M22 22H72L52 42H42L62 62H42L22 42Z" fill="#f0b429"/>
<path d="M22 76H47C70 76 82 87 82 101H22Z" fill="#8fa655"/>
<text x="88" y="53" font-family="sans-serif" font-size="29" font-weight="700" fill="#d8dccf" text-anchor="middle">DV</text>
<path d="M88 66H108" stroke="#f0b429" stroke-width="4"/>
</svg>
SVG
cat > "$OVERLAY/usr/share/applications/dv-start.desktop" <<'DESK'
[Desktop Entry]
Type=Application
Name=DV Menu
Name[fi]=DV-valikko
Name[uk]=Меню DV
Exec=/usr/bin/python3 /usr/local/bin/dv-menu
Icon=dv-os
Terminal=false
Categories=System;Utility;
DESK
cat > "$OVERLAY/usr/share/applications/dv-tools.desktop" <<'DESK'
[Desktop Entry]
Type=Application
Name=Cybersecurity Tools
Name[fi]=Kyberturvallisuustyökalut
Name[uk]=Інструменти кібербезпеки
Exec=/usr/bin/python3 /usr/local/bin/dv-menu --tools
Icon=applications-security
Terminal=false
Categories=System;Security;
DESK
cat > "$OVERLAY/usr/share/applications/dv-settings.desktop" <<'DESK'
[Desktop Entry]
Type=Application
Name=DV Settings
Name[fi]=DV-asetukset
Name[uk]=Налаштування DV
Exec=/usr/local/bin/dv-settings-gui
Icon=preferences-system
Terminal=false
Categories=System;Settings;
DESK
cat > "$OVERLAY/usr/share/applications/dv-terminal.desktop" <<'DESK'
[Desktop Entry]
Type=Application
Name=Terminal
Name[fi]=Pääte
Name[uk]=Термінал
Exec=kitty
Icon=utilities-terminal
Terminal=false
Categories=Utility;
DESK
cat > "$OVERLAY/usr/share/applications/dv-browser.desktop" <<'DESK'
[Desktop Entry]
Type=Application
Name=Browser
Name[fi]=Selain
Name[uk]=Браузер
Exec=chromium
Icon=web-browser
Terminal=false
Categories=Network;
DESK
cat > "$OVERLAY/usr/share/applications/dv-files.desktop" <<'DESK'
[Desktop Entry]
Type=Application
Name=Files
Name[fi]=Tiedostot
Name[uk]=Файли
Exec=thunar
Icon=system-file-manager
Terminal=false
Categories=Utility;
DESK
cat > "$OVERLAY/usr/share/applications/dv-tactical.desktop" <<'DESK'
[Desktop Entry]
Type=Application
Name=DV Tactical Map
Name[fi]=DV:n taktinen kartta
Name[uk]=Тактична мапа DV
Exec=chromium --allow-file-access-from-files --app=file:///opt/dv-sitrep/index.html
Icon=applications-internet
Terminal=false
Categories=Utility;
DESK
cat > "$OVERLAY/usr/share/applications/dv-menu.desktop" <<'DESK'
[Desktop Entry]
Type=Application
Name=DV Menu
Exec=/usr/bin/python3 /usr/local/bin/dv-menu
Icon=system-search
Terminal=false
Categories=System;
NoDisplay=true
DESK
cp "$SCRIPT_DIR/os-meta.conf" "$OVERLAY/etc/dv-os/os-meta.conf"
cat > "$OVERLAY/etc/os-release" <<'OSREL'
NAME="DV OS"
PRETTY_NAME="DV OS — Security and Situational Awareness Workstation"
ID=dvos
ID_LIKE=arch
BUILD_ID=milestone-1
ANSI_COLOR="0;32"
HOME_URL="https://github.com/glitch-human/dv-os"
SUPPORT_URL="https://github.com/glitch-human/dv-os/issues"
OSREL
mkdir -p "$OVERLAY/etc/sysctl.d" "$OVERLAY/etc/modprobe.d" "$OVERLAY/etc/profile.d" "$OVERLAY/etc/ufw" "$OVERLAY/etc/default"
cat > "$OVERLAY/etc/modprobe.d/dv-optimus-compat.conf" <<'MOD'
# Compatibility default for older Optimus laptops such as the Samsung RC730.
# Use the Intel iGPU for the internal display; nouveau can be enabled manually.
blacklist nouveau
MOD
cat > "$OVERLAY/etc/sysctl.d/99-dv-hardening.conf" <<'SYSCTL'
kernel.kptr_restrict=2
kernel.dmesg_restrict=1
kernel.yama.ptrace_scope=2
kernel.unprivileged_bpf_disabled=1
vm.mmap_min_addr=65536
fs.protected_hardlinks=1
fs.protected_symlinks=1
fs.protected_fifos=2
fs.protected_regular=2
kernel.randomize_va_space=2
net.ipv4.conf.all.rp_filter=1
net.ipv4.conf.default.rp_filter=1
net.ipv4.conf.all.accept_redirects=0
net.ipv4.conf.default.accept_redirects=0
net.ipv4.conf.all.secure_redirects=0
net.ipv4.conf.all.accept_source_route=0
net.ipv4.conf.all.log_martians=1
net.ipv4.tcp_syncookies=1
kernel.core_pattern=|/bin/false
fs.suid_dumpable=0
SYSCTL
cat > "$OVERLAY/etc/modprobe.d/dv-blacklist.conf" <<'MOD'
# Disable rarely used legacy network protocols by default.
# Load explicitly only when a controlled lab requires them.
install dccp /bin/true
install rds /bin/true
install tipc /bin/true
MOD
cat > "$OVERLAY/etc/profile.d/dv-umask.sh" <<'UMASK'
umask 027
UMASK
cat > "$OVERLAY/etc/ufw/ufw.conf" <<'UFW'
ENABLED=yes
LOGLEVEL=low
UFW
cat > "$OVERLAY/etc/default/ufw" <<'UFW'
IPV6=yes
DEFAULT_INPUT_POLICY="DROP"
DEFAULT_OUTPUT_POLICY="ACCEPT"
DEFAULT_FORWARD_POLICY="DROP"
DEFAULT_APPLICATION_POLICY="SKIP"
MANAGE_BUILTINS=no
UFW

# Make the user account start the installed desktop on tty1.
mkdir -p "$OVERLAY/etc/skel/.config/openbox"
cat > "$OVERLAY/etc/skel/.bash_profile" <<'BASH'
[[ -f ~/.bashrc ]] && . ~/.bashrc
# Start the DV graphical session after tty1 login; no manual startx command.
if [[ -z "${DISPLAY:-}" && "$(tty 2>/dev/null)" == /dev/tty1 ]]; then
  exec /usr/bin/startx
fi
BASH
cat > "$OVERLAY/etc/skel/.xinitrc" <<'XINIT'
exec dbus-run-session -- openbox-session
XINIT

# Installer kiosk boots directly into the installer, not a live desktop.
mkdir -p "$ROOT/root/.config/openbox" "$ROOT/etc/systemd/system/getty@tty1.service.d" \
  "$ROOT/etc/systemd/system/multi-user.target.wants"
# ArchISO images may use either bash or zsh as root's login shell. Install
# both login profiles so X starts automatically on tty1 whichever is active.
cat > "$ROOT/root/.bash_profile" <<'BASH'
if [[ -z "${DISPLAY:-}" && "$(tty 2>/dev/null)" == /dev/tty1 ]]; then exec /usr/bin/startx; fi
BASH
cat > "$ROOT/root/.zprofile" <<'ZSH'
if [[ -z "${DISPLAY:-}" && "$(tty 2>/dev/null)" == /dev/tty1 ]]; then exec /usr/bin/startx; fi
ZSH
# Disable Chromium password saving in the installer kiosk. The disk
# confirmation field must never be treated as a saved login name.
mkdir -p "$ROOT/etc/chromium/policies/managed"
cat > "$ROOT/etc/chromium/policies/managed/dv-os-installer.json" <<'POLICY'
{
  "PasswordManagerEnabled": false
}
POLICY
chmod 0644 "$ROOT/etc/chromium/policies/managed/dv-os-installer.json"
cat > "$ROOT/root/.xinitrc" <<'XINIT'
exec dbus-run-session -- openbox-session
XINIT
cat > "$ROOT/root/.config/openbox/autostart" <<'AUTO'
#!/bin/bash
for i in $(seq 1 50); do
  curl -fsS http://127.0.0.1:8789/ >/dev/null && break
  sleep 0.2
done
exec chromium --no-sandbox --disable-gpu --disable-save-password-bubble --password-store=basic --kiosk --disable-session-crashed-bubble http://127.0.0.1:8789/
AUTO
chmod 755 "$ROOT/root/.config/openbox/autostart" "$ROOT/root/.xinitrc"
cat > "$ROOT/etc/systemd/system/getty@tty1.service.d/autologin.conf" <<'GETTY'
[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin root --noclear %I $TERM
GETTY
# Install the source-controlled API unit; never execute the Python file directly.
install -Dm644 "$SCRIPT_DIR/configs/systemd/dv-installer.service" "$ROOT/etc/systemd/system/dv-installer.service"
grep -qxF 'ExecStart=/usr/bin/python3 -u /usr/local/bin/dv-installer-server.py' "$ROOT/etc/systemd/system/dv-installer.service"
grep -qxF 'ExecStartPre=/usr/bin/test -r /opt/dv-installer/index.html' "$ROOT/etc/systemd/system/dv-installer.service"
ln -sf /etc/systemd/system/dv-installer.service "$ROOT/etc/systemd/system/multi-user.target.wants/dv-installer.service"
ln -sf /usr/lib/systemd/system/NetworkManager.service "$ROOT/etc/systemd/system/multi-user.target.wants/NetworkManager.service"
mkarchiso -v -w "$WORK/archiso-work" -o "$OUT" "$PROFILE"

# Verify both El Torito boot modes and the isohybrid USB layout.
shopt -s nullglob
ISOS=( "$OUT"/*.iso )
[[ "${#ISOS[@]}" -eq 1 ]] || { echo "Expected exactly one ISO in $OUT" >&2; exit 1; }
ISO="${ISOS[0]}"
xorriso -indev "$ISO" -report_el_torito plain > "$WORK/el-torito-report.txt"
cat "$WORK/el-torito-report.txt"
grep -Eqi 'Platform Id.*0x00|BIOS' "$WORK/el-torito-report.txt" || {
  echo "ISO is missing its legacy BIOS boot entry." >&2; exit 1;
}
grep -Eqi 'Platform Id.*0xef|UEFI' "$WORK/el-torito-report.txt" || {
  echo "ISO is missing its UEFI boot entry." >&2; exit 1;
}
xorriso -indev "$ISO" -report_system_area plain > "$WORK/system-area-report.txt"
cat "$WORK/system-area-report.txt"
grep -Eqi 'isohybrid|MBR' "$WORK/system-area-report.txt" || {
  echo "ISO is missing its hybrid MBR USB boot layout." >&2; exit 1;
}
echo "Verified: x86_64 installer ISO has legacy BIOS + UEFI USB boot structures."
