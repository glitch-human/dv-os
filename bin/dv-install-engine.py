#!/usr/bin/env python3
"""DV OS clean-install engine. Called only by dv-installer-server.py."""
import json, os, re, subprocess, sys, time

MOUNT = "/mnt/dv-os"
OFFLINE_REPO = "/opt/dv-os/repo"
PACMAN_CONF = "/etc/dv-os/installer-pacman.conf"
PACKAGES = [
    "base", "linux-hardened", "linux-firmware", "grub", "efibootmgr",
    "networkmanager", "sudo", "openssh", "git", "python", "curl",
    "xorg-server", "xorg-xinit", "xorg-xauth", "openbox", "tint2", "rofi",
    "kitty", "chromium", "thunar", "pcmanfm", "dbus", "dbus-x11", "mesa",
    "ttf-jetbrains-mono-nerd", "ttf-dejavu",
    "ufw", "firejail", "dnscrypt-proxy", "apparmor",
    "nmap", "whois", "bind", "mtr", "tcpdump", "wireshark-cli",
    "perl-image-exiftool", "gpsd", "pavucontrol", "pipewire",
    "pipewire-pulse", "pipewire-alsa", "wireplumber",
    "dosfstools", "e2fsprogs", "cryptsetup", "gptfdisk", "parted",
    "arch-install-scripts", "less", "vim", "man-db", "man-pages"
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
    if not (bool(node.get("rm")) or node.get("tran") == "usb"):
        raise ValueError("This testing build only permits removable USB target disks; internal disks are blocked")
    if int(node.get("size") or 0) < 12*1024**3:
        raise ValueError("Target disk is smaller than 12 GiB")
    descendants = subprocess.check_output(["lsblk","-nrpo","MOUNTPOINT",disk],text=True).splitlines()
    if any(x.strip() for x in descendants):
        raise ValueError("Target disk or one of its partitions is mounted")
    return node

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
    for key in ("size","model","serial"):
        if identity.get(key) != (node.get(key) or (0 if key=="size" else "")):
            raise ValueError("Disk identity changed since selection; refresh and confirm again")
    if cfg.get("confirm_text") != f"ERASE {disk}":
        raise ValueError("Destructive confirmation does not match the selected disk")
    if not os.path.isfile(PACMAN_CONF) or not os.path.isdir(OFFLINE_REPO):
        raise RuntimeError("Offline package repository is missing from this ISO")

    locale = cfg.get("locale")
    if locale not in ("en_US.UTF-8","fi_FI.UTF-8","uk_UA.UTF-8"):
        raise ValueError("Unsupported locale")
    keymap = cfg.get("keymap")
    if keymap not in ("us","fi","uk","de","fr","gb"):
        raise ValueError("Unsupported keyboard layout")
    timezone = cfg.get("timezone")
    if not re.fullmatch(r"[A-Za-z0-9_+-]+(/[A-Za-z0-9_+-]+)*",timezone or ""):
        raise ValueError("Invalid timezone")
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
    with open(MOUNT+"/etc/locale.gen","a",encoding="utf-8") as f: f.write("\n"+locale+" UTF-8\n")
    with open(MOUNT+"/etc/locale.conf","w",encoding="utf-8") as f: f.write("LANG="+locale+"\n")
    with open(MOUNT+"/etc/vconsole.conf","w",encoding="utf-8") as f: f.write("KEYMAP="+keymap+"\n")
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
        match = re.search(r'^GRUB_CMDLINE_LINUX="(.*)"
    root_pass=cfg.pop("root_pass")
    run(["arch-chroot",MOUNT,"chpasswd"],7,"Account setup",70,input_text="root:"+root_pass+"\n")
    root_pass=None
    run(["arch-chroot",MOUNT,"useradd","-m","-G","wheel,audio,video,storage","-s","/bin/bash",user],
        7,"Account setup",85)
    user_pass=cfg.pop("user_pass")
    run(["arch-chroot",MOUNT,"chpasswd"],7,"Account setup",95,input_text=user+":"+user_pass+"\n")
    user_pass=None
    with open(MOUNT+"/etc/sudoers.d/10-dv-wheel","w",encoding="utf-8") as f:
        f.write("%wheel ALL=(ALL:ALL) ALL\n")
    os.chmod(MOUNT+"/etc/sudoers.d/10-dv-wheel",0o440)

    run(["arch-chroot",MOUNT,"mkinitcpio","-P"],8,"Initramfs generation",100,timeout=600)
    if uefi:
        run(["arch-chroot",MOUNT,"grub-install","--target=x86_64-efi",
             "--efi-directory=/boot","--bootloader-id=DVOS","--removable"],
            9,"UEFI bootloader",100,timeout=300)
    else:
        run(["arch-chroot",MOUNT,"grub-install","--target=i386-pc","--recheck",disk],
            9,"BIOS bootloader",100,timeout=300)
    run(["arch-chroot",MOUNT,"grub-mkconfig","-o","/boot/grub/grub.cfg"],
        9,"Bootloader configuration",100,timeout=300)

    if not os.path.isfile(MOUNT+"/boot/grub/grub.cfg"):
        raise RuntimeError("GRUB configuration was not created")
    if uefi and not os.path.isfile(MOUNT+"/boot/EFI/BOOT/BOOTX64.EFI"):
        raise RuntimeError("UEFI fallback bootloader was not created")
    if not os.path.isdir(MOUNT+"/home/"+user):
        raise RuntimeError("User home directory was not created")
    emit(10,"Final verification",100,"Filesystem, account and bootloader checks passed")
    run(["sync"],10,"Final verification",100)
    run(["umount","-R",MOUNT],10,"Final verification",100)
    if encrypted: run(["cryptsetup","close","cryptroot"],10,"Final verification",100)
    print(json.dumps({"type":"done","done":True}),flush=True)

if __name__=="__main__":
    try:
        install(json.load(sys.stdin))
    except Exception as exc:
        # Best-effort cleanup makes a failed attempt recoverable without
        # leaving the target mounted or the temporary LUKS mapper open.
        subprocess.run(["umount","-R",MOUNT],stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        subprocess.run(["cryptsetup","close","cryptroot"],stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        print(json.dumps({"type":"error","error":str(exc)}),flush=True)
        sys.exit(1)
, content, flags=re.M)
        current = match.group(1) if match else ""
        for option in ("apparmor=1", "security=apparmor", "lsm=landlock,lockdown,yama,integrity,apparmor,bpf"):
            if option not in current: current = (current + " " + option).strip()
        line = 'GRUB_CMDLINE_LINUX="' + current + '"'
        if match: content = re.sub(r'^GRUB_CMDLINE_LINUX=".*"
    root_pass=cfg.pop("root_pass")
    run(["arch-chroot",MOUNT,"chpasswd"],7,"Account setup",70,input_text="root:"+root_pass+"\n")
    root_pass=None
    run(["arch-chroot",MOUNT,"useradd","-m","-G","wheel,audio,video,storage","-s","/bin/bash",user],
        7,"Account setup",85)
    user_pass=cfg.pop("user_pass")
    run(["arch-chroot",MOUNT,"chpasswd"],7,"Account setup",95,input_text=user+":"+user_pass+"\n")
    user_pass=None
    with open(MOUNT+"/etc/sudoers.d/10-dv-wheel","w",encoding="utf-8") as f:
        f.write("%wheel ALL=(ALL:ALL) ALL\n")
    os.chmod(MOUNT+"/etc/sudoers.d/10-dv-wheel",0o440)

    run(["arch-chroot",MOUNT,"mkinitcpio","-P"],8,"Initramfs generation",100,timeout=600)
    if uefi:
        run(["arch-chroot",MOUNT,"grub-install","--target=x86_64-efi",
             "--efi-directory=/boot","--bootloader-id=DVOS","--removable"],
            9,"UEFI bootloader",100,timeout=300)
    else:
        run(["arch-chroot",MOUNT,"grub-install","--target=i386-pc","--recheck",disk],
            9,"BIOS bootloader",100,timeout=300)
    run(["arch-chroot",MOUNT,"grub-mkconfig","-o","/boot/grub/grub.cfg"],
        9,"Bootloader configuration",100,timeout=300)

    if not os.path.isfile(MOUNT+"/boot/grub/grub.cfg"):
        raise RuntimeError("GRUB configuration was not created")
    if uefi and not os.path.isfile(MOUNT+"/boot/EFI/BOOT/BOOTX64.EFI"):
        raise RuntimeError("UEFI fallback bootloader was not created")
    if not os.path.isdir(MOUNT+"/home/"+user):
        raise RuntimeError("User home directory was not created")
    emit(10,"Final verification",100,"Filesystem, account and bootloader checks passed")
    run(["sync"],10,"Final verification",100)
    run(["umount","-R",MOUNT],10,"Final verification",100)
    if encrypted: run(["cryptsetup","close","cryptroot"],10,"Final verification",100)
    print(json.dumps({"type":"done","done":True}),flush=True)

if __name__=="__main__":
    try:
        install(json.load(sys.stdin))
    except Exception as exc:
        # Best-effort cleanup makes a failed attempt recoverable without
        # leaving the target mounted or the temporary LUKS mapper open.
        subprocess.run(["umount","-R",MOUNT],stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        subprocess.run(["cryptsetup","close","cryptroot"],stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        print(json.dumps({"type":"error","error":str(exc)}),flush=True)
        sys.exit(1)
, line, content, flags=re.M)
        else: content += "\\n" + line + "\\n"
        f.seek(0); f.write(content); f.truncate()

    run(["arch-chroot",MOUNT,"systemctl","enable","NetworkManager"],7,"System configuration",40)
    run(["arch-chroot",MOUNT,"systemctl","enable","systemd-timesyncd"],7,"System configuration",50)
    run(["arch-chroot",MOUNT,"systemctl","enable","apparmor.service"],7,"Security services",65)
    run(["arch-chroot",MOUNT,"systemctl","enable","ufw.service"],7,"Security services",75)
    root_pass=cfg.pop("root_pass")
    run(["arch-chroot",MOUNT,"chpasswd"],7,"Account setup",70,input_text="root:"+root_pass+"\n")
    root_pass=None
    run(["arch-chroot",MOUNT,"useradd","-m","-G","wheel,audio,video,storage","-s","/bin/bash",user],
        7,"Account setup",85)
    user_pass=cfg.pop("user_pass")
    run(["arch-chroot",MOUNT,"chpasswd"],7,"Account setup",95,input_text=user+":"+user_pass+"\n")
    user_pass=None
    with open(MOUNT+"/etc/sudoers.d/10-dv-wheel","w",encoding="utf-8") as f:
        f.write("%wheel ALL=(ALL:ALL) ALL\n")
    os.chmod(MOUNT+"/etc/sudoers.d/10-dv-wheel",0o440)

    run(["arch-chroot",MOUNT,"mkinitcpio","-P"],8,"Initramfs generation",100,timeout=600)
    if uefi:
        run(["arch-chroot",MOUNT,"grub-install","--target=x86_64-efi",
             "--efi-directory=/boot","--bootloader-id=DVOS","--removable"],
            9,"UEFI bootloader",100,timeout=300)
    else:
        run(["arch-chroot",MOUNT,"grub-install","--target=i386-pc","--recheck",disk],
            9,"BIOS bootloader",100,timeout=300)
    run(["arch-chroot",MOUNT,"grub-mkconfig","-o","/boot/grub/grub.cfg"],
        9,"Bootloader configuration",100,timeout=300)

    if not os.path.isfile(MOUNT+"/boot/grub/grub.cfg"):
        raise RuntimeError("GRUB configuration was not created")
    if uefi and not os.path.isfile(MOUNT+"/boot/EFI/BOOT/BOOTX64.EFI"):
        raise RuntimeError("UEFI fallback bootloader was not created")
    if not os.path.isdir(MOUNT+"/home/"+user):
        raise RuntimeError("User home directory was not created")
    emit(10,"Final verification",100,"Filesystem, account and bootloader checks passed")
    run(["sync"],10,"Final verification",100)
    run(["umount","-R",MOUNT],10,"Final verification",100)
    if encrypted: run(["cryptsetup","close","cryptroot"],10,"Final verification",100)
    print(json.dumps({"type":"done","done":True}),flush=True)

if __name__=="__main__":
    try:
        install(json.load(sys.stdin))
    except Exception as exc:
        # Best-effort cleanup makes a failed attempt recoverable without
        # leaving the target mounted or the temporary LUKS mapper open.
        subprocess.run(["umount","-R",MOUNT],stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        subprocess.run(["cryptsetup","close","cryptroot"],stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        print(json.dumps({"type":"error","error":str(exc)}),flush=True)
        sys.exit(1)
