#!/usr/bin/env python3
"""DV Settings Server — API on 127.0.0.1:8788"""
import http.server, socketserver, json, subprocess, os, threading, time, pwd, secrets, grp, shutil
from urllib.parse import urlsplit, parse_qs

PORT = 8788
HTML = '/opt/dv-settings/gui/index.html'
TOKEN_FILE = '/run/dv-settings.token'

def load_token():
    try:
        token = open(TOKEN_FILE, encoding='utf-8').read().strip()
        if token: return token
    except FileNotFoundError:
        pass
    token = secrets.token_urlsafe(32)
    fd = os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640)
    with os.fdopen(fd, 'w', encoding='utf-8') as f: f.write(token + chr(10))
    try: os.chown(TOKEN_FILE, 0, grp.getgrnam('wheel').gr_gid)
    except KeyError: pass
    return token

TOKEN = load_token()
state = {'running': False, 'done': False, 'error': None, 'status': '', 'log': ''}

# Fixed command allow-list. The browser cannot supply arbitrary commands.
LAUNCHERS = {
    'appearance': ['xfce4-appearance-settings'],
    'desktop': ['pcmanfm', '--desktop-pref'],
    'notifications': ['xfce4-notifyd-config'],
    'preferred': ['exo-preferred-applications'],
    'panel': ['tint2conf'],
    'window-manager': ['obconf-qt'],
    'display': ['xfce4-display-settings'],
    'keyboard': ['xfce4-keyboard-settings'],
    'mouse': ['xfce4-mouse-settings'],
    'power': ['xfce4-power-manager-settings'],
    'removable': ['thunar-volman-settings'],
    'accessibility': ['xfce4-accessibility-settings'],
    'startup': ['xfce4-session-settings'],
    'all-settings': ['xfce4-settings-manager'],
}

def desktop_session():
    """Find the logged-in Openbox session and its X/DBus environment."""
    for pid in os.listdir('/proc'):
        if not pid.isdigit():
            continue
        proc = '/proc/' + pid
        try:
            if open(proc + '/comm', encoding='utf-8').read().strip() != 'openbox':
                continue
            status = open(proc + '/status', encoding='utf-8').read()
            uid_line = next((line for line in status.splitlines() if line.startswith('Uid:')), '')
            uid = int(uid_line.split()[1])
            account = pwd.getpwuid(uid)
            env = {}
            for entry in open(proc + '/environ', 'rb').read().split(bytes([0])):
                if b'=' in entry:
                    key, value = entry.split(b'=', 1)
                    env[key.decode(errors='ignore')] = value.decode(errors='ignore')
            env.update({'HOME': account.pw_dir, 'USER': account.pw_name,
                        'LOGNAME': account.pw_name, 'PATH': '/usr/local/bin:/usr/bin:/bin',
                        'XDG_RUNTIME_DIR': '/run/user/' + str(uid)})
            env.setdefault('DISPLAY', ':0')
            auth = env.get('XAUTHORITY') or os.path.join(account.pw_dir, '.Xauthority')
            if os.path.isfile(auth):
                env['XAUTHORITY'] = auth
            env.setdefault('DBUS_SESSION_BUS_ADDRESS', 'unix:path=/run/user/' + str(uid) + '/bus')
            return account, env
        except (OSError, ValueError, KeyError, IndexError):
            continue
    raise RuntimeError('No active DV desktop session was found. Log in to the desktop first.')

def launch_desktop_app(app_id):
    command = LAUNCHERS.get(app_id)
    if not command:
        return {'ok': False, 'error': 'Unknown settings tool'}
    executable = shutil.which(command[0])
    if not executable:
        return {'ok': False, 'error': command[0] + ' is not installed'}
    account, env = desktop_session()
    groups = os.getgrouplist(account.pw_name, account.pw_gid)
    subprocess.Popen([executable] + command[1:], env=env, cwd=account.pw_dir,
                     user=account.pw_uid, group=account.pw_gid, extra_groups=groups,
                     start_new_session=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return {'ok': True, 'launched': app_id}

def run(cmd, timeout=30, check=False):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout, r.stderr
    except Exception as e:
        return 1, '', str(e)

# --- NETWORK ---
def network_status():
    _, out, _ = run(['nmcli', '-t', '-f', 'DEVICE,TYPE,STATE,CONNECTION', 'device', 'status'])
    eth = {'connected': False, 'name': ''}
    wifi = {'connected': False, 'ssid': ''}
    for line in out.splitlines():
        parts = line.split(':')
        if len(parts) < 4: continue
        dev, typ, st, conn = parts[0], parts[1], parts[2], parts[3]
        if typ == 'ethernet' and st == 'connected':
            eth = {'connected': True, 'name': conn}
        if typ == 'wifi' and st == 'connected':
            wifi = {'connected': True, 'ssid': conn}
    return {'ethernet': eth, 'wifi': wifi}

def wifi_scan():
    _, out, _ = run(['nmcli', '-t', '-f', 'SSID,SIGNAL,SECURITY', 'device', 'wifi', 'list', '--rescan', 'yes'], timeout=15)
    seen = {}
    for line in out.splitlines():
        parts = line.split(':')
        if len(parts) < 3: continue
        ssid, signal, security = parts[0], parts[1], parts[2]
        if not ssid or ssid in seen: continue
        try:
            seen[ssid] = int(signal)
        except: pass
    nets = [{'ssid': s, 'signal': sig} for s, sig in sorted(seen.items(), key=lambda x: -x[1])]
    return {'networks': nets}

def wifi_connect(ssid, password):
    if not ssid: return {'ok': False, 'error': 'no ssid'}
    # Try existing connection first
    code, _, _ = run(['nmcli', 'connection', 'up', 'id', ssid], timeout=20)
    if code == 0: return {'ok': True}
    if password:
        code, out, err = run(['nmcli', 'device', 'wifi', 'connect', ssid, 'password', password], timeout=30)
    else:
        code, out, err = run(['nmcli', 'device', 'wifi', 'connect', ssid], timeout=30)
    if code == 0: return {'ok': True}
    return {'ok': False, 'error': (err or out or 'connection failed').strip()}

# --- ACCOUNTS ---
def accounts_list():
    users = []
    for p in pwd.getpwall():
        if p.pw_uid >= 1000 and p.pw_uid < 65534:
            users.append({'name': p.pw_name, 'home': p.pw_dir, 'shell': p.pw_shell, 'uid': p.pw_uid})
    return {'users': users}

def accounts_add(name, password):
    if not name or not password: return {'ok': False, 'error': 'name+password required'}
    if not name.replace('_','').replace('-','').isalnum(): return {'ok': False, 'error': 'invalid name'}
    code, _, err = run(['useradd', '-m', '-G', 'audio,video,storage,users', '-s', '/bin/bash', name])
    if code != 0: return {'ok': False, 'error': err or 'useradd failed'}
    code, _, err = run(['chpasswd'], ) if False else (0, '', '')
    p = subprocess.run(['chpasswd'], input=f'{name}:{password}\n', capture_output=True, text=True)
    if p.returncode != 0: return {'ok': False, 'error': p.stderr or 'chpasswd failed'}
    return {'ok': True}

def accounts_passwd(name, password):
    if not name or not password: return {'ok': False, 'error': 'name+password required'}
    p = subprocess.run(['chpasswd'], input=f'{name}:{password}\n', capture_output=True, text=True)
    if p.returncode != 0: return {'ok': False, 'error': p.stderr or 'chpasswd failed'}
    return {'ok': True}

def accounts_delete(name):
    if not name: return {'ok': False, 'error': 'name required'}
    if name == 'root': return {'ok': False, 'error': 'cannot delete root'}
    code, _, err = run(['userdel', '-r', name])
    if code != 0: return {'ok': False, 'error': err or 'userdel failed'}
    return {'ok': True}

# --- LOCALE ---
def locale_get():
    try:
        with open('/etc/locale.conf') as f: c = f.read()
        for line in c.splitlines():
            if line.startswith('LANG='): return {'lang': line.split('=', 1)[1].strip().strip('"')}
    except: pass
    return {'lang': 'en_US.UTF-8'}

def locale_set(lang):
    allowed = ('en_US.UTF-8', 'fi_FI.UTF-8', 'uk_UA.UTF-8')
    if lang not in allowed:
        return {'ok': False, 'error': 'unsupported language'}
    allowed_entries = set(x + ' UTF-8' for x in allowed)
    try:
        path = '/etc/locale.gen'
        try:
            lines = open(path, encoding='utf-8').read().splitlines()
        except FileNotFoundError:
            lines = []
        wanted = lang + ' UTF-8'
        output = []
        found = False
        for line in lines:
            entry = line.lstrip('# ').strip()
            if entry in allowed_entries:
                if entry == wanted:
                    output.append(wanted)
                    found = True
                else:
                    output.append('#' + entry)
            else:
                output.append(line)
        if not found:
            output.append(wanted)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(chr(10).join(output) + chr(10))
        result = subprocess.run(['locale-gen'], capture_output=True, text=True, timeout=120)
        if result.returncode != 0:
            return {'ok': False, 'error': (result.stderr or result.stdout or 'locale-gen failed').strip()}
        with open('/etc/locale.conf', 'w', encoding='utf-8') as f:
            f.write('LANG=' + lang + chr(10))
        return {'ok': True, 'restart_required': True}
    except Exception as e:
        return {'ok': False, 'error': str(e)}

# --- SYSTEM ---
def system_info():
    _, kernel, _ = run(['uname', '-srm'])
    try: hostname = open('/etc/hostname').read().strip()
    except: hostname = '?'
    cpu = '?'
    try:
        for line in open('/proc/cpuinfo'):
            if line.startswith('model name'): cpu = line.split(':',1)[1].strip(); break
    except: pass
    ram = '?'
    try:
        total = avail = 0
        for line in open('/proc/meminfo'):
            if line.startswith('MemTotal:'): total = int(line.split()[1])
            if line.startswith('MemAvailable:'): avail = int(line.split()[1])
        ram = f'{(total-avail)//1024} / {total//1024} MB'
    except: pass
    _, disk, _ = run(['df', '-h', '/'])
    disk_str = '?'
    for line in disk.splitlines()[1:2]:
        parts = line.split()
        if len(parts) >= 5: disk_str = f'{parts[2]} / {parts[1]} ({parts[4]})'
    _, up, _ = run(['uptime', '-p'])
    os_str = '?'
    try:
        for line in open('/etc/os-release'):
            if line.startswith('PRETTY_NAME='): os_str = line.split('=',1)[1].strip().strip('"'); break
    except: pass
    return {'hostname': hostname, 'kernel': kernel, 'cpu': cpu, 'ram': ram, 'disk': disk_str, 'uptime': up, 'os': os_str}

# --- SECURITY (Guard) ---
def security_checks():
    checks = []
    def sysctl(key):
        try: return open('/proc/sys/' + key.replace('.', '/')).read().strip()
        except: return '?'
    def add(name, detail, status): checks.append({'name': name, 'detail': detail, 'status': status})
    v = sysctl('kernel.yama.ptrace_scope')
    add('ptrace_scope', v, 'ok' if v == '2' else 'warn')
    v = sysctl('kernel.dmesg_restrict')
    add('dmesg_restrict', v, 'ok' if v == '1' else 'warn')
    v = sysctl('kernel.unprivileged_bpf_disabled')
    add('unprivileged_bpf', v, 'ok' if v == '1' else 'warn')
    v = sysctl('kernel.kptr_restrict')
    add('kptr_restrict', v, 'ok' if v == '2' else 'warn')
    try: ufw_conf = open('/etc/ufw/ufw.conf').read()
    except: ufw_conf = ''
    add('UFW config', 'ENABLED=yes' if 'ENABLED=yes' in ufw_conf else 'not enabled', 'ok' if 'ENABLED=yes' in ufw_conf else 'warn')
    _, ufw_st, _ = run(['ufw', 'status'])
    add('UFW service', ufw_st.splitlines()[0] if ufw_st else '?', 'ok' if 'active' in ufw_st.lower() else 'warn')
    _, dns, _ = run(['systemctl', 'is-active', 'dnscrypt-proxy'])
    add('DNSCrypt', dns.strip() or '?', 'ok' if dns.strip() == 'active' else 'warn')
    try: aa = open('/sys/module/apparmor/parameters/enabled').read().strip()
    except: aa = '?'
    add('AppArmor', aa, 'ok' if aa == 'Y' else 'warn')
    _, fj, _ = run(['firejail', '--version'])
    fjv = fj.splitlines()[0] if fj else 'not installed'
    add('Firejail', fjv, 'ok' if fjv != 'not installed' else 'bad')
    _, ports, _ = run(['ss', '-tuln'])
    pcount = len([l for l in ports.splitlines() if l.strip()])
    add('Listening ports', f'{pcount} sockets', 'ok' if pcount < 20 else 'warn')
    add('Blacklist file', '/etc/modprobe.d/dv-blacklist.conf', 'ok' if os.path.exists('/etc/modprobe.d/dv-blacklist.conf') else 'warn')
    try: umask = open('/etc/profile.d/dv-umask.sh').read()
    except: umask = ''
    add('Umask profile', '027 set' if '027' in umask else 'not set', 'ok' if '027' in umask else 'warn')
    return {'checks': checks}

# --- UPDATES ---
def updates_run():
    if state['running']: return {'ok': False, 'error': 'already running'}
    state.update({'running': True, 'done': False, 'error': None, 'status': 'Updating...', 'log': ''})
    def work():
        try:
            p = subprocess.Popen(['pacman', '-Syu', '--noconfirm'], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
            for line in p.stdout:
                state['log'] += line
                if len(state['log']) > 50000: state['log'] = state['log'][-50000:]
            p.wait()
            state['done'] = True
            state['running'] = False
            state['status'] = 'Complete' if p.returncode == 0 else f'Exit {p.returncode}'
            if p.returncode != 0: state['error'] = f'pacman exit {p.returncode}'
        except Exception as e:
            state['error'] = str(e)
            state['running'] = False
    threading.Thread(target=work, daemon=True).start()
    return {'ok': True}

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        if self.path in ['/', '/settings', '/settings/']:
            query = parse_qs(urlsplit(self.path).query)
            if query.get('token', [''])[0] != TOKEN:
                self.send_response(403); self.end_headers(); return
            self.serve_html()
        elif self.path.startswith('/api/') and self.headers.get('X-DV-Settings-Token') != TOKEN:
            self.j({'ok': False, 'error': 'Unauthorized'}, 403); return
        elif self.path == '/api/network/status': self.j( network_status() )
        elif self.path == '/api/network/wifi/scan': self.j( wifi_scan() )
        elif self.path == '/api/accounts/list': self.j( accounts_list() )
        elif self.path == '/api/locale': self.j( locale_get() )
        elif self.path == '/api/system': self.j( system_info() )
        elif self.path == '/api/security': self.j( security_checks() )
        elif self.path == '/api/updates/status': self.j( state )
        else: self.send_response(404); self.end_headers()
    def do_POST(self):
        if self.headers.get('X-DV-Settings-Token') != TOKEN:
            self.j({'ok': False, 'error': 'Unauthorized'}, 403); return
        try:
            n = int(self.headers.get('Content-Length', 0))
            d = json.loads(self.rfile.read(n) or b'{}')
            if self.path == '/api/network/wifi/connect': self.j( wifi_connect(d.get('ssid'), d.get('password')) )
            elif self.path == '/api/accounts/add': self.j( accounts_add(d.get('name'), d.get('password')) )
            elif self.path == '/api/accounts/passwd': self.j( accounts_passwd(d.get('name'), d.get('password')) )
            elif self.path == '/api/accounts/delete': self.j( accounts_delete(d.get('name')) )
            elif self.path == '/api/locale': self.j( locale_set(d.get('lang')) )
            elif self.path == '/api/updates/run': self.j( updates_run() )
            elif self.path == '/api/launch': self.j( launch_desktop_app(d.get('id')) )
            else: self.send_response(404); self.end_headers()
        except Exception as e:
            self.j({'ok': False, 'error': str(e)}, 500)
    def serve_html(self):
        try:
            c = open(HTML, 'r', encoding='utf-8').read().replace('__DV_SETTINGS_TOKEN__', TOKEN).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(c)))
            self.end_headers(); self.wfile.write(c)
        except Exception as e:
            self.send_response(404); self.end_headers()
    def j(self, data, status=200):
        b = json.dumps(data).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(b)))
        self.end_headers(); self.wfile.write(b)

if __name__ == '__main__':
    socketserver.TCPServer.allow_reuse_address = True
    with socketserver.TCPServer(('127.0.0.1', PORT), Handler) as httpd:
        print(f'Settings on http://127.0.0.1:{PORT}')
        httpd.serve_forever()
