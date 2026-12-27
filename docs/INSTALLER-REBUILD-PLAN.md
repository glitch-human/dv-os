# DV OS installer rebuild — audit and remaining work

## Current implementation in this branch

This branch adds a GTK3 installer wizard and a separate installation engine. The wizard collects language, keyboard layout, timezone, target disk, firmware mode, account credentials and an optional LUKS2 passphrase. The engine has explicit disk confirmation, refuses mounted targets and the live installer disk, uses separate UEFI and legacy-BIOS partition layouts, checks critical command exit codes, generates initramfs and GRUB configuration, and verifies key output files before reporting success.

The ISO build script now stages the wizard and engine and explicitly adds their runtime packages.

**This is not yet a standalone installer-only ISO.** The current engine copies the running live DV OS root filesystem onto the target. Removing the live desktop from the ISO without changing that installation model would install an incomplete/minimal installer environment as the target OS. Do not remove the desktop packages until the target installation is changed to use pacstrap or a separately bundled full target root filesystem.

## Important encryption distinction

The current layout encrypts the system/root partition with LUKS2. The EFI System Partition or BIOS /boot partition is separate and remains unencrypted. This is normal for this implementation, but it is not encryption of every byte on the disk. A future design may use a carefully tested encrypted-boot arrangement, but should not claim it without implementing and validating it.

The recovery key/passphrase must be recorded safely by the owner. There is no password recovery if the LUKS passphrase is lost.

## Remaining critical work before real installation

### P0 — build and source validation
- Run bash -n on all shell scripts and Python bytecode compilation on installer files.
- Validate GTK imports and wizard startup in the actual ISO.
- Confirm every package name exists in the current Arch repositories and is present in the ISO.
- Make downloads required or pinned and checksum-verified; do not silently ignore failures for required assets.
- Verify the ISO includes the exact kernel image and matching /usr/lib/modules/<kernel-release> directory.
- Verify the actual boot media mount path and live source-disk detection on hardware and VM.

### P0 — installer correctness
- Test the current engine only on disposable virtual disks.
- Confirm rsync copies the intended live DV OS system, not the installer medium mount or transient runtime state.
- Confirm the installed kernel image, kernel modules and mkinitcpio preset are version-matched.
- Confirm encrypt hook and cryptdevice UUID are present in the generated initramfs/GRUB configuration.
- Confirm GRUB can find the encrypted root at boot and the passphrase prompt unlocks it.
- Validate fstab UUIDs and the mounted EFI/boot partition.
- Add disk capacity checks and explicit display of disk model, capacity and partition table before erase.
- Add a clear warning that interrupted installation leaves the target partially installed.
- Add robust cleanup and log retention for every failure path.
- Ensure all user-supplied values are validated before any disk operation.
- Add a final read-only verification of partition types, filesystem UUIDs, initramfs, kernel and bootloader outputs.

### P0 — test matrix
Use disposable VM disks. Do not test first on a user's real disk.

| Firmware | Encryption | Required result |
|---|---|---|
| UEFI + GPT | LUKS2 | GRUB starts, LUKS unlocks, DV OS reaches login/desktop |
| UEFI + GPT | off | GRUB starts and DV OS reaches login/desktop |
| BIOS + MBR | LUKS2 | GRUB starts, LUKS unlocks, DV OS reaches login/desktop |
| BIOS + MBR | off | GRUB starts and DV OS reaches login/desktop |
| Either | wrong passphrase | Boot fails safely without filesystem corruption |
| Either | failed GRUB/initramfs command | Installer reports failure, never success |
| Either | target is installer medium | Installer refuses to erase it |
| Either | target has mounted partitions | Installer refuses to proceed |

### P1 — make a genuine installer-only ISO
This needs a separate installation architecture, not just hiding the desktop:
1. Create a minimal Archiso profile containing the graphical installer, GTK, disk tools, networking and diagnostics only.
2. Create a maintained target package manifest for the complete installed DV OS (kernel, firmware, desktop, browser, terminal, file manager, settings, map and security components).
3. Change the engine from copying / with rsync to installing the target packages using pacstrap into the mounted target.
4. Stage DV OS configuration files, application files and service definitions into a dedicated payload directory in the ISO and install them into the target.
5. Generate initramfs and bootloader configuration inside the target chroot after package installation.
6. Decide explicitly between online installation and a large offline ISO with a verified local package cache.
7. Make network availability and mirror selection clear in the wizard if online installation is chosen.
8. Build and test both the installer ISO and the resulting installed OS.

Do not use the current rsync engine with a minimal installer-only root.

### P1 — installed desktop and first boot
- Remove live-ISO autologin and live-only systemd overrides from the installed target.
- Create a non-root user and verify graphical login/session startup.
- Verify Openbox, tint2, PCManFM, terminal, browser and launchers after reboot.
- Remove Chromium --no-sandbox from normal desktop launchers. Chromium must run as an unprivileged user.
- Check every desktop entry points to an installed executable and file.
- Ensure the map's local JS/CSS assets are included and distinguish offline vector data from online map tiles.

### P1 — settings and privilege boundary
The current settings server runs with root privileges and offers account, locale, network and package-update actions over a localhost HTTP API without an authorization design. Loopback binding alone is not a sufficient security boundary against other local processes or browser-origin abuse.
- Replace the root HTTP API with a narrow privileged helper over a permission-controlled Unix socket, polkit, or an equivalent authenticated IPC mechanism.
- Validate every action and argument on the privileged side; never pass arbitrary shell commands.
- Add request origin/CSRF protections if any HTTP interface remains.
- Run the GUI/browser as the normal user, not root.
- Test each settings tab on the installed system, including failure and offline cases.

### P2 — build pipeline and architecture
- Refactor the long, repeatedly overridden build.sh into a reproducible profile plus scripts/config payloads.
- Pin external assets and verify checksums.
- Fail the build when a required package, script, UI asset or configuration is missing.
- Add automated tests for XML configs, desktop files, Python modules and installer validation logic.
- Add VM boot/install tests to CI; a successful mkarchiso build alone does not prove installation works.
- Keep the installer profile and installed-system package manifest separate.
- Keep a signed release checksum and publish build metadata with each ISO.

## DeepSeek report corrections
- The repo's current bin/dv-install was still a text-driven Bash installer; it did not provide the requested full graphical setup wizard.
- The repo's current configs/openbox/autostart attempted to start dv-install-gui, but the installer UI was not staged by the build script.
- The BIOS layout was GPT without a BIOS boot partition. This branch uses an MBR layout for legacy BIOS and GPT + ESP for UEFI.
- A GRUB signature/string check in sector 0 is not a sufficient boot verification. The engine instead treats a failed grub-install as fatal and checks the generated GRUB config and UEFI removable boot file. Actual reboot tests are still required.
- mkinitcpio and GRUB commands must never be followed by || true in the critical install path.
- Adding encrypt to mkinitcpio is necessary but not sufficient: the kernel command line, UUID, initramfs image, kernel/modules and GRUB entry must all agree.
- The report's claim of a completed installer-only ISO is aspirational; the current branch still uses the live system as its install source.

## Release gate
Do not publish this installer as stable and do not install it onto a machine containing important data until all P0 checks and the four boot matrix cases pass in disposable VMs, followed by a successful hardware test on a spare disk.