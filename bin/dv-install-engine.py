#!/usr/bin/env python3
"""DV OS installation engine. Run only from the DV OS live environment as root."""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

MNT = Path("/mnt/dv")
LOG = Path("/var/log/dv-install.log")

def log(message):
    line = str(message)
    print(line, flush=True)
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass

def run(args, *, input_text=None, check=True, capture=False):
    log("$ " + " ".join(str(x) for x in args))
    result = subprocess.run(
        [str(x) for x in args],
        input=input_text,
        text=True,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.STDOUT if capture else None,
        check=False,
    )
    if capture and result.stdout:
        for line in result.stdout.splitlines():
            log(line)
    if check and result.returncode:
        raise RuntimeError(f"Command failed ({result.returncode}): {args[0]}")
    return result

def require_programs():
    required = [
        "lsblk", "findmnt", "wipefs", "parted", "partprobe", "udevadm",
        "mkfs.ext4", "mkfs.fat", "cryptsetup", "rsync", "arch-chroot",
        "genfstab", "mkinitcpio", "grub-install", "grub-mkconfig",
        "blkid", "mount", "umount", "systemctl"
    ]
    missing = [p for p in required if shutil.which(p) is None]
    if missing:
        raise RuntimeError("Missing installer tools: " + ", ".join(missing))

def disk_partitions(disk):
    out = subprocess.check_output(
        ["lsblk", "-nrpo", "NAME,MOUNTPOINTS", disk], text=True
    )
    mounted = []
    for line in out.splitlines()[1:]:
        fields = line.split(None, 1)
        if len(fields) == 2 and fields[1].strip():
            mounted.append((fields[0], fields[1].strip()))
    return mounted

def check_target(disk, typed_confirmation):
    if not disk.startswith("/dev/") or not Path(disk).exists():
        raise RuntimeError("Selected disk does not exist.")
    info = subprocess.check_output(
        ["lsblk", "-dnro", "TYPE,RO", disk], text=True
    ).strip().split()
    if len(info) < 2 or info[0] != "disk" or info[1] != "0":
        raise RuntimeError("Target must be a writable whole disk, not a partition.")
    if typed_confirmation != disk:
        raise RuntimeError("Disk confirmation does not exactly match the selected device.")
    mounted = disk_partitions(disk)
    if mounted:
        raise RuntimeError("Target has mounted filesystems: " + ", ".join(f"{d} ({m})" for d, m in mounted))

    # Never allow the live installer medium to be selected as the install target.
    source = subprocess.run(
        ["findmnt", "-nro", "SOURCE", "/run/archiso/bootmnt"],
        text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    ).stdout.strip()
    if source.startswith("/dev/"):
        source_parent = subprocess.run(
            ["lsblk", "-nro", "PKNAME", source],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
        ).stdout.strip()
        source_disk = "/dev/" + source_parent if source_parent else source
        if os.path.realpath(source_disk) == os.path.realpath(disk):
            raise RuntimeError("The selected disk contains the running installer media.")

def partition_names(disk):
    base = os.path.basename(disk)
    if base.startswith(("nvme", "mmcblk", "loop")):
        return disk + "p1", disk + "p2"
    return disk + "1", disk + "2"

def write_grub_defaults(root, root_arg, crypt_uuid):
    cmdline = "quiet loglevel=3 apparmor=1 security=apparmor"
    if crypt_uuid:
        cmdline += f" cryptdevice=UUID={crypt_uuid}:cryptroot root=/dev/mapper/cryptroot"
    else:
        cmdline += f" root={root_arg}"
    content = f'''GRUB_DEFAULT=0
GRUB_TIMEOUT=5
GRUB_DISTRIBUTOR="DV OS"
GRUB_CMDLINE_LINUX_DEFAULT="{cmdline}"
GRUB_CMDLINE_LINUX=""
GRUB_DISABLE_OS_PROBER=true
'''
    (root / "etc/default/grub").write_text(content, encoding="utf-8")

def configure_initramfs(root, encrypted):
    conf = root / "etc/mkinitcpio.conf"
    if not conf.exists():
        raise RuntimeError("Target is missing /etc/mkinitcpio.conf.")
    text = conf.read_text(encoding="utf-8")
    hooks = "base udev autodetect microcode modconf kms keyboard keymap consolefont block"
    if encrypted:
        hooks += " encrypt"
    hooks += " filesystems fsck"
    replacement = "HOOKS=(" + hooks + ")"
    if re.search(r"^HOOKS=.*$", text, flags=re.M):
        text = re.sub(r"^HOOKS=.*$", replacement, text, count=1, flags=re.M)
    else:
        text += "\n" + replacement + "\n"
    conf.write_text(text, encoding="utf-8")
    # Archiso initramfs configuration must never be carried into the installed OS.
    for p in [
        root / "etc/mkinitcpio.conf.d/archiso.conf",
        root / "etc/mkinitcpio.d/archiso.preset",
    ]:
        if p.exists():
            p.unlink()

def copy_kernel(root, boot):
    release = subprocess.check_output(["uname", "-r"], text=True).strip()
    modules = root / "usr/lib/modules" / release
    if not modules.is_dir():
        raise RuntimeError(f"Kernel modules for running kernel {release} are not installed in the target.")
    candidates = [
        Path("/run/archiso/bootmnt/arch/boot/x86_64/vmlinuz-linux-hardened"),
        Path("/run/archiso/bootmnt/arch/boot/x86_64/vmlinuz-linux"),
        Path("/boot/vmlinuz-linux-hardened"),
        Path("/boot/vmlinuz-linux"),
    ]
    source = next((p for p in candidates if p.is_file()), None)
    if source is None:
        for base in [Path("/run/archiso/bootmnt"), Path("/boot")]:
            if base.exists():
                source = next(iter(base.rglob("vmlinuz-linux-hardened")), None)
                if source:
                    break
    if source is None:
        raise RuntimeError("Could not locate the running kernel image on the live ISO.")
    dest = boot / "vmlinuz-linux-hardened"
    shutil.copy2(source, dest)
    log(f"Kernel copied: {source} -> {dest} (release {release})")

def main():
    if os.geteuid() != 0:
        raise RuntimeError("The installer engine must run as root.")
    require_programs()
    config = json.load(sys.stdin)

    disk = str(config.get("disk", ""))
    mode = str(config.get("mode", ""))
    language = str(config.get("language", "en_US.UTF-8"))
    keymap = str(config.get("keymap", "us"))
    timezone = str(config.get("timezone", "UTC"))
    username = str(config.get("username", ""))
    root_password = str(config.get("root_password", ""))
    user_password = str(config.get("user_password", ""))
    encrypt = bool(config.get("encrypt", True))
    luks_password = str(config.get("luks_password", ""))
    typed_confirmation = str(config.get("typed_confirmation", ""))

    if mode not in ("uefi", "bios"):
        raise RuntimeError("Unsupported boot mode.")
    if language not in ("en_US.UTF-8", "fi_FI.UTF-8", "uk_UA.UTF-8"):
        raise RuntimeError("Unsupported language.")
    if keymap not in ("us", "fi", "ua"):
        raise RuntimeError("Unsupported keyboard layout.")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", username):
        raise RuntimeError("Username must contain only letters, numbers, _ or - (max 32 characters).")
    if len(root_password) < 10 or len(user_password) < 10:
        raise RuntimeError("Root and user passwords must each be at least 10 characters.")
    if encrypt and len(luks_password) < 12:
        raise RuntimeError("The disk encryption passphrase must be at least 12 characters.")
    if not re.fullmatch(r"[A-Za-z0-9_+./-]+", timezone) or not (Path("/usr/share/zoneinfo") / timezone).is_file():
        raise RuntimeError("Invalid timezone.")

    check_target(disk, typed_confirmation)
    p1, p2 = partition_names(disk)
    crypt_name = "cryptroot"
    crypt_uuid = ""

    log("DV OS installation starting.")
    log(f"Target: {disk}; boot mode: {mode}; encryption: {'LUKS2' if encrypt else 'disabled'}")
    log("WARNING: the selected disk will be erased.")

    try:
        log("[1/10] Creating partition table...")
        run(["wipefs", "--all", "--force", disk])
        if mode == "uefi":
            run(["parted", "--script", disk, "mklabel", "gpt"])
            run(["parted", "--script", disk, "mkpart", "ESP", "fat32", "1MiB", "1025MiB"])
            run(["parted", "--script", disk, "set", "1", "esp", "on"])
            run(["parted", "--script", disk, "mkpart", "DVROOT", "1025MiB", "100%"])
        else:
            run(["parted", "--script", disk, "mklabel", "msdos"])
            run(["parted", "--script", disk, "mkpart", "primary", "ext4", "1MiB", "1025MiB"])
            run(["parted", "--script", disk, "set", "1", "boot", "on"])
            run(["parted", "--script", disk, "mkpart", "primary", "1025MiB", "100%"])
        run(["partprobe", disk])
        run(["udevadm", "settle"])
        for _ in range(20):
            if Path(p1).exists() and Path(p2).exists():
                break
            time.sleep(0.5)
        if not Path(p1).exists() or not Path(p2).exists():
            raise RuntimeError("The partition devices did not appear after partitioning.")

        log("[2/10] Formatting boot partition...")
        if mode == "uefi":
            run(["mkfs.fat", "-F32", "-n", "DVEFI", p1])
        else:
            run(["mkfs.ext4", "-F", "-L", "DVBOOT", p1])

        log("[3/10] Preparing system partition...")
        if encrypt:
            log("Creating LUKS2 encrypted system partition. The separate boot partition is not encrypted.")
            run(["cryptsetup", "luksFormat", "--type", "luks2", "--batch-mode", "--key-file", "-", p2],
                input_text=luks_password)
            run(["cryptsetup", "open", "--key-file", "-", p2, crypt_name], input_text=luks_password)
            root_device = f"/dev/mapper/{crypt_name}"
            crypt_uuid = subprocess.check_output(["blkid", "-s", "UUID", "-o", "value", p2], text=True).strip()
        else:
            root_device = p2
        run(["mkfs.ext4", "-F", "-L", "DVROOT", root_device])

        log("[4/10] Mounting target filesystems...")
        MNT.mkdir(parents=True, exist_ok=True)
        run(["mount", root_device, str(MNT)])
        boot = MNT / "boot"
        boot.mkdir(parents=True, exist_ok=True)
        run(["mount", p1, str(boot)])

        log("[5/10] Copying the live DV OS system to the target...")
        run([
            "rsync", "-aHAX", "--numeric-ids", "--delete", "--info=progress2",
            "--exclude=/dev/***", "--exclude=/proc/***", "--exclude=/sys/***",
            "--exclude=/run/***", "--exclude=/tmp/***", "--exclude=/mnt/***",
            "--exclude=/media/***", "--exclude=/boot/***", "--exclude=/lost+found",
            "--exclude=/var/cache/pacman/pkg/***",
            "/", str(MNT) + "/"
        ])

        log("[6/10] Configuring language, user and system identity...")
        (MNT / "etc/hostname").write_text("dv-os\n", encoding="utf-8")
        locale_gen = MNT / "etc/locale.gen"
        locale_text = locale_gen.read_text(encoding="utf-8")
        locale_text = re.sub(r"^#\s*" + re.escape(language) + r"\s+", language + " ", locale_text, flags=re.M)
        locale_gen.write_text(locale_text, encoding="utf-8")
        (MNT / "etc/locale.conf").write_text(f"LANG={language}\n", encoding="utf-8")
        (MNT / "etc/vconsole.conf").write_text(f"KEYMAP={keymap}\n", encoding="utf-8")
        localtime = MNT / "etc/localtime"
        if localtime.exists() or localtime.is_symlink():
            localtime.unlink()
        localtime.symlink_to(f"/usr/share/zoneinfo/{timezone}")
        (MNT / "etc/sudoers.d").mkdir(parents=True, exist_ok=True)
        sudoers = MNT / "etc/sudoers.d/10-wheel"
        sudoers.write_text("%wheel ALL=(ALL:ALL) ALL\n", encoding="utf-8")
        sudoers.chmod(0o440)

        # Remove live-ISO autologin and initramfs configuration from the installed OS.
        for p in [
            MNT / "etc/systemd/system/getty@tty1.service.d/autologin.conf",
            MNT / "etc/systemd/system/getty@tty1.service.d/override.conf",
            MNT / "etc/mkinitcpio.conf.d/archiso.conf",
        ]:
            if p.exists():
                p.unlink()
        try:
            subprocess.run(["arch-chroot", str(MNT), "systemd-machine-id-setup"], check=True)
            subprocess.run(["arch-chroot", str(MNT), "locale-gen"], check=True)
            subprocess.run(["arch-chroot", str(MNT), "useradd", "-m", "-G", "wheel,audio,video,storage,users", "-s", "/bin/bash", username], check=True)
            subprocess.run(["arch-chroot", str(MNT), "chpasswd"], input=f"root:{root_password}\n", text=True, check=True)
            subprocess.run(["arch-chroot", str(MNT), "chpasswd"], input=f"{username}:{user_password}\n", text=True, check=True)
        except subprocess.CalledProcessError as e:
            raise RuntimeError(f"Target account or locale setup failed (exit {e.returncode}).")

        log("[7/10] Installing kernel and encrypted-root initramfs configuration...")
        copy_kernel(MNT, boot)
        configure_initramfs(MNT, encrypt)
        preset = MNT / "etc/mkinitcpio.d/linux-hardened.preset"
        if not preset.exists():
            preset.write_text(
                "ALL_config='/etc/mkinitcpio.conf'\n"
                "ALL_kver='/boot/vmlinuz-linux-hardened'\n"
                "PRESETS=('default' 'fallback')\n"
                "default_image='/boot/initramfs-linux-hardened.img'\n"
                "fallback_image='/boot/initramfs-linux-hardened-fallback.img'\n"
                "fallback_options='-S autodetect'\n",
                encoding="utf-8"
            )
        run(["genfstab", "-U", str(MNT)], capture=True)
        fstab = subprocess.check_output(["genfstab", "-U", str(MNT)], text=True)
        (MNT / "etc/fstab").write_text(fstab, encoding="utf-8")
        root_uuid = subprocess.check_output(["blkid", "-s", "UUID", "-o", "value", root_device], text=True).strip()
        root_arg = f"UUID={root_uuid}"
        write_grub_defaults(MNT, root_arg, crypt_uuid)

        log("[8/10] Generating initramfs...")
        run(["arch-chroot", str(MNT), "mkinitcpio", "-P"], capture=True)
        default_initramfs = MNT / "boot/initramfs-linux-hardened.img"
        if not default_initramfs.is_file() or default_initramfs.stat().st_size == 0:
            raise RuntimeError("Kernel initramfs was not generated.")

        log("[9/10] Installing and verifying GRUB...")
        if mode == "uefi":
            run(["arch-chroot", str(MNT), "grub-install", "--target=x86_64-efi",
                 "--efi-directory=/boot", "--bootloader-id=DVOS", "--removable", "--recheck"], capture=True)
            fallback = MNT / "boot/EFI/BOOT/BOOTX64.EFI"
            if not fallback.is_file():
                raise RuntimeError("UEFI removable bootloader file EFI/BOOT/BOOTX64.EFI was not created.")
        else:
            run(["arch-chroot", str(MNT), "grub-install", "--target=i386-pc", "--recheck", disk], capture=True)
        run(["arch-chroot", str(MNT), "grub-mkconfig", "-o", "/boot/grub/grub.cfg"], capture=True)
        grub_cfg = MNT / "boot/grub/grub.cfg"
        if not grub_cfg.is_file() or grub_cfg.stat().st_size < 100:
            raise RuntimeError("GRUB configuration is missing or unexpectedly small.")
        grub_text = grub_cfg.read_text(encoding="utf-8", errors="replace")
        if encrypt and f"cryptdevice=UUID={crypt_uuid}:cryptroot" not in grub_text:
            raise RuntimeError("GRUB configuration does not contain the encrypted-root mapping.")
        if not encrypt and root_uuid not in grub_text:
            raise RuntimeError("GRUB configuration does not contain the target root UUID.")

        log("[10/10] Enabling installed-system services and final checks...")
        for service in ["NetworkManager.service", "ufw.service", "apparmor.service"]:
            run(["arch-chroot", str(MNT), "systemctl", "enable", service], capture=True)
        if shutil.which("dnscrypt-proxy") and (MNT / "usr/lib/systemd/system/dnscrypt-proxy.service").exists():
            run(["arch-chroot", str(MNT), "systemctl", "enable", "dnscrypt-proxy.service"], capture=True)

        if not (MNT / "boot/vmlinuz-linux-hardened").is_file():
            raise RuntimeError("Installed kernel image is missing.")
        if not (MNT / "etc/fstab").is_file() or not (MNT / "etc/fstab").stat().st_size:
            raise RuntimeError("Installed fstab is missing.")
        if not (MNT / "etc/passwd").is_file():
            raise RuntimeError("Installed account database is missing.")

        log("Installation checks passed. Unmounting target...")
        run(["sync"])
        run(["umount", "-R", str(MNT)])
        if encrypt:
            run(["cryptsetup", "close", crypt_name])
        log("=== DV OS INSTALLATION COMPLETE ===")
        log("Remove the installer media and boot the installed disk.")
        return 0
    except Exception:
        log("INSTALLATION FAILED. The target may be partially installed; do not reboot into it.")
        raise
    finally:
        subprocess.run(["umount", "-R", str(MNT)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if encrypt:
            subprocess.run(["cryptsetup", "close", crypt_name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        log("FATAL: " + str(exc))
        sys.exit(1)
