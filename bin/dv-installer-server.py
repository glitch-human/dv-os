#!/usr/bin/env python3
"""Local privileged API for the DV OS installer kiosk."""
import http.server, json, os, re, secrets, subprocess, sys, threading, time
from urllib.parse import urlsplit, parse_qs
from pathlib import Path

PORT=8789
GUI=Path("/opt/dv-installer/index.html")
ENGINE="/usr/local/bin/dv-install-engine.py"
state={"running":False,"done":False,"error":None,"step":0,"step_name":"Ready","percent":0,"log":[]}
lock=threading.RLock()
token=secrets.token_urlsafe(32)

def disks():
    raw=subprocess.check_output(["lsblk","-J","-b","-o","NAME,PATH,TYPE,SIZE,MODEL,SERIAL,TRAN,RM,RO,MOUNTPOINTS"],text=True,timeout=10)
    media=subprocess.run(["findmnt","-n","-o","SOURCE","/run/archiso/bootmnt"],text=True,capture_output=True,timeout=5).stdout.strip()
    media_real=os.path.realpath(media.split("[",1)[0]) if media.startswith("/dev/") else ""
    if media_real:
        parent=subprocess.run(["lsblk","-no","PKNAME",media_real],text=True,capture_output=True).stdout.strip()
        if parent: media_real=os.path.realpath("/dev/"+parent)
    result=[]
    def walk(items):
        for item in items:
            if item.get("type")=="disk":
                path=item.get("path") or "/dev/"+item["name"]
                try:
                    mounts=subprocess.check_output(["lsblk","-nrpo","MOUNTPOINT",path],text=True).splitlines()
                    mounted=any(x.strip() for x in mounts)
                except Exception: mounted=True
                removable = item.get("rm") in (True, 1, "1")
                excluded=(os.path.realpath(path)==media_real or item.get("ro") in (True,1,"1") or mounted or not (removable or item.get("tran") == "usb"))
                result.append({"path":path,"name":item["name"],"size":item.get("size",0),
                    "model":(item.get("model") or "").strip(),"serial":(item.get("serial") or "").strip(),
                    "transport":item.get("tran") or "","removable":removable,
                    "excluded":excluded,"reason":"Installer media, mounted/read-only, or fixed internal disk (blocked for USB testing)" if excluded else ""})
            walk(item.get("children",[]))
    walk(json.loads(raw).get("blockdevices",[]))
    return result

def locale_options():
    """Return every UTF-8 locale supported by the glibc data bundled in this ISO."""
    supported=Path("/usr/share/i18n/SUPPORTED")
    rows={}
    if supported.is_file():
        for raw in supported.read_text(encoding="utf-8",errors="replace").splitlines():
            line=raw.strip()
            if not line or line.startswith("#"): continue
            fields=line.split()
            if len(fields)<2 or fields[1].upper()!="UTF-8": continue
            value=fields[0]
            rows[value]=value
    if not rows:
        locale_gen=Path("/etc/locale.gen")
        if locale_gen.is_file():
            for raw in locale_gen.read_text(encoding="utf-8",errors="replace").splitlines():
                line=raw.lstrip("# ").strip()
                fields=line.split()
                if len(fields)>=2 and fields[1].upper()=="UTF-8":
                    rows[fields[0]]=fields[0]
    result=[]
    locale_root=Path("/usr/share/i18n/locales")
    for value in sorted(rows,key=str.casefold):
        base=value.split(".",1)[0].split("@",1)[0]
        language=territory=""
        source=locale_root/base
        if source.is_file():
            try:
                inside=False
                for line in source.read_text(encoding="utf-8",errors="replace").splitlines():
                    if line.strip()=="LC_IDENTIFICATION": inside=True; continue
                    if inside and line.strip()=="END LC_IDENTIFICATION": break
                    if inside:
                        m=re.match(r'^\s*(language|territory)\s+"(.*?)"',line)
                        if m:
                            if m.group(1)=="language": language=m.group(2)
                            else: territory=m.group(2)
            except OSError:
                pass
        descriptor=" — ".join(x for x in (language,territory) if x)
        label=(descriptor+" · "+value) if descriptor else value
        result.append({"value":value,"label":label})
    return result

def keymap_options():
    """Enumerate all keymap files included by the kbd package."""
    root=Path("/usr/share/kbd/keymaps")
    result=[]
    if root.is_dir():
        suffixes=(".map.gz",".map.xz",".map.bz2",".map")
        for path in root.rglob("*"):
            try:
                if not path.is_file(): continue
                filename=path.name
                suffix=next((x for x in suffixes if filename.endswith(x)),None)
                if not suffix: continue
                value=(path.relative_to(root).as_posix())[:-len(suffix)]
                if not value or value.startswith("../"): continue
                label=Path(value).name
                if "/" in value: label += " — " + value
                result.append({"value":value,"label":label})
            except (OSError,ValueError):
                continue
    unique={x["value"]:x for x in result}
    return sorted(unique.values(),key=lambda x:x["value"].casefold())

def xkb_options():
    """Read layouts and per-layout variants from xkeyboard-config's base.lst."""
    path=Path("/usr/share/X11/xkb/rules/base.lst")
    layouts=[]
    variants=[]
    section=""
    if path.is_file():
        for raw in path.read_text(encoding="utf-8",errors="replace").splitlines():
            line=raw.strip()
            if not line: continue
            if line.startswith("!"):
                section=line[1:].strip().lower()
                continue
            fields=line.split(None,1)
            if len(fields)<2: continue
            code,description=fields[0],fields[1].strip()
            if section=="layout":
                layouts.append({"value":code,"label":code+" — "+description})
            elif section=="variant":
                m=re.match(r"^([^:]+):\s*(.*)$",description)
                if m:
                    layout_names=[x.strip() for x in m.group(1).split(",") if x.strip()]
                    for layout in layout_names:
                        variants.append({"layout":layout,"value":code,"label":code+" — "+m.group(2)})
    return {
        "layouts":sorted({x["value"]:x for x in layouts}.values(),key=lambda x:x["value"].casefold()),
        "variants":sorted(variants,key=lambda x:(x["layout"].casefold(),x["value"].casefold()))
    }

def timezone_options():
    """Enumerate timezone files and aliases from tzdata, excluding metadata/duplicates."""
    root=Path("/usr/share/zoneinfo")
    excluded={"zone.tab","zone1970.tab","iso3166.tab","leap-seconds.list",
              "leapseconds","tzdata.zi","+VERSION","localtime","posixrules","Factory"}
    result=[]
    if root.is_dir():
        for current,dirs,files in os.walk(root,followlinks=False):
            rel_dir=Path(current).relative_to(root)
            dirs[:]=[d for d in dirs if d not in ("posix","right")]
            for filename in files:
                rel=(rel_dir/filename).as_posix()
                if rel in excluded or filename.startswith("."): continue
                path=Path(current)/filename
                try:
                    if path.is_file(): result.append(rel)
                except OSError:
                    continue
    return sorted(set(result),key=str.casefold)

def installer_options():
    locales=locale_options()
    keymaps=keymap_options()
    xkb=xkb_options()
    timezones=timezone_options()
    def choose_default(candidates,preferred,fallback):
        values={x["value"] if isinstance(x,dict) else x for x in candidates}
        return preferred if preferred in values else fallback if fallback in values else (next(iter(sorted(values))) if values else "")
    current_locale="en_US.UTF-8"
    try:
        for line in Path("/etc/locale.conf").read_text().splitlines():
            if line.startswith("LANG="): current_locale=line.split("=",1)[1].strip().strip('"')
    except OSError: pass
    current_keymap="us"
    try:
        for line in Path("/etc/vconsole.conf").read_text().splitlines():
            if line.startswith("KEYMAP="): current_keymap=line.split("=",1)[1].strip()
    except OSError: pass
    current_timezone=""
    zoneinfo_root=Path("/usr/share/zoneinfo")
    try:
        localtime=Path("/etc/localtime")
        resolved=Path(os.path.realpath(localtime))
        current_timezone=resolved.relative_to(zoneinfo_root).as_posix()
    except (OSError,ValueError,NameError):
        pass
    return {
        "locales":locales,
        "keymaps":keymaps,
        "xkb_layouts":xkb["layouts"],
        "xkb_variants":xkb["variants"],
        "timezones":timezones,
        "defaults":{
            "locale":choose_default(locales,current_locale,"en_US.UTF-8"),
            "keymap":choose_default(keymaps,current_keymap,next((x["value"] for x in keymaps if x["value"].endswith("/qwerty/us")),next((x["value"] for x in keymaps if x["value"].endswith("/us")),"us"))),
            "xkb_layout":choose_default(xkb["layouts"],"us","us"),
            "xkb_variant":"",
            "timezone":choose_default(timezones,current_timezone,"UTC")
        }
    }

def partition_list(disk):
    selected = {d["path"]: d for d in disks()}.get(disk)
    if not selected or selected["excluded"]:
        raise ValueError("Selected target disk is unavailable or unsafe")
    subprocess.run(["partprobe",disk],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    subprocess.run(["udevadm","settle"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    raw = subprocess.check_output(
        ["lsblk","-J","-b","--tree","-o","NAME,PATH,TYPE,SIZE,FSTYPE,PARTTYPE,PARTLABEL,MOUNTPOINTS",disk],
        text=True,timeout=10)
    tree = json.loads(raw).get("blockdevices",[])
    children = tree[0].get("children",[]) if tree else []
    return [{"path":p.get("path"),"size":p.get("size",0),"filesystem":p.get("fstype") or "",
             "parttype":p.get("parttype") or "","label":p.get("partlabel") or "",
             "mounted":any(x for x in (p.get("mountpoints") or []))}
            for p in children if p.get("type")=="part"]

def log(message):
    with lock:
        state["log"].append(str(message)[:1000])
        state["log"]=state["log"][-500:]

def start_install(data):
    with lock:
        if state["running"]: return False,"An installation is already running"
        state.update({"running":True,"done":False,"error":None,"step":0,"step_name":"Starting","percent":0,"log":[]})
    def worker():
        try:
            proc=subprocess.Popen([sys.executable,ENGINE],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,bufsize=1)
            proc.stdin.write(json.dumps(data))
            proc.stdin.close()
            for line in proc.stdout:
                try: event=json.loads(line)
                except json.JSONDecodeError: log(line); continue
                if event.get("type")=="progress":
                    with lock:
                        state["step"]=event.get("step",0); state["step_name"]=event.get("step_name",""); state["percent"]=event.get("percent",0)
                    log(event.get("message",""))
                elif event.get("type")=="log": log(event.get("message",""))
                elif event.get("type")=="error":
                    with lock: state["error"]=event.get("error","Installation failed")
                elif event.get("type")=="done":
                    with lock: state["done"]=True
            code=proc.wait(timeout=7200)
            if code!=0:
                with lock: state["error"]=state["error"] or "Installer engine exited with code "+str(code)
            elif not state["done"]:
                with lock: state["error"]="Installer exited without a completion event"
        except Exception as exc:
            with lock: state["error"]=str(exc)
        finally:
            with lock: state["running"]=False
    threading.Thread(target=worker,daemon=True).start()
    return True,None

class Handler(http.server.BaseHTTPRequestHandler):
    server_version="DVInstaller/1"
    def log_message(self,*_): pass
    def send_json(self,payload,status=200):
        body=json.dumps(payload).encode()
        self.send_response(status); self.send_header("Content-Type","application/json; charset=utf-8")
        self.send_header("Cache-Control","no-store"); self.send_header("Content-Length",str(len(body)))
        self.end_headers(); self.wfile.write(body)
    def do_GET(self):
        if self.path=="/":
            try:
                body=GUI.read_text(encoding="utf-8").replace("__DV_INSTALL_TOKEN__",token).encode()
                self.send_response(200); self.send_header("Content-Type","text/html; charset=utf-8")
                self.send_header("Cache-Control","no-store"); self.send_header("Content-Length",str(len(body)))
                self.end_headers(); self.wfile.write(body)
            except Exception as exc: self.send_error(500,str(exc))
        elif self.path=="/api/options":
            try:
                options=installer_options()
                if not options["locales"] or not options["keymaps"] or not options["xkb_layouts"] or not options["timezones"]:
                    raise RuntimeError("Installer option data is incomplete: glibc locales, kbd keymaps, XKB rules and tzdata are required in the ISO")
                self.send_json(options)
            except Exception as exc: self.send_json({"error":str(exc)},500)
        elif self.path=="/api/disks":
            try: self.send_json({"disks":disks()})
            except Exception as exc: self.send_json({"error":str(exc)},500)
        elif self.path.startswith("/api/partitions?"):
            try:
                query=parse_qs(urlsplit(self.path).query)
                disk=query.get("disk",[""])[0]
                self.send_json({"partitions":partition_list(disk)})
            except Exception as exc: self.send_json({"error":str(exc)},400)
        elif self.path=="/api/progress":
            with lock: snapshot=dict(state)
            snapshot["log"]=snapshot["log"][-100:]
            self.send_json(snapshot)
        else: self.send_error(404)
    def do_POST(self):
        if self.headers.get("X-DV-Installer-Token")!=token:
            self.send_error(403); return
        if self.path=="/api/install":
            try:
                length=int(self.headers.get("Content-Length","0"))
                if length<=0 or length>16384: self.send_json({"error":"Invalid request size"},400); return
                data=json.loads(self.rfile.read(length))
                allowed={"disk","disk_identity","confirm_text","partition_mode","efi_partition","root_partition","encryption","luks_pass","root_pass","username","user_pass","locale","keymap","xkb_layout","xkb_variant","timezone","hostname"}
                if set(data)-allowed: self.send_json({"error":"Unexpected configuration fields"},400); return
                selected={d["path"]:d for d in disks()}.get(data.get("disk"))
                if not selected or selected["excluded"]: self.send_json({"error":"Selected disk is unavailable or unsafe"},400); return
                identity={"size":selected["size"],"model":selected["model"],"serial":selected["serial"]}
                if data.get("disk_identity")!=identity: self.send_json({"error":"Disk identity changed. Refresh the disk list."},409); return
                if data.get("confirm_text")!="ERASE "+data.get("disk",""): self.send_json({"error":"Destructive confirmation does not match target disk"},400); return
                ok,error=start_install(data)
                self.send_json({"ok":ok,"error":error},200 if ok else 409)
            except Exception as exc: self.send_json({"error":str(exc)},400)
        elif self.path=="/api/partition-editor":
            try:
                length=int(self.headers.get("Content-Length","0"))
                if length<=0 or length>4096: self.send_json({"error":"Invalid request size"},400); return
                data=json.loads(self.rfile.read(length))
                disk=data.get("disk","")
                selected={d["path"]:d for d in disks()}.get(disk)
                if not selected or selected["excluded"]:
                    self.send_json({"error":"Selected target disk is unavailable or unsafe"},400); return
                env=os.environ.copy()
                env["DISPLAY"]=":0"
                env["XAUTHORITY"]="/root/.Xauthority"
                subprocess.Popen(["xterm","-T","DV OS Manual Partitioning","-e","cfdisk",disk],env=env)
                self.send_json({"ok":True})
            except Exception as exc: self.send_json({"error":str(exc)},500)
        elif self.path=="/api/reboot":
            with lock:
                if state["running"] or not state["done"] or state["error"]:
                    self.send_json({"error":"Installation has not completed successfully"},409); return
            subprocess.Popen(["systemctl","reboot"]); self.send_json({"ok":True})
        else: self.send_error(404)

if __name__=="__main__":
    if os.geteuid()!=0: raise SystemExit("DV installer backend must run as root")
    from http.server import ThreadingHTTPServer
    ThreadingHTTPServer(("127.0.0.1",PORT),Handler).serve_forever()
