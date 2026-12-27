#!/usr/bin/env python3
"""DV OS installer engine. Destructive disk operations require explicit disk confirmation."""
import json, os, re, shutil, subprocess, sys, time
from pathlib import Path
MNT=Path("/mnt/dv")
LOG=Path("/var/log/dv-install.log")

def log(s):
    print(str(s),flush=True)
    try:
        LOG.parent.mkdir(parents=True,exist_ok=True)
        with LOG.open("a",encoding="utf-8") as f:f.write(str(s)+"\n")
    except OSError:pass

def run(args, input_text=None, capture=False):
    log("$ "+" ".join(map(str,args)))
    p=subprocess.run(list(map(str,args)),input=input_text,text=True,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.STDOUT if capture else None)
    if capture and p.stdout:
        for line in p.stdout.splitlines():log(line)
    if p.returncode:raise RuntimeError(f"Command failed with exit {p.returncode}: {args[0]}")
    return p

def need_tools():
    names=["lsblk","findmnt","wipefs","parted","partprobe","udevadm","mkfs.ext4","mkfs.fat",
           "cryptsetup","rsync","arch-chroot","genfstab","mkinitcpio","grub-install",
           "grub-mkconfig","blkid","mount","umount","systemctl","chpasswd"]
    missing=[n for n in names if not shutil.which(n)]
    if missing:raise RuntimeError("Missing installer tools: "+", ".join(missing))

def part_names(disk):
    return (disk+"p1",disk+"p2") if Path(disk).name.startswith(("nvme","mmcblk")) else (disk+"1",disk+"2")

def validate_disk(disk,confirmation):
    if not disk.startswith("/dev/") or not Path(disk).exists():raise RuntimeError("Selected disk does not exist.")
    info=subprocess.check_output(["lsblk","-dnro","TYPE,RO",disk],text=True).split()
    if len(info)<2 or info[0]!="disk" or info[1]!="0":raise RuntimeError("Select a writable whole disk, not a partition.")
    if confirmation!=disk:raise RuntimeError("Disk confirmation does not match.")
    mounts=subprocess.check_output(["lsblk","-nrpo","NAME,MOUNTPOINTS",disk],text=True)
    mounted=[x for x in mounts.splitlines() if len(x.split(None,1))>1 and x.split(None,1)[1].strip()]
    if mounted:raise RuntimeError("Selected disk has mounted filesystems: "+"; ".join(mounted))
    bootmnt="/run/archiso/bootmnt"
    if Path(bootmnt).exists():
        src=subprocess.run(["findmnt","-nro","SOURCE",bootmnt],text=True,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL).stdout.strip()
        if src.startswith("/dev/"):
            parent=subprocess.run(["lsblk","-nro","PKNAME",src],text=True,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL).stdout.strip()
            srcdisk="/dev/"+parent if parent else src
            if os.path.realpath(srcdisk)==os.path.realpath(disk):raise RuntimeError("Cannot install onto the disk containing the running installer media.")

def main():
    if os.geteuid()!=0:raise RuntimeError("Installer engine must run as root.")
    need_tools()
    c=json.load(sys.stdin)
    disk=str(c.get("disk","")); mode=c.get("mode"); lang=c.get("language"); keymap=c.get("keymap")
    tz=str(c.get("timezone","")); user=str(c.get("username",""))
    rp=str(c.get("root_password","")); up=str(c.get("user_password",""))
    enc=bool(c.get("encrypt",True)); lp=str(c.get("luks_password",""))
    if mode not in ("uefi","bios"):raise RuntimeError("Invalid boot mode.")
    if (mode=="uefi") != Path("/sys/firmware/efi").is_dir():raise RuntimeError("Installer firmware mode does not match selected mode. Reboot installer in the required mode.")
    if lang not in ("en_US.UTF-8","fi_FI.UTF-8","uk_UA.UTF-8"):raise RuntimeError("Unsupported locale.")
    if keymap not in ("us","fi","ua"):raise RuntimeError("Unsupported keyboard layout.")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}",user):raise RuntimeError("Invalid username.")
    if len(rp)<10 or len(up)<10:raise RuntimeError("User and root passwords must be at least 10 characters.")
    if enc and len(lp)<12:raise RuntimeError("LUKS passphrase must be at least 12 characters.")
    if not re.fullmatch(r"[A-Za-z0-9_+./-]+",tz) or not (Path("/usr/share/zoneinfo")/tz).is_file():raise RuntimeError("Invalid timezone.")
    validate_disk(disk,c.get("typed_confirmation",""))
    p1,p2=part_names(disk); cryptname="cryptroot"; opened=False
    try:
        log(f"Target {disk}; {mode}; LUKS2={'yes' if enc else 'no'}")
        log("[1/10] Partitioning target disk")
        run(["wipefs","--all","--force",disk])
        if mode=="uefi":
            run(["parted","-s",disk,"mklabel","gpt"])
            run(["parted","-s",disk,"mkpart","ESP","fat32","1MiB","1025MiB"])
            run(["parted","-s",disk,"set","1","esp","on"])
            run(["parted","-s",disk,"mkpart","DVROOT","1025MiB","100%"])
        else:
            run(["parted","-s",disk,"mklabel","msdos"])
            run(["parted","-s",disk,"mkpart","primary","ext4","1MiB","1025MiB"])
            run(["parted","-s",disk,"set","1","boot","on"])
            run(["parted","-s",disk,"mkpart","primary","1025MiB","100%"])
        run(["partprobe",disk]);run(["udevadm","settle"])
        for _ in range(20):
            if Path(p1).exists() and Path(p2).exists():break
            time.sleep(.5)
        if not Path(p1).exists() or not Path(p2).exists():raise RuntimeError("Partition devices did not appear.")
        log("[2/10] Formatting boot partition")
        run(["mkfs.fat","-F32","-n","DVEFI",p1]) if mode=="uefi" else run(["mkfs.ext4","-F","-L","DVBOOT",p1])
        log("[3/10] Creating system filesystem")
        if enc:
            log("Creating LUKS2. /boot is a separate, unencrypted partition.")
            run(["cryptsetup","luksFormat","--type","luks2","--batch-mode","--key-file","-",p2],lp)
            run(["cryptsetup","open","--key-file","-",p2,cryptname],lp);opened=True
            rootdev="/dev/mapper/"+cryptname
            cryptuuid=subprocess.check_output(["blkid","-s","UUID","-o","value",p2],text=True).strip()
        else:rootdev=p2;cryptuuid=""
        run(["mkfs.ext4","-F","-L","DVROOT",rootdev])
        log("[4/10] Mounting target")
        MNT.mkdir(parents=True,exist_ok=True);run(["mount",rootdev,str(MNT)])
        boot=MNT/"boot";boot.mkdir(parents=True,exist_ok=True);run(["mount",p1,str(boot)])
        log("[5/10] Copying installed system")
        run(["rsync","-aHAX","--numeric-ids","--delete","--info=progress2",
             "--exclude=/dev/***","--exclude=/proc/***","--exclude=/sys/***",
             "--exclude=/run/***","--exclude=/tmp/***","--exclude=/mnt/***",
             "--exclude=/media/***","--exclude=/boot/***","--exclude=/lost+found",
             "--exclude=/var/cache/pacman/pkg/***","/",str(MNT)+"/"],capture=True)
        log("[6/10] Configuring locale, accounts and system")
        (MNT/"etc/hostname").write_text("dv-os\n")
        lg=MNT/"etc/locale.gen"
        text=lg.read_text()
        text=re.sub(r"^#\s*("+re.escape(lang)+r"\s+)",r"\1",text,flags=re.M)
        lg.write_text(text)
        (MNT/"etc/locale.conf").write_text(f"LANG={lang}\n")
        (MNT/"etc/vconsole.conf").write_text(f"KEYMAP={keymap}\n")
        lt=MNT/"etc/localtime"
        if lt.exists() or lt.is_symlink():lt.unlink()
        lt.symlink_to("/usr/share/zoneinfo/"+tz)
        (MNT/"etc/sudoers.d").mkdir(parents=True,exist_ok=True)
        (MNT/"etc/sudoers.d/10-wheel").write_text("%wheel ALL=(ALL:ALL) ALL\n")
        (MNT/"etc/sudoers.d/10-wheel").chmod(0o440)
        for rel in ["etc/systemd/system/getty@tty1.service.d/autologin.conf","etc/systemd/system/getty@tty1.service.d/override.conf","etc/mkinitcpio.conf.d/archiso.conf"]:
            f=MNT/rel
            if f.exists():f.unlink()
        run(["arch-chroot",str(MNT),"systemd-machine-id-setup"],capture=True)
        run(["arch-chroot",str(MNT),"locale-gen"],capture=True)
        run(["arch-chroot",str(MNT),"useradd","-m","-G","wheel,audio,video,storage,users","-s","/bin/bash",user],capture=True)
        run(["arch-chroot",str(MNT),"chpasswd"],f"root:{rp}\n")
        run(["arch-chroot",str(MNT),"chpasswd"],f"{user}:{up}\n")
        log("[7/10] Configuring kernel and initramfs")
        release=subprocess.check_output(["uname","-r"],text=True).strip()
        if not (MNT/"usr/lib/modules"/release).is_dir():raise RuntimeError(f"Kernel modules for live kernel {release} are absent in installed target.")
        sources=[Path("/run/archiso/bootmnt/arch/boot/x86_64/vmlinuz-linux-hardened"),Path("/boot/vmlinuz-linux-hardened"),Path("/boot/vmlinuz-linux")]
        kernel=next((x for x in sources if x.is_file()),None)
        if not kernel:raise RuntimeError("Cannot locate live kernel image to install.")
        shutil.copy2(kernel,boot/"vmlinuz-linux-hardened")
        conf=MNT/"etc/mkinitcpio.conf"; cfg=conf.read_text()
        hooks="base udev autodetect microcode modconf kms keyboard keymap consolefont block"+(" encrypt" if enc else "")+" filesystems fsck"
        replacement="HOOKS=("+hooks+")"
        cfg=re.sub(r"^HOOKS=.*$",replacement,cfg,count=1,flags=re.M) if re.search(r"^HOOKS=.*$",cfg,flags=re.M) else cfg+"\n"+replacement+"\n"
        conf.write_text(cfg)
        archiso_conf=MNT/"etc/mkinitcpio.conf.d/archiso.conf"
        if archiso_conf.exists():archiso_conf.unlink()
        preset=MNT/"etc/mkinitcpio.d/linux-hardened.preset"
        if not preset.exists():
            preset.write_text("ALL_config='/etc/mkinitcpio.conf'\nALL_kver='/boot/vmlinuz-linux-hardened'\nPRESETS=('default' 'fallback')\ndefault_image='/boot/initramfs-linux-hardened.img'\nfallback_image='/boot/initramfs-linux-hardened-fallback.img'\nfallback_options='-S autodetect'\n")
        fstab=subprocess.check_output(["genfstab","-U",str(MNT)],text=True)
        if not fstab.strip():raise RuntimeError("Could not generate fstab.")
        (MNT/"etc/fstab").write_text(fstab)
        rootuuid=subprocess.check_output(["blkid","-s","UUID","-o","value",rootdev],text=True).strip()
        cmd="quiet loglevel=3 apparmor=1 security=apparmor"
        cmd+=f" cryptdevice=UUID={cryptuuid}:cryptroot root=/dev/mapper/cryptroot" if enc else f" root=UUID={rootuuid}"
        grub=f'''GRUB_DEFAULT=0
GRUB_TIMEOUT=5
GRUB_DISTRIBUTOR="DV OS"
GRUB_CMDLINE_LINUX_DEFAULT="{cmd}"
GRUB_CMDLINE_LINUX=""
GRUB_DISABLE_OS_PROBER=true
'''
        (MNT/"etc/default/grub").write_text(grub)
        log("[8/10] Building initramfs")
        run(["arch-chroot",str(MNT),"mkinitcpio","-P"],capture=True)
        initrd=MNT/"boot/initramfs-linux-hardened.img"
        if not initrd.is_file() or initrd.stat().st_size==0:raise RuntimeError("Initramfs generation failed or produced no image.")
        log("[9/10] Installing bootloader")
        if mode=="uefi":
            run(["arch-chroot",str(MNT),"grub-install","--target=x86_64-efi","--efi-directory=/boot","--bootloader-id=DVOS","--removable","--recheck"],capture=True)
            if not (boot/"EFI/BOOT/BOOTX64.EFI").is_file():raise RuntimeError("UEFI removable boot file missing.")
        else:run(["arch-chroot",str(MNT),"grub-install","--target=i386-pc","--recheck",disk],capture=True)
        run(["arch-chroot",str(MNT),"grub-mkconfig","-o","/boot/grub/grub.cfg"],capture=True)
        gc=boot/"grub/grub.cfg"
        if not gc.is_file() or gc.stat().st_size<100:raise RuntimeError("GRUB configuration missing or invalid.")
        gtext=gc.read_text(errors="replace")
        if enc and f"cryptdevice=UUID={cryptuuid}:cryptroot" not in gtext:raise RuntimeError("GRUB config missing LUKS root mapping.")
        if not enc and rootuuid not in gtext:raise RuntimeError("GRUB config missing root UUID.")
        log("[10/10] Enabling services and verifying files")
        for svc in ["NetworkManager.service","ufw.service","apparmor.service"]:
            run(["arch-chroot",str(MNT),"systemctl","enable",svc],capture=True)
        if (MNT/"usr/lib/systemd/system/dnscrypt-proxy.service").exists():
            run(["arch-chroot",str(MNT),"systemctl","enable","dnscrypt-proxy.service"],capture=True)
        for f in [boot/"vmlinuz-linux-hardened",initrd,gc,MNT/"etc/fstab",MNT/"etc/passwd"]:
            if not f.is_file() or f.stat().st_size==0:raise RuntimeError(f"Required installed file missing: {f}")
        log("All installer checks passed. Syncing and unmounting.")
        run(["sync"]);run(["umount","-R",str(MNT)])
        if opened:run(["cryptsetup","close",cryptname]);opened=False
        log("=== DV OS INSTALLATION COMPLETE ===")
    except Exception:
        log("INSTALLATION FAILED. Target may be partially installed; do not boot it.")
        raise
    finally:
        subprocess.run(["umount","-R",str(MNT)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        if opened:subprocess.run(["cryptsetup","close",cryptname],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

if __name__=="__main__":
    try:main()
    except Exception as e:log("FATAL: "+str(e));sys.exit(1)
