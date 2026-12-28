#!/usr/bin/env python3
"""DV OS clean-install engine. Called only by dv-installer-server.py."""
import json, os, re, subprocess, sys, time

MOUNT = "/mnt/dv-os"
OFFLINE_REPO = "/opt/dv-os/repo"
PACMAN_CONF = "/etc/dv-os/installer-pacman.conf"
PACKAGES = [
    "base", "linux-hardened", "linux-firmware", "grub", "efibootmgr", "kbd", "tzdata",
    "networkmanager", "wpa_supplicant", "sudo", "openssh", "git", "python", "curl", "intel-ucode",
    "xorg-server", "xorg-xinit", "xorg-xauth", "xorg-xhost", "xorg-xrandr",
    "xorg-xinput", "libinput", "xf86-input-libinput", "xf86-input-evdev", "xkeyboard-config", "openbox", "obconf-qt", "tint2", "wmctrl", "rofi",
    "kitty", "chromium", "thunar", "thunar-volman", "pcmanfm", "dbus", "mesa",
    "xfce4-settings", "xfconf", "xfce4-session", "exo", "xfce4-power-manager",
    "xfce4-notifyd", "network-manager-applet", "pasystray", "lxappearance",
    "udisks2", "gvfs", "gvfs-mtp", "polkit", "polkit-gnome",
    "ttf-jetbrains-mono-nerd", "ttf-dejavu",
    "ufw", "firejail", "dnscrypt-proxy", "apparmor",
    "nmap", "whois", "bind", "mtr", "tcpdump", "wireshark-cli",
    "perl-image-exiftool", "gpsd", "pavucontrol", "pipewire",
    "pipewire-pulse", "pipewire-alsa", "wireplumber",
    "dosfstools", "e2fsprogs", "cryptsetup", "gptfdisk", "parted",
    "arch-install-scripts"
]

def emit(step, name, percent, message):
    print(json.dumps({"type":"progress","step":step,"step_name":name,
                      "percent":percent,"message":message}), flush=True)

def run(args, step, name, percent, input_text=None, timeout=None):
    emit(step, name, percent, " ".join(args))
    stdin = subprocess.PIPE if input_text is not None else subprocess.DEVNULL
    p = subprocess.Popen(args, stdin=stdin, text=True, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, bufsize=1)
    if input_text is not None:
        p.stdin.write(input_text)
        p.stdin.close()
    output = []
    installed = 0
    for raw in p.stdout:
        line = raw.rstrip()
        output.append(line)
        print(json.dumps({"type":"log","message":line}), flush=True)
        if step == 6 and line.startswith("installing "):
            installed += 1
            # The installer displays the current package and a monotonic
            # package-count estimate while pacstrap streams its output.
            dynamic = min(95, int(installed * 95 / max(len(PACKAGES), installed + 8)))
            emit(step, name, dynamic, line)
    code = p.wait(timeout=timeout)
    if code:
        raise RuntimeError(f"Command failed ({code}): {' '.join(args)}")
    return "\\n".join(output)

def partition_paths(disk, uefi):
    base = os.path.basename(disk)
    suffix = "p" if base[-1:].isdigit() else ""
    if uefi:
        return disk + suffix + "1", disk + suffix + "2", disk + suffix + "2"
    return disk + suffix + "1", disk + suffix + "2", disk + suffix + "3"

def disk_info(disk):
    raw = subprocess.check_output(
        ["lsblk","-J","-b","--tree","-o","NAME,PATH,TYPE,SIZE,MODEL,SERIAL,TRAN,RM,RO,PARTTYPE,MOUNTPOINTS"],
        text=True)
    def walk(nodes):
        for n in nodes:
            if n.get("path") == disk and n.get("type") == "disk":
                return n
            found = walk(n.get("children", []))
            if found: return found
        return None
    return walk(json.loads(raw).get("blockdevices", []))

def validate_disk(disk):
    if not isinstance(disk,str) or not re.fullmatch(r"/dev/[A-Za-z0-9._+-]+",disk):
        raise ValueError("Invalid target disk path")
    node = disk_info(disk)
    if not node: raise ValueError("Target is not a whole disk")
    if node.get("ro") in (True,1,"1"): raise ValueError("Target disk is read-only")
    if not (node.get("rm") in (True, 1, "1") or node.get("tran") == "usb"):
        raise ValueError("This testing build only permits removable USB target disks; internal disks are blocked")
    if int(node.get("size") or 0) < 12*1024**3:
        raise ValueError("Target disk is smaller than 12 GiB")
    descendants = subprocess.check_output(["lsblk","-nrpo","MOUNTPOINT",disk],text=True).splitlines()
    if any(x.strip() for x in descendants):
        raise ValueError("Target disk or one of its partitions is mounted")
    return node

def supported_locales():
    path="/usr/share/i18n/SUPPORTED"
    result=set()
    if os.path.isfile(path):
        with open(path,encoding="utf-8",errors="replace") as source:
            for raw in source:
                fields=raw.strip().split()
                if len(fields)>=2 and fields[1].upper()=="UTF-8":
                    result.add(fields[0])
    if not result and os.path.isfile("/etc/locale.gen"):
        with open("/etc/locale.gen",encoding="utf-8",errors="replace") as source:
            for raw in source:
                fields=raw.lstrip("# ").strip().split()
                if len(fields)>=2 and fields[1].upper()=="UTF-8":
                    result.add(fields[0])
    return result

def supported_keymaps():
    root="/usr/share/kbd/keymaps"
    result=set()
    suffixes=(".map.gz",".map.xz",".map.bz2",".map")
    if os.path.isdir(root):
        for current,dirs,files in os.walk(root,followlinks=False):
            for filename in files:
                suffix=next((x for x in suffixes if filename.endswith(x)),None)
                if suffix:
                    full=os.path.join(current,filename)
                    if os.path.isfile(full):
                        result.add(os.path.relpath(full,root)[:-len(suffix)])
    return result

def supported_xkb():
    path="/usr/share/X11/xkb/rules/base.lst"
    layouts=set()
    variants=set()
    section=""
    if os.path.isfile(path):
        with open(path,encoding="utf-8",errors="replace") as source:
            for raw in source:
                line=raw.strip()
                if not line: continue
                if line.startswith("!"):
                    section=line[1:].strip().lower()
                    continue
                fields=line.split(None,1)
                if len(fields)<2: continue
                code,description=fields[0],fields[1].strip()
                if section=="layout":
                    layouts.add(code)
                elif section=="variant":
                    match=re.match(r"^([^:]+):\s*(.*)$",description)
                    if match:
                        for layout in match.group(1).split(","):
                            variants.add((layout.strip(),code))
    return layouts,variants

def supported_timezones():
    root="/usr/share/zoneinfo"
    excluded={"zone.tab","zone1970.tab","iso3166.tab","leap-seconds.list",
              "leapseconds","tzdata.zi","+VERSION","localtime","posixrules","Factory"}
    result=set()
    if os.path.isdir(root):
        for current,dirs,files in os.walk(root,followlinks=False):
            dirs[:]=[d for d in dirs if d not in ("posix","right")]
            for filename in files:
                relative=os.path.relpath(os.path.join(current,filename),root).replace(os.sep,"/")
                if relative in excluded or filename.startswith("."):
                    continue
                candidate=os.path.join(root,relative)
                if os.path.isfile(candidate):
                    result.add(relative)
    return result

def validate_manual_partition(disk_node, partition, role):
    if not isinstance(partition, str) or not re.fullmatch(r"/dev/[A-Za-z0-9._+-]+", partition):
        raise ValueError(f"Invalid {role} partition path")
    children = disk_node.get("children") or []
    match = next((p for p in children if p.get("path") == partition and p.get("type") == "part"), None)
    if not match:
        raise ValueError(f"{role} must be a partition directly on the selected target disk")
    if role == "EFI" and (match.get("parttype") or "").lower() != "c12a7328-f81f-11d2-ba4b-00a0c93ec93b":
        raise ValueError("Set the EFI partition type to 'EFI System' in cfdisk")
    if any(x.strip() for x in (match.get("mountpoints") or []) if x):
        raise ValueError(f"{role} partition is mounted")
    if int(match.get("size") or 0) < (512 * 1024**2 if role == "EFI" else 8 * 1024**3):
        raise ValueError(f"{role} partition is too small")
    return partition


def check_install_media(disk):
    source = subprocess.run(["findmnt","-n","-o","SOURCE","/run/archiso/bootmnt"],
                            text=True,capture_output=True).stdout.strip()
    if not source or not source.startswith("/dev/"): return
    source = source.split("[",1)[0]
    parent = subprocess.run(["lsblk","-no","PKNAME",source],text=True,
                            capture_output=True).stdout.strip()
    source_disk = "/dev/"+parent if parent else source
    if os.path.realpath(source_disk) == os.path.realpath(disk):
        raise ValueError("Refusing to erase the disk containing the installer media")

def install(cfg):
    disk = cfg["disk"]
    node = validate_disk(disk)
    check_install_media(disk)
    identity = cfg.get("disk_identity",{})
    actual_identity = {
        "size": int(node.get("size") or 0),
        "model": (node.get("model") or "").strip(),
        "serial": (node.get("serial") or "").strip(),
    }
    if identity != actual_identity:
        raise ValueError("Disk identity changed since selection; refresh and confirm again")
    if cfg.get("confirm_text") != f"ERASE {disk}":
        raise ValueError("Destructive confirmation does not match the selected disk")
    if not os.path.isfile(PACMAN_CONF) or not os.path.isdir(OFFLINE_REPO):
        raise RuntimeError("Offline package repository is missing from this ISO")

    locale = cfg.get("locale")
    if not isinstance(locale,str) or locale not in supported_locales():
        raise ValueError("The selected locale is not supported by this ISO's glibc data")
    keymap = cfg.get("keymap")
    if not isinstance(keymap,str) or keymap not in supported_keymaps():
        raise ValueError("The selected console keyboard map is not included in this ISO")
    xkb_layout = cfg.get("xkb_layout")
    xkb_variant = cfg.get("xkb_variant","")
    available_layouts,available_variants=supported_xkb()
    if not isinstance(xkb_layout,str) or xkb_layout not in available_layouts:
        raise ValueError("The selected graphical keyboard layout is not included in this ISO")
    if not isinstance(xkb_variant,str) or (xkb_variant and (xkb_layout,xkb_variant) not in available_variants):
        raise ValueError("The selected graphical keyboard variant is not available for this layout")
    timezone = cfg.get("timezone")
    if not isinstance(timezone,str) or timezone not in supported_timezones():
        raise ValueError("The selected timezone is not included in this ISO's tzdata")
    hostname = cfg.get("hostname","dv-node")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,62}",hostname):
        raise ValueError("Invalid hostname")
    user = cfg.get("username")
    if not user or not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}",user):
        raise ValueError("A valid regular user account is required")
    if len(cfg.get("root_pass","")) < 12 or len(cfg.get("user_pass","")) < 12:
        raise ValueError("Passwords must be at least 12 characters")
    encrypted = bool(cfg.get("encryption"))
    if encrypted and len(cfg.get("luks_pass","")) < 12:
        raise ValueError("LUKS2 passphrase must be at least 12 characters")

    uefi = os.path.isdir("/sys/firmware/efi")
    partition_mode = cfg.get("partition_mode", "auto")
    if partition_mode not in ("auto", "manual"):
        raise ValueError("Invalid partitioning mode")
    if partition_mode == "manual":
        if not uefi:
            raise ValueError("Manual partition assignment currently requires UEFI boot")
        p1 = validate_manual_partition(node, cfg.get("efi_partition"), "EFI")
        p2 = validate_manual_partition(node, cfg.get("root_partition"), "root")
        if p1 == p2:
            raise ValueError("EFI and root must be different partitions")
        p3 = None
    else:
        p1,p2,p3 = partition_paths(disk,uefi)
    emit(1,"Disk safety checks",100,"Disk identity and mount state verified")
    if os.path.ismount(MOUNT): raise RuntimeError("Installer mountpoint is already in use")
    os.makedirs(MOUNT,exist_ok=True)

    if partition_mode == "auto":
        run(["wipefs","--all","--force",disk],2,"Partitioning",10)
        run(["sgdisk","--zap-all",disk],2,"Partitioning",25)
        if uefi:
            run(["sgdisk","--new=1:0:+1G","--typecode=1:ef00","--change-name=1:DV_EFI",
                 "--new=2:0:0","--typecode=2:8300","--change-name=2:DV_ROOT",disk],
                2,"Partitioning",100)
        else:
            run(["sgdisk","--new=1:0:+2M","--typecode=1:ef02","--change-name=1:BIOS_GRUB",
                 "--new=2:0:+1G","--typecode=2:8300","--change-name=2:DV_BOOT",
                 "--new=3:0:0","--typecode=3:8300","--change-name=3:DV_ROOT",disk],
                2,"Partitioning",100)
        run(["partprobe",disk],2,"Partitioning",100)
        run(["udevadm","settle"],2,"Partitioning",100)
        time.sleep(1)
    else:
        emit(2,"Manual partitioning",100,"Using the selected EFI and root partitions without repartitioning the whole disk")

    boot_part = p1 if uefi else p2
    root_part = p2 if uefi else p3
    if uefi:
        run(["mkfs.fat","-F32","-n","DV_EFI",boot_part],3,"Formatting",50)
    else:
        run(["mkfs.ext4","-F","-L","DV_BOOT",boot_part],3,"Formatting",50)

    if encrypted:
        phrase=cfg.pop("luks_pass")
        run(["cryptsetup","luksFormat","--type","luks2","--batch-mode","--label","DV_CRYPT",
             "--key-file","-",root_part],3,"LUKS2 encryption",50,input_text=phrase)
        run(["cryptsetup","open","--key-file","-",root_part,"cryptroot"],
            3,"LUKS2 encryption",100,input_text=phrase)
        phrase=None
        root_device="/dev/mapper/cryptroot"
    else:
        root_device=root_part
    run(["mkfs.ext4","-F","-L","DV_ROOT",root_device],4,"Formatting",100)

    run(["mount",root_device,MOUNT],5,"Mounting filesystems",50)
    os.makedirs(MOUNT+"/boot",exist_ok=True)
    run(["mount",boot_part,MOUNT+"/boot"],5,"Mounting filesystems",100)

    run(["pacstrap","-C",PACMAN_CONF,"-K",MOUNT,*PACKAGES],
        6,"Installing offline DV OS system",100,timeout=3600)

    overlay = "/opt/dv-os/target-overlay"
    if not os.path.isdir(overlay):
        raise RuntimeError("Installed-system overlay is missing from this ISO")
    run(["cp","-a",overlay+"/.",MOUNT+"/"],7,"Deploying DV OS desktop and applications",100)

    fstab=subprocess.check_output(["genfstab","-U",MOUNT],text=True)
    with open(MOUNT+"/etc/fstab","w",encoding="utf-8") as f: f.write(fstab)
    with open(MOUNT+"/etc/hostname","w",encoding="utf-8") as f: f.write(hostname+"\n")
    locale_gen_path=MOUNT+"/etc/locale.gen"
    try:
        with open(locale_gen_path,encoding="utf-8") as f:
            locale_lines=f.read().splitlines()
    except FileNotFoundError:
        locale_lines=[]
    locale_line=locale+" UTF-8"
    found=False
    for index,line in enumerate(locale_lines):
        if line.lstrip("# ").strip().split()[:1]==[locale]:
            locale_lines[index]=locale_line
            found=True
    if not found:
        locale_lines.append(locale_line)
    with open(locale_gen_path,"w",encoding="utf-8") as f:
        f.write("\n".join(locale_lines)+"\n")
    with open(MOUNT+"/etc/locale.conf","w",encoding="utf-8") as f: f.write("LANG="+locale+"\n")
    with open(MOUNT+"/etc/vconsole.conf","w",encoding="utf-8") as f: f.write("KEYMAP="+keymap+"\n")
    xorg_dir=MOUNT+"/etc/X11/xorg.conf.d"
    os.makedirs(xorg_dir,exist_ok=True)
    keyboard_config=[
        'Section "InputClass"',
        '    Identifier "DV OS keyboard layout"',
        '    MatchIsKeyboard "on"',
        '    Option "XkbModel" "pc105"',
        '    Option "XkbLayout" "'+xkb_layout+'"',
    ]
    if xkb_variant:
        keyboard_config.append('    Option "XkbVariant" "'+xkb_variant+'"')
    keyboard_config.extend(['EndSection',''])
    with open(xorg_dir+"/00-keyboard.conf","w",encoding="utf-8") as f:
        f.write("\n".join(keyboard_config))
    zoneinfo=MOUNT+"/usr/share/zoneinfo/"+timezone
    if not os.path.isfile(zoneinfo): raise ValueError("Timezone database entry is unavailable")
    if os.path.lexists(MOUNT+"/etc/localtime"): os.unlink(MOUNT+"/etc/localtime")
    os.symlink("../usr/share/zoneinfo/"+timezone,MOUNT+"/etc/localtime")

    if encrypted:
        with open(MOUNT+"/etc/mkinitcpio.conf","r+",encoding="utf-8") as f:
            content=f.read()
            content=re.sub(r"^HOOKS=.*$",
                "HOOKS=(base udev autodetect modconf kms keyboard keymap consolefont block encrypt filesystems fsck)",
                content,flags=re.M)
            f.seek(0); f.write(content); f.truncate()
        crypt_uuid=subprocess.check_output(["blkid","-s","UUID","-o","value",root_part],text=True).strip()
        with open(MOUNT+"/etc/default/grub","r+",encoding="utf-8") as f:
            content=f.read()
            content=re.sub(r'^GRUB_CMDLINE_LINUX=".*"$',
                f'GRUB_CMDLINE_LINUX="cryptdevice=UUID={crypt_uuid}:cryptroot root=/dev/mapper/cryptroot"',
                content,flags=re.M)
            f.seek(0); f.write(content); f.truncate()

    run(["arch-chroot",MOUNT,"locale-gen"],7,"System configuration",30)
    # Ensure AppArmor is enabled in the kernel command line for both encrypted
    # and unencrypted installations.
    grub_default = MOUNT + "/etc/default/grub"
    with open(grub_default, "r+", encoding="utf-8") as f:
        content = f.read()
        match = re.search(r'^GRUB_CMDLINE_LINUX="(.*)"$', content, flags=re.M)
        current = match.group(1) if match else ""
        if encrypted:
            crypt_uuid = subprocess.check_output(
                ["blkid", "-s", "UUID", "-o", "value", root_part], text=True
            ).strip()
            current = re.sub(r'\bcryptdevice=UUID=[^ ]+', '', current).strip()
            current = re.sub(r'\broot=/dev/mapper/cryptroot\b', '', current).strip()
            current = (current + f" cryptdevice=UUID={crypt_uuid}:cryptroot root=/dev/mapper/cryptroot").strip()
        for option in ("apparmor=1", "security=apparmor",
                       "lsm=landlock,lockdown,yama,integrity,apparmor,bpf",
                       "modprobe.blacklist=nouveau", "i915.modeset=1"):
            if option not in current:
                current = (current + " " + option).strip()
        line = 'GRUB_CMDLINE_LINUX="' + current + '"'
        if match:
            content = re.sub(r'^GRUB_CMDLINE_LINUX=".*"$', line, content, flags=re.M)
        else:
            content += "\n" + line + "\n"
        f.seek(0)
        f.write(content)
        f.truncate()

    run(["arch-chroot",MOUNT,"systemctl","enable","NetworkManager"],7,"System configuration",40)
    run(["arch-chroot",MOUNT,"systemctl","enable","systemd-timesyncd"],7,"System configuration",50)
    run(["arch-chroot",MOUNT,"systemctl","enable","apparmor.service"],7,"Security services",65)
    run(["arch-chroot",MOUNT,"systemctl","enable","ufw.service"],7,"Security services",75)

    root_pass = cfg.pop("root_pass")
    run(["arch-chroot",MOUNT,"chpasswd"],7,"Account setup",80,
        input_text="root:" + root_pass + "\n")
    root_pass = None
    run(["arch-chroot",MOUNT,"useradd","-m","-G","wheel,audio,video,storage","-s","/bin/bash",user],
        7,"Account setup",88)
    user_pass = cfg.pop("user_pass")
    run(["arch-chroot",MOUNT,"chpasswd"],7,"Account setup",95,
        input_text=user + ":" + user_pass + "\n")
    user_pass = None
    with open(MOUNT+"/etc/sudoers.d/10-dv-wheel","w",encoding="utf-8") as f:
        f.write("%wheel ALL=(ALL:ALL) ALL\n")
    os.chmod(MOUNT+"/etc/sudoers.d/10-dv-wheel",0o440)

    run(["arch-chroot",MOUNT,"mkinitcpio","-P"],8,"Initramfs generation",100,timeout=600)
    kernel = MOUNT + "/boot/vmlinuz-linux-hardened"
    if not os.path.isfile(kernel):
        raise RuntimeError("The installed linux-hardened kernel image is missing")
    if uefi:
        run(["arch-chroot",MOUNT,"grub-install","--target=x86_64-efi",
             "--efi-directory=/boot","--bootloader-id=DVOS","--removable"],
            9,"UEFI bootloader",100,timeout=300)
    else:
        run(["arch-chroot",MOUNT,"grub-install","--target=i386-pc","--recheck",disk],
            9,"Legacy BIOS bootloader",100,timeout=300)
    run(["arch-chroot",MOUNT,"grub-mkconfig","-o","/boot/grub/grub.cfg"],
        9,"Bootloader configuration",100,timeout=300)

    if not os.path.isfile(MOUNT+"/boot/grub/grub.cfg"):
        raise RuntimeError("GRUB configuration was not created")
    if uefi and not os.path.isfile(MOUNT+"/boot/EFI/BOOT/BOOTX64.EFI"):
        raise RuntimeError("UEFI fallback bootloader was not created")
    if not uefi and not os.path.isdir(MOUNT+"/boot/grub/i386-pc"):
        raise RuntimeError("Legacy BIOS GRUB modules are missing")
    if not os.path.isdir(MOUNT+"/home/"+user):
        raise RuntimeError("User home directory was not created")
    emit(10,"Final verification",100,"Filesystem, account and bootloader checks passed")
    run(["sync"],10,"Final verification",100)
    run(["umount","-R",MOUNT],10,"Final verification",100)
    if encrypted:
        run(["cryptsetup","close","cryptroot"],10,"Final verification",100)
    print(json.dumps({"type":"done","done":True}),flush=True)

if __name__=="__main__":
    try:
        install(json.load(sys.stdin))
    except Exception as exc:
        subprocess.run(["umount","-R",MOUNT],stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        subprocess.run(["cryptsetup","close","cryptroot"],stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        print(json.dumps({"type":"error","error":str(exc)}),flush=True)
        sys.exit(1)
