#!/usr/bin/env python3
"""Local privileged API for the DV OS installer kiosk."""
import http.server, json, os, secrets, subprocess, sys, threading, time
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
                allowed={"disk","disk_identity","confirm_text","partition_mode","efi_partition","root_partition","encryption","luks_pass","root_pass","username","user_pass","locale","keymap","timezone","hostname"}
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
