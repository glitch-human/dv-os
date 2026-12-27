#!/usr/bin/env python3
"""DV OS graphical installation wizard."""
import json, os, re, subprocess, threading, gi
gi.require_version("Gtk","3.0")
from gi.repository import Gtk,GLib
ENGINE="/usr/local/bin/dv-install-engine.py"
class Wizard(Gtk.Window):
 def __init__(self):
  super().__init__(title="DV OS Installer");self.set_default_size(850,700);self.set_border_width(20);self.connect("destroy",Gtk.main_quit)
  root=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=10);self.add(root)
  title=Gtk.Label();title.set_markup('<span size="24000" weight="bold" foreground="#f0b429">DV OS INSTALLER</span>');title.set_xalign(0);root.pack_start(title,False,False,0)
  sub=Gtk.Label(label="Secure system deployment");sub.set_xalign(0);root.pack_start(sub,False,False,0)
  grid=Gtk.Grid(column_spacing=12,row_spacing=9);root.pack_start(grid,False,False,0)
  def row(n,label,w):
   l=Gtk.Label(label=label);l.set_xalign(0);grid.attach(l,0,n,1,1);grid.attach(w,1,n,2,1)
  self.lang=Gtk.ComboBoxText()
  for k,v in [("en_US.UTF-8","English"),("fi_FI.UTF-8","Suomi"),("uk_UA.UTF-8","Українська")]:self.lang.append(k,v)
  self.lang.set_active_id("en_US.UTF-8");row(0,"Language",self.lang)
  self.key=Gtk.ComboBoxText()
  for k,v in [("us","US"),("fi","Finnish"),("ua","Ukrainian")]:self.key.append(k,v)
  self.key.set_active_id("us");row(1,"Keyboard layout",self.key)
  self.tz=Gtk.Entry();self.tz.set_text("Europe/Helsinki");row(2,"Timezone",self.tz)
  self.disk=Gtk.ComboBoxText();self.refresh();row(3,"Installation disk",self.disk)
  b=Gtk.Button(label="Refresh disks");b.connect("clicked",lambda *_:self.refresh());grid.attach(b,3,3,1,1)
  self.mode=Gtk.ComboBoxText();self.mode.append("uefi","UEFI");self.mode.append("bios","Legacy BIOS")
  self.mode.set_active_id("uefi" if os.path.isdir("/sys/firmware/efi") else "bios");self.mode.set_sensitive(False);row(4,"Detected boot mode",self.mode)
  self.enc=Gtk.CheckButton(label="Enable LUKS2 system encryption (recommended)");self.enc.set_active(True);root.pack_start(self.enc,False,False,0)
  self.lp=self.entry("LUKS passphrase — 12 characters minimum",True);root.pack_start(self.lp,False,False,0)
  self.lp2=self.entry("Confirm LUKS passphrase",True);root.pack_start(self.lp2,False,False,0)
  self.user=self.entry("New username",False,"dvuser");root.pack_start(self.user,False,False,0)
  self.up=self.entry("User password — 10 characters minimum",True);root.pack_start(self.up,False,False,0)
  self.up2=self.entry("Confirm user password",True);root.pack_start(self.up2,False,False,0)
  self.rp=self.entry("Root password — 10 characters minimum",True);root.pack_start(self.rp,False,False,0)
  self.rp2=self.entry("Confirm root password",True);root.pack_start(self.rp2,False,False,0)
  self.confirm=self.entry("Type exact disk path, e.g. /dev/sda");row(5,"Confirm disk erase",self.confirm)
  warning=Gtk.Label();warning.set_xalign(0);warning.set_line_wrap(True);warning.set_markup('<span foreground="#ffb454"><b>WARNING:</b> Every partition and all data on the selected disk will be erased. The separate boot partition is not encrypted.</span>');root.pack_start(warning,False,False,0)
  self.ack=Gtk.CheckButton(label="I have backed up my files and understand this will erase the selected disk.");root.pack_start(self.ack,False,False,0)
  self.logbuf=Gtk.TextBuffer();self.logview=Gtk.TextView(buffer=self.logbuf);self.logview.set_editable(False);self.logview.set_monospace(True)
  sc=Gtk.ScrolledWindow();sc.set_min_content_height(180);sc.add(self.logview);root.pack_start(sc,True,True,0)
  self.status=Gtk.Label(label="READY");self.status.set_xalign(0);root.pack_start(self.status,False,False,0)
  self.install=Gtk.Button(label="ERASE DISK AND INSTALL DV OS");self.install.connect("clicked",self.start);root.pack_end(self.install,False,False,0)
  self.show_all()
 def entry(self,placeholder,secret=False,default=""):
  e=Gtk.Entry();e.set_placeholder_text(placeholder);e.set_visibility(not secret)
  if default:e.set_text(default)
  return e
 def refresh(self):
  self.disk.remove_all()
  try:
   out=subprocess.check_output(["lsblk","-dnpo","NAME,SIZE,MODEL,TYPE,RO"],text=True)
   for line in out.splitlines():
    p=line.split(None,4)
    if len(p)>=4 and p[3]=="disk" and (len(p)<5 or p[4]=="0"):self.disk.append(p[0],f"{p[0]} | {p[1]} | {p[2] if len(p)>2 else 'Disk'}")
   if self.disk.get_active_id() is None:self.disk.set_active(0)
  except Exception as e:self.status.set_text("Disk detection error: "+str(e))
 def error(self,s):
  d=Gtk.MessageDialog(transient_for=self,flags=0,message_type=Gtk.MessageType.ERROR,buttons=Gtk.ButtonsType.OK,text="DV OS Installer");d.format_secondary_text(s);d.run();d.destroy()
 def start(self,*_):
  disk=self.disk.get_active_id();user=self.user.get_text().strip();enc=self.enc.get_active()
  if not disk:return self.error("No writable installation disk detected.")
  if not self.ack.get_active():return self.error("Confirm that you understand the disk will be erased.")
  if self.confirm.get_text().strip()!=disk:return self.error("Type the exact disk path shown in the selector.")
  if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}",user):return self.error("Username must use letters, numbers, _ or - (maximum 32).")
  if len(self.up.get_text())<10 or self.up.get_text()!=self.up2.get_text():return self.error("User passwords must match and be at least 10 characters.")
  if len(self.rp.get_text())<10 or self.rp.get_text()!=self.rp2.get_text():return self.error("Root passwords must match and be at least 10 characters.")
  if enc and (len(self.lp.get_text())<12 or self.lp.get_text()!=self.lp2.get_text()):return self.error("LUKS passphrases must match and be at least 12 characters.")
  if not self.tz.get_text().strip():return self.error("Enter a timezone such as Europe/Helsinki.")
  d=Gtk.MessageDialog(transient_for=self,flags=0,message_type=Gtk.MessageType.WARNING,buttons=Gtk.ButtonsType.NONE,text="FINAL DESTRUCTIVE CONFIRMATION")
  d.format_secondary_text(f"ALL DATA ON {disk} WILL BE ERASED. LUKS protects the system partition; /boot remains unencrypted.")
  d.add_button("Cancel",Gtk.ResponseType.CANCEL);d.add_button("ERASE DISK AND INSTALL",Gtk.ResponseType.ACCEPT)
  response=d.run();d.destroy()
  if response!=Gtk.ResponseType.ACCEPT:return
  cfg={"disk":disk,"typed_confirmation":disk,"mode":self.mode.get_active_id(),"language":self.lang.get_active_id(),"keymap":self.key.get_active_id(),"timezone":self.tz.get_text().strip(),"username":user,"user_password":self.up.get_text(),"root_password":self.rp.get_text(),"encrypt":enc,"luks_password":self.lp.get_text() if enc else ""}
  self.install.set_sensitive(False);self.status.set_text("INSTALLING — DO NOT POWER OFF")
  self.append("Starting installer. Do not remove media or power off.")
  threading.Thread(target=self.worker,args=(cfg,),daemon=True).start()
 def append(self,line):
  it=self.logbuf.get_end_iter();self.logbuf.insert(it,line+"\n")
  return False
 def worker(self,cfg):
  try:
   p=subprocess.Popen(["/usr/bin/python3",ENGINE],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,bufsize=1)
   p.stdin.write(json.dumps(cfg));p.stdin.close()
   for line in p.stdout:GLib.idle_add(self.append,line.rstrip())
   code=p.wait();GLib.idle_add(self.finish,code)
  except Exception as e:GLib.idle_add(self.finish,1);GLib.idle_add(self.append,"FATAL: "+str(e))
  finally:
   for k in ("user_password","root_password","luks_password"):cfg[k]=""
 def finish(self,code):
  if code==0:
   self.status.set_text("INSTALLATION COMPLETE — REMOVE INSTALLER MEDIA AND REBOOT")
   self.install.set_label("Installation complete");self.install.set_sensitive(False)
   d=Gtk.MessageDialog(transient_for=self,flags=0,message_type=Gtk.MessageType.INFO,buttons=Gtk.ButtonsType.OK,text="DV OS installed")
   d.format_secondary_text("Verification passed. Remove the installation media and reboot.");d.run();d.destroy()
  else:
   self.status.set_text("INSTALLATION FAILED — DO NOT BOOT TARGET DISK");self.install.set_sensitive(True)
   self.error("Installation failed. Review the log. The target may be partially installed.")
if __name__=="__main__":
 if os.geteuid()!=0:raise SystemExit("Run installer as root.")
 Wizard().show_all();Gtk.main()
