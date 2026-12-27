#!/usr/bin/env python3
"""DV OS graphical installer wizard."""
import json
import os
import subprocess
import threading
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, GLib

ENGINE = "/usr/local/bin/dv-install-engine.py"

def run_cmd(args):
    return subprocess.run(args, text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout

class Installer(Gtk.Window):
    def __init__(self):
        super().__init__(title="DV OS Installer")
        self.set_default_size(850, 720)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.connect("destroy", Gtk.main_quit)
        self.set_border_width(18)

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.add(outer)
        title = Gtk.Label()
        title.set_markup('<span size="xx-large" weight="bold" foreground="#f0b429">DV OS INSTALLER</span>')
        title.set_xalign(0)
        outer.pack_start(title, False, False, 0)
        subtitle = Gtk.Label(label="Install a bootable DV OS system with optional LUKS2 encryption.")
        subtitle.set_xalign(0)
        outer.pack_start(subtitle, False, False, 0)

        grid = Gtk.Grid(column_spacing=14, row_spacing=12)
        outer.pack_start(grid, False, False, 0)
        row = 0

        self.disk = Gtk.ComboBoxText()
        self.disks = {}
        self.refresh_disks()
        self.add_row(grid, row, "Installation disk", self.disk); row += 1

        refresh = Gtk.Button(label="Refresh disks")
        refresh.connect("clicked", lambda *_: self.refresh_disks())
        grid.attach(refresh, 2, 0, 1, 1)

        self.mode = Gtk.ComboBoxText()
        self.mode.append("uefi", "UEFI (detected)" if os.path.isdir("/sys/firmware/efi") else "UEFI")
        self.mode.append("bios", "Legacy BIOS")
        self.mode.set_active_id("uefi" if os.path.isdir("/sys/firmware/efi") else "bios")
        self.add_row(grid, row, "Boot mode", self.mode); row += 1

        self.language = Gtk.ComboBoxText()
        for ident, label in [
            ("en_US.UTF-8", "English"),
            ("fi_FI.UTF-8", "Suomi"),
            ("uk_UA.UTF-8", "Українська"),
        ]:
            self.language.append(ident, label)
        self.language.set_active_id("en_US.UTF-8")
        self.add_row(grid, row, "Language", self.language); row += 1

        self.keymap = Gtk.ComboBoxText()
        for ident, label in [("us", "US"), ("fi", "Finnish"), ("ua", "Ukrainian")]:
            self.keymap.append(ident, label)
        self.keymap.set_active_id("us")
        self.add_row(grid, row, "Keyboard layout", self.keymap); row += 1

        self.timezone = Gtk.Entry()
        self.timezone.set_text("Europe/Helsinki")
        self.add_row(grid, row, "Timezone", self.timezone); row += 1

        self.username = Gtk.Entry()
        self.username.set_text("dvuser")
        self.add_row(grid, row, "Username", self.username); row += 1

        self.userpass = self.password_entry()
        self.add_row(grid, row, "User password (10+ chars)", self.userpass); row += 1

        self.rootpass = self.password_entry()
        self.add_row(grid, row, "Root password (10+ chars)", self.rootpass); row += 1

        self.encrypt = Gtk.CheckButton(label="Encrypt system partition with LUKS2 (recommended)")
        self.encrypt.set_active(True)
        grid.attach(self.encrypt, 1, row, 2, 1); row += 1

        self.lukspass = self.password_entry()
        self.add_row(grid, row, "LUKS passphrase (12+ chars)", self.lukspass); row += 1

        self.disk_confirm = Gtk.Entry()
        self.disk_confirm.set_placeholder_text("Type the full disk path, e.g. /dev/sda")
        self.add_row(grid, row, "Confirm disk erase", self.disk_confirm); row += 1

        warning = Gtk.Label()
        warning.set_markup('<span foreground="#ff6b6b" weight="bold">WARNING: Every partition and all data on the selected disk will be destroyed.</span>')
        warning.set_xalign(0)
        warning.set_line_wrap(True)
        outer.pack_start(warning, False, False, 0)

        self.ack = Gtk.CheckButton(label="I understand that the selected disk will be erased.")
        outer.pack_start(self.ack, False, False, 0)

        self.progress = Gtk.ProgressBar()
        self.progress.set_show_text(True)
        self.progress.set_text("Ready")
        outer.pack_start(self.progress, False, False, 0)

        self.logview = Gtk.TextView()
        self.logview.set_editable(False)
        self.logview.set_monospace(True)
        self.logview.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        scroll = Gtk.ScrolledWindow()
        scroll.set_min_content_height(180)
        scroll.add(self.logview)
        outer.pack_start(scroll, True, True, 0)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        outer.pack_start(buttons, False, False, 0)
        self.install_btn = Gtk.Button(label="ERASE DISK AND INSTALL DV OS")
        self.install_btn.get_style_context().add_class("destructive-action")
        self.install_btn.connect("clicked", self.start_install)
        buttons.pack_end(self.install_btn, False, False, 0)
        quit_btn = Gtk.Button(label="Quit")
        quit_btn.connect("clicked", lambda *_: Gtk.main_quit())
        buttons.pack_end(quit_btn, False, False, 0)

        self.encrypt.connect("toggled", self.toggle_luks)
        self.toggle_luks()

    def add_row(self, grid, row, label, widget):
        lab = Gtk.Label(label=label)
        lab.set_xalign(0)
        grid.attach(lab, 0, row, 1, 1)
        grid.attach(widget, 1, row, 1, 1)

    def password_entry(self):
        entry = Gtk.Entry()
        entry.set_visibility(False)
        entry.set_input_purpose(Gtk.InputPurpose.PASSWORD)
        return entry

    def refresh_disks(self):
        active = self.disk.get_active_id() if hasattr(self, "disk") else None
        self.disk.remove_all()
        self.disks = {}
        try:
            data = json.loads(run_cmd(["lsblk", "-J", "-b", "-d", "-o", "NAME,SIZE,MODEL,TYPE,RO"]))
            for item in data.get("blockdevices", []):
                if item.get("type") != "disk" or item.get("ro"):
                    continue
                path = "/dev/" + item["name"]
                size = int(item.get("size") or 0) / (1024 ** 3)
                model = (item.get("model") or "Disk").strip()
                label = f"{path} — {size:.1f} GB — {model}"
                self.disk.append(path, label)
                self.disks[path] = label
        except Exception:
            pass
        if active and active in self.disks:
            self.disk.set_active_id(active)
        elif self.disks:
            self.disk.set_active(0)

    def toggle_luks(self, *_):
        self.lukspass.set_sensitive(self.encrypt.get_active())

    def append_log(self, line):
        buf = self.logview.get_buffer()
        end = buf.get_end_iter()
        buf.insert(end, line + "\n")
        mark = buf.create_mark(None, buf.get_end_iter(), False)
        self.logview.scroll_to_mark(mark, 0.0, True, 0.0, 1.0)

    def start_install(self, *_):
        disk = self.disk.get_active_id()
        if not disk:
            self.error("No installation disk is available.")
            return
        if not self.ack.get_active():
            self.error("Confirm that the selected disk will be erased.")
            return
        if self.disk_confirm.get_text().strip() != disk:
            self.error(f"Type {disk} exactly in the confirmation field.")
            return
        if self.userpass.get_text() != self.rootpass.get_text() and False:
            pass
        if len(self.userpass.get_text()) < 10 or len(self.rootpass.get_text()) < 10:
            self.error("User and root passwords must be at least 10 characters.")
            return
        if self.encrypt.get_active() and len(self.lukspass.get_text()) < 12:
            self.error("LUKS passphrase must be at least 12 characters.")
            return
        if not self.username.get_text().strip():
            self.error("Enter a username.")
            return
        if self.encrypt.get_active():
            dialog = Gtk.MessageDialog(
                transient_for=self, flags=0, message_type=Gtk.MessageType.WARNING,
                buttons=Gtk.ButtonsType.CANCEL,
                text="Confirm destructive installation"
            )
            dialog.format_secondary_text(
                f"This will erase {disk}. LUKS2 encrypts the system partition; the separate boot partition remains unencrypted. Continue only if you have backed up important data."
            )
            dialog.add_button("Erase disk and continue", Gtk.ResponseType.ACCEPT)
            response = dialog.run()
            dialog.destroy()
            if response != Gtk.ResponseType.ACCEPT:
                return

        config = {
            "disk": disk,
            "typed_confirmation": self.disk_confirm.get_text().strip(),
            "mode": self.mode.get_active_id(),
            "language": self.language.get_active_id(),
            "keymap": self.keymap.get_active_id(),
            "timezone": self.timezone.get_text().strip(),
            "username": self.username.get_text().strip(),
            "user_password": self.userpass.get_text(),
            "root_password": self.rootpass.get_text(),
            "encrypt": self.encrypt.get_active(),
            "luks_password": self.lukspass.get_text() if self.encrypt.get_active() else "",
        }
        self.install_btn.set_sensitive(False)
        self.progress.set_text("Installing — do not power off")
        self.append_log("Starting installation. Do not remove power or installation media.")
        threading.Thread(target=self.worker, args=(config,), daemon=True).start()

    def worker(self, config):
        try:
            proc = subprocess.Popen(
                ["/usr/bin/python3", ENGINE],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, bufsize=1
            )
            payload = json.dumps(config)
            proc.stdin.write(payload)
            proc.stdin.close()
            for line in proc.stdout:
                GLib.idle_add(self.append_log, line.rstrip())
            code = proc.wait()
            GLib.idle_add(self.finished, code)
        except Exception as exc:
            GLib.idle_add(self.append_log, "Installer launch failed: " + str(exc))
            GLib.idle_add(self.finished, 1)
        finally:
            for key in ("user_password", "root_password", "luks_password"):
                config[key] = ""

    def finished(self, code):
        self.install_btn.set_sensitive(True)
        if code == 0:
            self.progress.set_fraction(1.0)
            self.progress.set_text("Installation complete")
            self.append_log("SUCCESS: remove the USB/SD installer and reboot.")
            dialog = Gtk.MessageDialog(
                transient_for=self, flags=0, message_type=Gtk.MessageType.INFO,
                buttons=Gtk.ButtonsType.OK, text="DV OS installation completed"
            )
            dialog.format_secondary_text("The installation checks passed. Remove the installation media and reboot.")
            dialog.run()
            dialog.destroy()
        else:
            self.progress.set_text("Installation failed — see log")
            self.append_log("FAILED: the target may be partially installed. Do not reboot into it.")
            self.error("Installation failed. Review the log for the first error. No success is reported.")

    def error(self, message):
        dialog = Gtk.MessageDialog(
            transient_for=self, flags=0, message_type=Gtk.MessageType.ERROR,
            buttons=Gtk.ButtonsType.OK, text="DV OS Installer"
        )
        dialog.format_secondary_text(message)
        dialog.run()
        dialog.destroy()

if __name__ == "__main__":
    if os.geteuid() != 0:
        print("Run as root.", file=sys.stderr)
        sys.exit(1)
    Installer().show_all()
    Gtk.main()
