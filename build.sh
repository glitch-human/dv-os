#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/os-meta.conf"

BUILD_DIR="/tmp/dv-build"
WORK_DIR="/tmp/archiso-work"
OUT_DIR="$SCRIPT_DIR/out"

rm -rf "$BUILD_DIR" "$WORK_DIR"
mkdir -p "$OUT_DIR"

pacman -Syu --noconfirm archiso python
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

# === OPENBOX PATCH (v0.5.1) ===
# Replace i3 WM with Openbox + tint2 taskbar + pcmanfm desktop icons

# packages: openbox + tint2 + pcmanfm
# (previous sed never matched; PKGS is not in the file — append instead)
echo "openbox"  >> "$BUILD_DIR/packages.x86_64"
echo "tint2"    >> "$BUILD_DIR/packages.x86_64"
echo "pcmanfm"  >> "$BUILD_DIR/packages.x86_64"

# Configs directory (root home)
CFG="$BUILD_DIR/airootfs/root"
mkdir -p "$CFG/.config/openbox" \
         "$CFG/.config/tint2" \
         "$CFG/.config/pcmanfm/default" \
         "$CFG/.themes" \
         "$CFG/Desktop" \
         "$BUILD_DIR/airootfs/usr/share/applications"

# --- Openbox rc.xml ---
cat << 'RCXML' > "$CFG/.config/openbox/rc.xml"
<?xml version="1.0" encoding="UTF-8"?>
<openbox_config xmlns="http://openbox.org/3.4/rc">
  <resistance>
    <strength>10</strength>
    <screen_edge_strength>20</screen_edge_strength>
  </resistance>
  <focus>
    <focusNew>yes</focusNew>
    <followMouse>no</followMouse>
    <focusLast>yes</focusLast>
    <underMouse>yes</underMouse>
    <focusDelay>200</focusDelay>
    <raiseOnFocus>no</raiseOnFocus>
  </focus>
  <placement>
    <policy>Smart</policy>
    <center>yes</center>
  </placement>
  <theme>
    <name>DV-Dark</name>
    <titleLayout>NLIMC</titleLayout>
    <keepBorder>yes</keepBorder>
    <animateIconify>no</animateIconify>
    <font place="ActiveWindow"><name>JetBrains Mono</name><size>9</size><weight>bold</weight></font>
    <font place="InactiveWindow"><name>JetBrains Mono</name><size>9</size></font>
  </theme>
  <desktops>
    <number>4</number>
    <firstdesk>1</firstdesk>
    <names>
      <name>SITREP-MAP</name>
      <name>OSINT-RECON</name>
      <name>SIGINT-RF</name>
      <name>DEV-OPS</name>
    </names>
  </desktops>
  <resize>
    <drawContents>no</drawContents>
    <popupShow>Nonpixel</popupShow>
  </resize>
  <mouse>
    <dragThreshold>1</dragThreshold>
    <doubleClickTime>500</doubleClickTime>
    <context><frame><drag>move</drag></frame></context>
  </mouse>
  <keyboard>
    <chainQuitKey>C-g</chainQuitKey>
    <keybind key="W-space">
      <action name="Execute"><command>rofi -show drun -show-icons -theme-str 'window {width: 680px; height: 500px; border: 2px; border-color: #f0b429; background-color: #0a0e0a;} mainbox {children: [inputbar, listview]; padding: 14;} listview {lines: 11; columns: 1;} element-icon {size: 22px;} * {font: \"JetBrains Mono 11\"; background-color: #0a0e0a; text-color: #d8dccf;} element selected {background-color: #181f14; text-color: #f0b429;}'</command></action>
    </keybind>
    <keybind key="W-Return">
      <action name="Execute"><command>kitty</command></action>
    </keybind>
    <keybind key="W-m">
      <action name="Execute"><command>chromium --no-sandbox --app=file:///opt/dv-sitrep/index.html</command></action>
    </keybind>
    <keybind key="W-e">
      <action name="Execute"><command>thunar</command></action>
    </keybind>
    <keybind key="W-q"><action name="Close"/></keybind>
    <keybind key="W-f"><action name="ToggleFullscreen"/></keybind>
    <keybind key="W-Left"><action name="MoveResizeTo"><x>0</x><y>0</y><width>50%</width><height>100%</height></action></keybind>
    <keybind key="W-Right"><action name="MoveResizeTo"><x>-0</x><y>0</y><width>50%</width><height>100%</height></action></keybind>
    <keybind key="W-1"><action name="Desktop"><desktop>1</desktop></action></keybind>
    <keybind key="W-2"><action name="Desktop"><desktop>2</desktop></action></keybind>
    <keybind key="W-3"><action name="Desktop"><desktop>3</desktop></action></keybind>
    <keybind key="W-4"><action name="Desktop"><desktop>4</desktop></action></keybind>
    <keybind key="A-Tab"><action name="NextWindow"><dialog>none</dialog></action></keybind>
  </keyboard>
  <applications>
    <application class="*">
      <decor>yes</decor>
      <maximized>no</maximized>
    </application>
  </applications>
</openbox_config>
RCXML

# --- Openbox autostart ---
cat << 'AUTO' > "$CFG/.config/openbox/autostart"
#!/bin/bash
tint2 &
pcmanfm --desktop &
AUTO
chmod +x "$CFG/.config/openbox/autostart"

# --- DV-Dark Openbox theme ---
# Install openbox in build container to grab Clearlooks base images
pacman -Sy --noconfirm openbox
cp -r /usr/share/themes/Clearlooks "$CFG/.themes/DV-Dark"
cat >> "$CFG/.themes/DV-Dark/openbox-3/themerc" << 'THEMERC'

# === DV OS color overrides ===
window.active.title.bg: flat solid
window.active.title.bg.color: #141a16
window.active.label.text.color: #f0b429
window.active.border.color: #f0b429
window.active.button.unpressed.image.color: #d8dccf
window.active.button.hover.image.color: #f0b429
window.active.button.pressed.image.color: #f0b429

window.inactive.title.bg: flat solid
window.inactive.title.bg.color: #0d110d
window.inactive.label.text.color: #889078
window.inactive.border.color: #2a3326
window.inactive.button.unpressed.image.color: #555c48

menu.bg: solid
menu.bg.color: #12180f
menu.text.color: #d8dccf
menu.items.bg: solid
menu.items.bg.color: #12180f
menu.items.text.color: #d8dccf
menu.items.active.bg: solid
menu.items.active.bg.color: #f0b429
menu.items.active.text.color: #0a0e0a

border.width: 2
padding.width: 2
padding.height: 2
window.handle.width: 0
THEMERC

# --- tint2 taskbar ---
cat << 'TINT' > "$CFG/.config/tint2/tint2rc"
# DV OS tint2 — Windows-style bottom taskbar
rounded = 0
border_width = 1
border_sides = TBLR
background_color = #0a0e0a 95
border_color = #2a3326 100
background_color_hover = #181f14 95
border_color_hover = #f0b429 100
background_color_pressed = #f0b429 100
border_color_pressed = #f0b429 100

panel_position = bottom center horizontal
panel_size = 100% 40
panel_margin = 0 0
panel_padding = 4 2 4 2
panel_background_id = 1
wm_menu = 0
panel_dock = 1
panel_pivot_struts = 1

taskbar_mode = all
taskbar_padding = 2 0 2 0
taskbar_background_id = 0
taskbar_active_background_id = 0
task_icon = 1
task_text = 1
task_maximum_size = 190 30
task_centered = 1
task_padding = 6 2
task_font = JetBrains Mono 9
task_font_color = #d8dccf 100
task_active_font_color = #f0b429 100
task_background_id = 0
task_active_background_id = 0
task_icon_asb = 100 0 0
task_active_icon_asb = 100 0 0

systray_padding = 4 2 4 2
systray_background_id = 0
systray_sort = ascending
systray_icon_size = 18
systray_icon_asb = 100 0 0

time1_format = %H:%M
time1_font = JetBrains Mono 10
clock_font_color = #f0b429 100
clock_padding = 8 2
clock_background_id = 0

launcher_padding = 4 2 4 2
launcher_background_id = 0
launcher_icon_size = 20
launcher_item_app = /usr/share/applications/dv-start.desktop
launcher_item_app = /usr/share/applications/kitty.desktop
launcher_item_app = /usr/share/applications/chromium.desktop
launcher_item_app = /usr/share/applications/thunar.desktop

mouse_middle = close
mouse_right = close
mouse_scroll_up = toggle
mouse_scroll_down = iconify
TINT

# --- Start menu button (.desktop that runs rofi drun) ---
cat << 'STARTMENU' > "$BUILD_DIR/airootfs/usr/share/applications/dv-start.desktop"
[Desktop Entry]
Type=Application
Name=DV Start
Comment=Application launcher
Exec=rofi -show drun -show-icons -theme-str 'window {width: 680px; height: 500px; border: 2px; border-color: #f0b429; background-color: #0a0e0a;} * {font: "JetBrains Mono 11"; background-color: #0a0e0a; text-color: #d8dccf;} element selected {background-color: #181f14; text-color: #f0b429;}'
Icon=system-search
Terminal=false
Categories=System;
STARTMENU

# --- pcmanfm desktop config ---
cat << 'PCM' > "$CFG/.config/pcmanfm/default/pcmanfm.conf"
[config]
bm_open_method=0

[volume]
mount_on_startup=1
mount_removable=1
autorun=1
autorun_disable=1

[ui]
always_show_tabs=0
max_tab_chars=32
win_width=640
win_height=480
splitter_pos=150
media_in_new_tab=0
desktop_folder_new_open_dirs=1
change_tab_on_drop=2
close_on_last_tab=0
focus_on_new_tab=1
mirror_disabled=1
confirm_delete=1
show_dimmed=0
show_hidden=0
show_thumbs=0
use_preview=1
PCM

cat << 'PCMDESK' > "$CFG/.config/pcmanfm/default/desktop-items-0.conf"
[Desktop]
WallpaperMode=none
BackgroundColor=#0a0e0a
DesktopName=

[Items]
PCMDESK

# --- Desktop icon launchers ---
cat << 'MAPDESK' > "$CFG/Desktop/DV-MAP.desktop"
[Desktop Entry]
Type=Application
Name=DV Tactical Map
Exec=chromium --no-sandbox --app=file:///opt/dv-sitrep/index.html
Icon=applications-internet
Terminal=false
MAPDESK

cat << 'TERMDESK' > "$CFG/Desktop/Terminal.desktop"
[Desktop Entry]
Type=Application
Name=Terminal
Exec=kitty
Icon=utilities-terminal
Terminal=false
TERMDESK

cat << 'BROWSERDESK' > "$CFG/Desktop/Browser.desktop"
[Desktop Entry]
Type=Application
Name=Browser
Exec=chromium --no-sandbox
Icon=web-browser
Terminal=false
BROWSERDESK

cat << 'FILESDESK' > "$CFG/Desktop/Files.desktop"
[Desktop Entry]
Type=Application
Name=Files
Exec=thunar
Icon=system-file-manager
Terminal=false
FILESDESK

chmod +x "$CFG/Desktop/"*.desktop

# --- .xinitrc: openbox-session instead of i3 ---
cat << 'XINIT' > "$CFG/.xinitrc"
#!/bin/sh
exec dbus-launch --exit-with-session openbox-session
XINIT
chmod +x "$CFG/.xinitrc"

# --- kill polybar autostart (tint2 replaces it) ---
# (polybar was launched via i3 config; i3 isn't running now so no polybar)

echo "✔ Openbox + tint2 + pcmanfm configured"
# === END OPENBOX PATCH ===

# 5. Clean pacman cache before building so disk space stays high
pacman -Scc --noconfirm

# 6. Enable security & network services automatically
ln -sf /usr/lib/systemd/system/ufw.service "$BUILD_DIR/airootfs/etc/systemd/system/multi-user.target.wants/ufw.service"
ln -sf /usr/lib/systemd/system/dnscrypt-proxy.service "$BUILD_DIR/airootfs/etc/systemd/system/multi-user.target.wants/dnscrypt-proxy.service"
ln -sf /usr/lib/systemd/system/NetworkManager.service "$BUILD_DIR/airootfs/etc/systemd/system/multi-user.target.wants/NetworkManager.service"


# === DV v0.5.2 OVERRIDES ===
CFG="$BUILD_DIR/airootfs/root"
SKEL="$BUILD_DIR/airootfs/etc/skel"

# Ensure packages (append if missing)
for pkg in openbox tint2 pcmanfm rofi xdg-utils; do
  grep -qx "$pkg" "$BUILD_DIR/packages.x86_64" || echo "$pkg" >> "$BUILD_DIR/packages.x86_64"
done

# Ensure dirs
mkdir -p "$CFG/.config/openbox" "$CFG/.config/tint2" "$CFG/.config/rofi" \
         "$CFG/.config/pcmanfm/default" "$CFG/.config/libfm" \
         "$CFG/.themes" "$CFG/Desktop" \
         "$SKEL/.config/openbox" "$SKEL/.config/tint2" "$SKEL/.config/rofi" \
         "$SKEL/.config/pcmanfm/default" "$SKEL/.config/libfm" \
         "$SKEL/.themes" "$SKEL/Desktop" \
         "$BUILD_DIR/airootfs/usr/local/bin" \
         "$BUILD_DIR/airootfs/usr/share/applications" \
         "$BUILD_DIR/airootfs/opt/dv-sitrep/vendor"

# Copy configs from repo (overrides old inline block)
cp "$SCRIPT_DIR/configs/openbox/rc.xml"      "$CFG/.config/openbox/rc.xml"
cp "$SCRIPT_DIR/configs/openbox/autostart"   "$CFG/.config/openbox/autostart"
chmod +x "$CFG/.config/openbox/autostart"
cp "$SCRIPT_DIR/configs/tint2/tint2rc"       "$CFG/.config/tint2/tint2rc"
cp "$SCRIPT_DIR/configs/rofi/dv.rasi"        "$CFG/.config/rofi/dv.rasi"
cp "$SCRIPT_DIR/configs/pcmanfm/pcmanfm.conf" "$CFG/.config/pcmanfm/default/pcmanfm.conf"
cp "$SCRIPT_DIR/configs/pcmanfm/desktop-items-0.conf" "$CFG/.config/pcmanfm/default/desktop-items-0.conf"
cp "$SCRIPT_DIR/configs/libfm/libfm.conf"    "$CFG/.config/libfm/libfm.conf"
cp "$SCRIPT_DIR/bin/dv-menu"                 "$BUILD_DIR/airootfs/usr/local/bin/dv-menu"
cp "$SCRIPT_DIR/bin/dv-sysinfo"              "$BUILD_DIR/airootfs/usr/local/bin/dv-sysinfo"
chmod +x "$BUILD_DIR/airootfs/usr/local/bin/dv-menu" "$BUILD_DIR/airootfs/usr/local/bin/dv-sysinfo"

# Desktop icons
cp "$SCRIPT_DIR/configs/desktop/"*.desktop "$CFG/Desktop/"
chmod 755 "$CFG/Desktop/"*.desktop

# Copy to skel as well
cp -r "$CFG/.config/"* "$SKEL/.config/" 2>/dev/null || true
cp -r "$CFG/Desktop/"* "$SKEL/Desktop/" 2>/dev/null || true
cp -r "$CFG/.themes/"* "$SKEL/.themes/" 2>/dev/null || true

# libfm quick_exec globally

# Openbox theme: ensure openbox installed in container for Clearlooks base
if [ ! -d /usr/share/themes/Clearlooks ]; then
  pacman -Sy --noconfirm openbox
fi
rm -rf "$CFG/.themes/DV-Dark"
cp -r /usr/share/themes/Clearlooks "$CFG/.themes/DV-Dark"
cat >> "$CFG/.themes/DV-Dark/openbox-3/themerc" << 'THEMERC'

# === DV OS overrides ===
window.active.title.height: 28
window.inactive.title.height: 28
window.active.title.bg: flat solid
window.active.title.bg.color: #141a16
window.active.label.text.color: #f0b429
window.active.border.color: #f0b429
window.active.button.unpressed.image.color: #d8dccf
window.active.button.hover.image.color: #f0b429
window.active.button.pressed.image.color: #f0b429
window.inactive.title.bg: flat solid
window.inactive.title.bg.color: #0d110d
window.inactive.label.text.color: #889078
window.inactive.border.color: #2a3326
window.inactive.button.unpressed.image.color: #555c48
menu.bg: solid
menu.bg.color: #12180f
menu.text.color: #d8dccf
menu.items.bg: solid
menu.items.bg.color: #12180f
menu.items.text.color: #d8dccf
menu.items.active.bg: solid
menu.items.active.bg.color: #f0b429
menu.items.active.text.color: #0a0e0a
border.width: 2
padding.width: 2
padding.height: 2
window.handle.width: 0
THEMERC
cp -r "$CFG/.themes/DV-Dark" "$SKEL/.themes/" 2>/dev/null || true

# Applications menu entries (rofi drun + tint2 launcher)
APPS="$BUILD_DIR/airootfs/usr/share/applications"
cat > "$APPS/dv-start.desktop" << 'EOF'
[Desktop Entry]
Type=Application
Name=DV Menu
Comment=Application launcher
Exec=/usr/local/bin/dv-menu
Icon=system-search
Terminal=false
Categories=System;
NoDisplay=true
EOF
cat > "$APPS/dv-terminal.desktop" << 'EOF'
[Desktop Entry]
Type=Application
Name=Terminal
Comment=Kitty terminal
Exec=kitty
Icon=utilities-terminal
Terminal=false
Categories=Utility;
EOF
cat > "$APPS/dv-browser.desktop" << 'EOF'
[Desktop Entry]
Type=Application
Name=Browser
Comment=Chromium browser
Exec=chromium --no-sandbox --allow-file-access-from-files
Icon=web-browser
Terminal=false
Categories=Network;
EOF
cat > "$APPS/dv-files.desktop" << 'EOF'
[Desktop Entry]
Type=Application
Name=Files
Comment=File manager
Exec=thunar
Icon=system-file-manager
Terminal=false
Categories=Utility;
EOF
cat > "$APPS/dv-tactical.desktop" << 'EOF'
[Desktop Entry]
Type=Application
Name=DV Tactical Map
Comment=Geographical situational awareness
Exec=chromium --no-sandbox --allow-file-access-from-files --app=file:///opt/dv-sitrep/index.html
Icon=applications-internet
Terminal=false
Categories=Utility;
EOF
cat > "$APPS/dv-osint.desktop" << 'EOF'
[Desktop Entry]
Type=Application
Name=DV OSINT
Comment=OSINT tools
Exec=kitty -e dv-osint
Icon=utilities-terminal
Terminal=false
Categories=Utility;
EOF
cat > "$APPS/dv-check.desktop" << 'EOF'
[Desktop Entry]
Type=Application
Name=DV OPSEC Check
Comment=System checks
Exec=kitty -e bash -c "dv-check; read -p 'Press Enter...'"
Icon=utilities-terminal
Terminal=false
Categories=Utility;
EOF
cat > "$APPS/dv-panic.desktop" << 'EOF'
[Desktop Entry]
Type=Application
Name=DV Panic
Comment=Emergency lockdown
Exec=dv-panic
Icon=dialog-warning
Terminal=false
Categories=Utility;
EOF

# Offline map countries GeoJSON + Leaflet vendor
curl -fsSL https://unpkg.com/leaflet@1.9.4/dist/leaflet.js  -o "$BUILD_DIR/airootfs/opt/dv-sitrep/vendor/leaflet.js"  || true
curl -fsSL https://unpkg.com/leaflet@1.9.4/dist/leaflet.css -o "$BUILD_DIR/airootfs/opt/dv-sitrep/vendor/leaflet.css" || true
curl -fsSL https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_110m_admin_0_countries.geojson -o "$BUILD_DIR/airootfs/opt/dv-sitrep/vendor/countries.geojson" || true

# Ensure .xinitrc starts openbox-session and .bash_profile autostarts X
cat > "$CFG/.xinitrc" << 'EOF'
#!/bin/sh
exec dbus-launch --exit-with-session openbox-session
EOF
chmod +x "$CFG/.xinitrc"
cat > "$CFG/.bash_profile" << 'EOF'
[[ -f ~/.bashrc ]] && . ~/.bashrc
if [ -z "$DISPLAY" ] && [ "$XDG_VTNR" = 1 ]; then
  exec startx
fi
EOF
cp "$CFG/.xinitrc" "$SKEL/.xinitrc"
cp "$CFG/.bash_profile" "$SKEL/.bash_profile"
# === END DV v0.5.2 OVERRIDES ===


# === DV v0.5.3: HARDENING + conflict-free airootfs ===
# Add apparmor package if missing
grep -qx apparmor "$BUILD_DIR/packages.x86_64" || echo "apparmor" >> "$BUILD_DIR/packages.x86_64"

# Create customize_airootfs.sh (appends to existing releng script if present)
CUST="$BUILD_DIR/airootfs/root/customize_airootfs.sh"
if [ ! -f "$CUST" ]; then printf '#!/bin/bash\nset +e\n' > "$CUST"; fi
cat >> "$CUST" << 'DVEOF'

# ---- DV OS post-install customizations ----
set +e

# libfm global quick_exec (safe here: packages already installed)
mkdir -p /etc/xdg/libfm
cat > /etc/xdg/libfm/libfm.conf << 'LFM'
[config]
quick_exec=1
LFM

# Disable tumbler thumbnailers globally (CPU fix)
mkdir -p /etc/xdg/tumbler
cat > /etc/xdg/tumbler/tumbler.rc << 'TMB'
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
TMB

# Sysctl hardening
cat > /etc/sysctl.d/99-dv-hardening.conf << 'SYS'
kernel.kptr_restrict=2
kernel.dmesg_restrict=1
kernel.kexec_load_disabled=1
kernel.yama.ptrace_scope=2
kernel.unprivileged_bpf_disabled=1
net.core.bpf_jit_harden=2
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
SYS

# Blacklist rare network protocols
cat > /etc/modprobe.d/dv-blacklist.conf << 'MOD'
install dccp /bin/true
install sctp /bin/true
install rds /bin/true
install tipc /bin/true
install n-hdlc /bin/true
install ax25 /bin/true
install netrom /bin/true
install x25 /bin/true
install rose /bin/true
install decnet /bin/true
install econet /bin/true
install af_802154 /bin/true
install ipx /bin/true
install appletalk /bin/true
install psnap /bin/true
install p8023 /bin/true
install p8022 /bin/true
install can /bin/true
install atm /bin/true
MOD

# UFW config (enabled by default, deny incoming)
mkdir -p /etc/ufw
cat > /etc/ufw/ufw.conf << 'UFWCONF'
ENABLED=yes
LOGLEVEL=low
UFWCONF
cat > /etc/default/ufw << 'UFWDEF'
IPV6=yes
DEFAULT_INPUT_POLICY="DROP"
DEFAULT_OUTPUT_POLICY="ACCEPT"
DEFAULT_FORWARD_POLICY="DROP"
DEFAULT_APPLICATION_POLICY="SKIP"
MANAGE_BUILTINS=no
IPT_SYSCTL=/etc/ufw/sysctl.conf
IPT_MODULES="nf_conntrack_ftp nf_nat_ftp nf_conntrack_netbios_ns"
UFWDEF

# Umask 027 for new sessions
cat > /etc/profile.d/dv-umask.sh << 'UMASK'
umask 027
UMASK

# Ensure dnscrypt-proxy listens locally and uses DNSSEC/no-log servers
if [ -f /etc/dnscrypt-proxy/dnscrypt-proxy.toml ]; then
  sed -i "s/^#\?listen_addresses = .*/listen_addresses = ['127.0.0.1:53']/" /etc/dnscrypt-proxy/dnscrypt-proxy.toml 2>/dev/null || true
  sed -i "s/^#\?require_dnssec = .*/require_dnssec = true/" /etc/dnscrypt-proxy/dnscrypt-proxy.toml 2>/dev/null || true
  sed -i "s/^#\?require_nolog = .*/require_nolog = true/" /etc/dnscrypt-proxy/dnscrypt-proxy.toml 2>/dev/null || true
fi

# Enable services offline
systemctl enable ufw.service 2>/dev/null || true
systemctl enable dnscrypt-proxy.service 2>/dev/null || true
systemctl enable NetworkManager.service 2>/dev/null || true
systemctl enable apparmor.service 2>/dev/null || true
# Apply sysctl now (inside chroot may warn; fine)
sysctl --system >/dev/null 2>&1 || true
# Try enabling ufw non-interactively (may warn in chroot without netfilter; config files above ensure default)
ufw --force enable >/dev/null 2>&1 || true

# DV Guard desktop entry
mkdir -p /usr/share/applications
cat > /usr/share/applications/dv-guard.desktop << 'DGD'
[Desktop Entry]
Type=Application
Name=DV Guard
Comment=Security status dashboard
Exec=kitty -e dv-guard
Icon=dialog-password
Terminal=false
Categories=System;Security;
DGD

# ==== end DV OS customizations ====
DVEOF
chmod +x "$CUST"

# Add apparmor to boot parameters if missing
for f in "$BUILD_DIR"/efiboot/loader/entries/*.conf "$BUILD_DIR"/syslinux/*.cfg; do
  [ -f "$f" ] || continue
  grep -q 'security=apparmor' "$f" || sed -i 's/quiet/quiet apparmor=1 security=apparmor/' "$f" 2>/dev/null || true
done
# === END DV v0.5.3 ===


# === DV v0.5.5: remove tint2, add conky, add installer/settings, inline countries ===

# Add conky + dialog packages, remove tint2
for pkg in conky dialog; do
  grep -qx "$pkg" "$BUILD_DIR/packages.x86_64" || echo "$pkg" >> "$BUILD_DIR/packages.x86_64"
done
sed -i '/^tint2$/d' "$BUILD_DIR/packages.x86_64"

# Ensure config dirs
mkdir -p "$CFG/.config/conky" "$CFG/.config/openbox" "$BUILD_DIR/airootfs/usr/local/bin" "$BUILD_DIR/airootfs/usr/share/applications"

# Conky config
cp "$SCRIPT_DIR/configs/conky/conky.conf" "$CFG/.config/conky/conky.conf"
cp "$SCRIPT_DIR/configs/conky/conky.conf" "$SKEL/.config/conky/conky.conf" 2>/dev/null || true

# Openbox autostart: no tint2, conky + pcmanfm
cat > "$CFG/.config/openbox/autostart" << 'DVAS'
#!/bin/bash
pcmanfm --desktop &
conky -c "$HOME/.config/conky/conky.conf" &
DVAS
chmod +x "$CFG/.config/openbox/autostart"
cp "$CFG/.config/openbox/autostart" "$SKEL/.config/openbox/autostart" 2>/dev/null || true

# Installer + settings
cp "$SCRIPT_DIR/bin/dv-install" "$BUILD_DIR/airootfs/usr/local/bin/dv-install"
cp "$SCRIPT_DIR/bin/dv-settings" "$BUILD_DIR/airootfs/usr/local/bin/dv-settings"
chmod 755 "$BUILD_DIR/airootfs/usr/local/bin/dv-install" "$BUILD_DIR/airootfs/usr/local/bin/dv-settings"

APPS="$BUILD_DIR/airootfs/usr/share/applications"
cat > "$APPS/dv-install.desktop" << 'EOF'
[Desktop Entry]
Type=Application
Name=DV Installer
Comment=Install DV OS to disk (LUKS + partitioning)
Exec=kitty -e sudo /usr/local/bin/dv-install
Icon=system-software-install
Terminal=false
Categories=System;
EOF
cat > "$APPS/dv-settings.desktop" << 'EOF'
[Desktop Entry]
Type=Application
Name=DV Settings
Comment=System settings
Exec=kitty -e /usr/local/bin/dv-settings
Icon=preferences-system
Terminal=false
Categories=System;
EOF

# Desktop icons for install + settings
cp "$APPS/dv-install.desktop"  "$CFG/Desktop/"
cp "$APPS/dv-settings.desktop" "$CFG/Desktop/"
chmod 755 "$CFG/Desktop/dv-install.desktop" "$CFG/Desktop/dv-settings.desktop"
cp "$APPS/dv-install.desktop"  "$SKEL/Desktop/"
cp "$APPS/dv-settings.desktop" "$SKEL/Desktop/"
chmod 755 "$SKEL/Desktop/dv-install.desktop" "$SKEL/Desktop/dv-settings.desktop"

# Installer + settings in root menu too
mkdir -p "$CFG/.config/openbox"
grep -q dv-install "$CFG/.config/openbox/menu.xml" 2>/dev/null || true

# Map: inject offline countries GeoJSON as base64 (no fetch)
echo "Downloading countries.geojson for offline map..."
if curl -fsSL "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_110m_admin_0_countries.geojson" -o /tmp/countries.geojson; then
  python3 - << 'PYC'
import gzip, base64
data = open('/tmp/countries.geojson','rb').read()
b64 = base64.b64encode(gzip.compress(data)).decode()
path = "/tmp/dv-build/airootfs/opt/dv-sitrep/index.html"
h = open(path).read()
if '__DV_COUNTRIES_B64__' in h:
    h = h.replace('__DV_COUNTRIES_B64__', b64)
    open(path,'w').write(h)
    print(f"✔ countries injected: {len(b64)} base64 chars, raw {len(data)} bytes")
else:
    print("⚠ placeholder not found — countries not inlined")
PYC
else
  echo "⚠ countries.geojson download failed — offline map falls back to grid"
fi

# Ensure chmod in chroot for all dv-* scripts
CUST="$BUILD_DIR/airootfs/root/customize_airootfs.sh"
if [ ! -f "$CUST" ]; then printf '#!/bin/bash\nset +e\n' > "$CUST"; fi
grep -q 'chmod 755 /usr/local/bin/dv-' "$CUST" || cat >> "$CUST" << 'CHMOD'
chmod 755 /usr/local/bin/dv-* 2>/dev/null || true
CHMOD
chmod +x "$CUST"

# Remove tint2 autostart remnants and old tint2rc if any left
rm -rf "$CFG/.config/tint2" "$SKEL/.config/tint2" 2>/dev/null || true

# Ensure .bash_profile auto-start uses tty (works on hardware)
cat > "$CFG/.bash_profile" << 'BP'
[[ -f ~/.bashrc ]] && . ~/.bashrc
if [ -z "$DISPLAY" ] && [ "$(tty)" = "/dev/tty1" ]; then
  exec startx
fi
BP
cp "$CFG/.bash_profile" "$SKEL/.bash_profile" 2>/dev/null || true

# === END DV v0.5.5 ===


# === v0.6.1 SETTINGS TOPBAR ===
# 1. tint2 back at top (replaces conky)
mkdir -p "$CFG/.config/tint2" "$SKEL/.config/tint2"
cp "$SCRIPT_DIR/configs/tint2/tint2rc" "$CFG/.config/tint2/tint2rc"
cp "$SCRIPT_DIR/configs/tint2/tint2rc" "$SKEL/.config/tint2/tint2rc"

# 2. Remove conky config (no longer needed)
rm -rf "$CFG/.config/conky" "$SKEL/.config/conky" 2>/dev/null || true
sed -i '/^conky$/d' "$BUILD_DIR/packages.x86_64" 2>/dev/null || true

# 3. New autostart (tint2 top + pcmanfm + installer launch)
cp "$SCRIPT_DIR/configs/openbox/autostart" "$CFG/.config/openbox/autostart"
cp "$SCRIPT_DIR/configs/openbox/autostart" "$SKEL/.config/openbox/autostart"
chmod 755 "$CFG/.config/openbox/autostart" "$SKEL/.config/openbox/autostart"

# 4. Settings GUI files
mkdir -p "$BUILD_DIR/airootfs/opt/dv-settings/gui"
cp "$SCRIPT_DIR/modules/dv-settings/gui/index.html" "$BUILD_DIR/airootfs/opt/dv-settings/gui/"
cp "$SCRIPT_DIR/bin/dv-settings-server.py" "$BUILD_DIR/airootfs/usr/local/bin/"
cp "$SCRIPT_DIR/bin/dv-settings-gui" "$BUILD_DIR/airootfs/usr/local/bin/"
chmod 755 "$BUILD_DIR/airootfs/usr/local/bin/dv-settings-server.py" "$BUILD_DIR/airootfs/usr/local/bin/dv-settings-gui"

APPS="$BUILD_DIR/airootfs/usr/share/applications"
cat > "$APPS/dv-settings.desktop" << 'DE'
[Desktop Entry]
Type=Application
Name=DV Settings
Comment=System settings
Exec=sudo /usr/local/bin/dv-settings-gui
Icon=preferences-system
Terminal=false
Categories=System;
DE
cp "$APPS/dv-settings.desktop" "$CFG/Desktop/"
cp "$APPS/dv-settings.desktop" "$SKEL/Desktop/" 2>/dev/null || true
chmod 755 "$CFG/Desktop/dv-settings.desktop"

# 5. Force LF, no BOM, chmod 755 on all .desktop files
for d in "$CFG/Desktop" "$SKEL/Desktop"; do
  for f in "$d"/*.desktop; do
    [ -f "$f" ] || continue
    sed -i '1s/^\xEF\xBB\xBF//' "$f"
    sed -i 's/\r$//' "$f"
    chmod 755 "$f"
  done
done

# 6. Ensure quick_exec=1 in BOTH libfm locations
mkdir -p "$CFG/.config/libfm" "$SKEL/.config/libfm"
cat > "$CFG/.config/libfm/libfm.conf" << 'LFM'
[config]
quick_exec=1
LFM
cp "$CFG/.config/libfm/libfm.conf" "$SKEL/.config/libfm/libfm.conf"

# 7. Final chmod for dv-* in chroot
CUST="$BUILD_DIR/airootfs/root/customize_airootfs.sh"
if [ -f "$CUST" ]; then
  cat >> "$CUST" << 'CHM'
chmod 755 /usr/local/bin/dv-* 2>/dev/null || true
mkdir -p /etc/xdg/libfm && echo -e '[config]\nquick_exec=1' > /etc/xdg/libfm/libfm.conf
CHM
fi
# === END v0.6.1 SETTINGS TOPBAR ===


# === FORCE TINT2 PACKAGE (v0.6.2 fix) ===
# v0.5.5 removed tint2, v0.6.1 didn't re-add the package — top bar was missing
grep -qx tint2 "$BUILD_DIR/packages.x86_64" || echo "tint2" >> "$BUILD_DIR/packages.x86_64"
echo "tint2 package ensured"

# Re-copy rofi config with top-left position
cp "$SCRIPT_DIR/configs/rofi/dv.rasi" "$CFG/.config/rofi/dv.rasi"
cp "$SCRIPT_DIR/configs/rofi/dv.rasi" "$SKEL/.config/rofi/dv.rasi"

# Re-copy Openbox rc.xml with button contexts
cp "$SCRIPT_DIR/configs/openbox/rc.xml" "$CFG/.config/openbox/rc.xml"
cp "$SCRIPT_DIR/configs/openbox/rc.xml" "$SKEL/.config/openbox/rc.xml"
# === END FORCE TINT2 PACKAGE ===

# === DV GRAPHICAL INSTALLER DEPENDENCIES ===
# These are explicit: the installer must not depend on accidental packages in releng.
for pkg in gtk3 python-gobject python parted dosfstools cryptsetup rsync arch-install-scripts grub efibootmgr mkinitcpio linux-hardened linux-firmware e2fsprogs util-linux sudo; do
  grep -qx "$pkg" "$BUILD_DIR/packages.x86_64" || echo "$pkg" >> "$BUILD_DIR/packages.x86_64"
done

# Stage the GTK wizard and its engine in the live installer environment.
mkdir -p "$BUILD_DIR/airootfs/opt/dv-install/gui" "$BUILD_DIR/airootfs/usr/local/bin"
install -m 755 "$SCRIPT_DIR/modules/dv-install/gui/installer.py" "$BUILD_DIR/airootfs/opt/dv-install/gui/installer.py"
install -m 755 "$SCRIPT_DIR/bin/dv-install-gui" "$BUILD_DIR/airootfs/usr/local/bin/dv-install-gui"
install -m 755 "$SCRIPT_DIR/bin/dv-install-engine.py" "$BUILD_DIR/airootfs/usr/local/bin/dv-install-engine.py"

# Verify required installer sources exist before creating an ISO.
test -s "$BUILD_DIR/airootfs/opt/dv-install/gui/installer.py"
test -x "$BUILD_DIR/airootfs/usr/local/bin/dv-install-gui"
test -x "$BUILD_DIR/airootfs/usr/local/bin/dv-install-engine.py"
# === END DV GRAPHICAL INSTALLER DEPENDENCIES ===

mkarchiso -v -w "$WORK_DIR" -o "$OUT_DIR" "$BUILD_DIR"
