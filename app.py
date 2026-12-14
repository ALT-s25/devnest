"""DevNest · Windows local development manager."""
import concurrent.futures as futures
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import subprocess as sp
import sys
import threading
import time
import psutil
import ctypes
from collections import deque
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parent
HOME = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "DevNest"
SECRET = secrets.token_urlsafe(32)
LOCK = threading.RLock()
jobs = {}
history = {}
SYSTEM = Path(os.environ["SystemRoot"]) / "System32"
PS = SYSTEM / "WindowsPowerShell/v1.0/powershell.exe"
FLAGS = sp.CREATE_NO_WINDOW
TOOLS = {"Python":"python.exe", "Node.js":"node.exe", "Java":"java.exe",
         "JDK":"javac.exe", "Git":"git.exe", "Go":"go.exe", "Rust":"rustc.exe",
         "Docker":"docker.exe", "MySQL":"mysql.exe", "PostgreSQL":"psql.exe",
         "Redis":"redis-cli.exe", "CMake":"cmake.exe", "G++":"g++.exe", "Ollama":"ollama.exe"}
SERVICE = r"^(MySQL|MariaDB|Redis|Memurai|postgresql|MongoDB|MSSQLSERVER|com\.docker\.service|nginx|Apache|RabbitMQ)[\w.-]*$"


def db(sql, args=()):
    with closing(sqlite3.connect(HOME/"projects.db")) as conn, conn:
        return conn.execute(sql, args).fetchall()


def projects():
    return {k:json.loads(v) for k,v in db("SELECT id,data FROM projects")}


def paths():
    valid, issues = [], []
    for entry in os.environ.get("PATH","").split(";"):
        p = Path(os.path.expandvars(entry.strip('"')))
        if not entry or not p.is_absolute() or not p.is_dir():
            issues.append(["无效或相对路径",entry])
        elif p in valid:
            issues.append(["重复路径",entry])
        else:
            valid.append(p)
    return valid, issues


def tool(pair):
    name, binary = pair
    hits = [str(p/binary) for p in dirs if (p/binary).is_file() and p.name.lower()!="windowsapps"]
    version = ""
    if hits:
        try:
            flag = {"Java":"-version","Go":"version","JDK":"-version"}.get(name,"--version")
            out = sp.run([hits[0],flag],capture_output=True,timeout=6,creationflags=FLAGS)
            version = (out.stdout or out.stderr).decode("utf8","replace").splitlines()[0][:110]
        except (OSError,IndexError,sp.TimeoutExpired):
            version = "版本读取失败"
    return dict(name=name,version=version,paths=hits)


import winreg


def registry_jdks():
    def visit(key, depth):
        for value in ("JavaHome", "Path"):
            try:
                path=winreg.QueryValueEx(key,value)[0]
                if isinstance(path,str) and Path(path).is_absolute():
                    yield Path(path)
            except OSError:
                pass
        if depth:
            for i in range(winreg.QueryInfoKey(key)[0]):
                try:
                    with winreg.OpenKey(key,winreg.EnumKey(key,i)) as sub:
                        yield from visit(sub,depth-1)
                except OSError:
                    pass
    for hive in (winreg.HKEY_CURRENT_USER,winreg.HKEY_LOCAL_MACHINE):
        for vendor in ("JavaSoft","Eclipse Adoptium","AdoptOpenJDK","Azul Systems"):
            for view in (winreg.KEY_WOW64_64KEY,winreg.KEY_WOW64_32KEY):
                try:
                    with winreg.OpenKey(hive,"SOFTWARE\\"+vendor,0,winreg.KEY_READ|view) as key:
                        yield from visit(key,5)
                except OSError:
                    pass


def java_inventory(entries):
    found={}
    def add(p,source):
        try:
            p=p.resolve()
            if not (p/"bin/java.exe").is_file():
                return
            if p not in found:
                info={}
                try:
                    with (p/"release").open(encoding="utf8",errors="replace") as f:
                        for line in f:
                            key,_,v=line.partition("=")
                            info[key]=v.strip().strip('"')
                except OSError:
                    pass
                found[p]=dict(home=str(p),version=info.get("JAVA_VERSION","版本未知"),
                    vendor=info.get("IMPLEMENTOR",""),jdk=(p/"bin/javac.exe").is_file(),sources=[])
            if source not in found[p]["sources"]:
                found[p]["sources"].append(source)
        except (OSError,RuntimeError):
            return
    for entry in entries:
        exe=entry/"java.exe"
        if exe.is_file():
            add(exe.resolve().parent.parent,"PATH")
    for key,v in os.environ.items():
        if re.fullmatch(r"(JAVA|JDK)\d*_HOME",key,re.I) and v:
            add(Path(v.strip('"')),key)
    for p in registry_jdks():
        add(p,"注册表")
    roots=[Path.home()/d for d in (".jdks",".gradle/jdks",".sdkman/candidates/java",".jabba/jdk","scoop/apps")]
    for drive in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        root=Path(drive+":/")
        if ctypes.windll.kernel32.GetDriveTypeW(str(root))!=3:
            continue
        roots.extend(root/d for d in ("Java","jdk","dev/java","dev/jdk"))
        for folder_name in ("Program Files","Program Files (x86)"):
            roots.extend(root/folder_name/d for d in ("Java","Eclipse Adoptium","Microsoft","Amazon Corretto","Zulu","BellSoft","AdoptOpenJDK","Semeru"))
    for root in roots:
        try:
            if not root.is_dir():
                continue
            for p in root.iterdir():
                if p.is_dir():
                    add(p,root.name)
                    if root.name=="jdks":
                        add(p/"jdk",root.name)
                    if root.name=="apps":
                        add(p/"current",root.name)
        except OSError:
            continue
    for path, in db("SELECT data FROM projects"):
        for entry in json.loads(path).get("bin","").split(";"):
            if entry and Path(entry).is_absolute():
                add(Path(entry).parent,"项目配置")
    return list(found.values())


def scan():
    global dirs
    dirs, issues = paths()
    with futures.ThreadPoolExecutor(6) as pool:
        tools = list(pool.map(tool,TOOLS.items()))
    return dict(tools=tools,issues=issues,java=java_inventory(dirs))


def shell(script):
    raw = sp.check_output([str(PS),"-NoProfile","-NonInteractive","-Command",
        "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $ErrorActionPreference='Stop';"+script],
        stderr=sp.PIPE,timeout=35,creationflags=FLAGS)
    return json.loads(raw.decode("utf-8-sig"))


def system(kind):
    if kind=="ports":
        return shell("""$names=@{}; Get-Process | ForEach-Object {$names[$_.Id]=$_.ProcessName};
        $rows=Get-NetTCPConnection -State Listen | Sort-Object LocalPort |
        Select-Object LocalAddress,LocalPort,OwningProcess,@{n='Name';e={$names[[int]$_.OwningProcess]}};
        ConvertTo-Json -InputObject @($rows) -Compress""")
    return shell("$rows=Get-Service | Where-Object { $_.Name -match '"+SERVICE+
        "' } | Select-Object Name,DisplayName,@{n='State';e={$_.Status.ToString()}}; ConvertTo-Json -InputObject @($rows) -Compress")


def folder(value):
    if not value or not Path(value).is_absolute() or not Path(value).is_dir():
        raise ValueError("请输入存在的完整项目目录")
    return Path(value).resolve()


def inspect(root):
    tasks, tags, notes = [], [], []
    for sub in ["","frontend","backend","server","client","web","api"]:
        p = root/sub
        if not p.is_dir():
            continue
        def add(tag,cmd):
            tags.append(tag)
            if cmd:
                tasks.append(dict(dir=sub,cmd=cmd))
        if (p/"package.json").is_file():
            data=json.loads((p/"package.json").read_text(encoding="utf-8-sig"))
            scripts=data.get("scripts",{})
            target=next((s for s in ["dev","start","serve"] if s in scripts),None)
            add("Node.js","npm run "+target if target else "")
            if not (p/"node_modules").exists():
                notes.append(f"{sub or '根目录'} 未发现 node_modules，请核对项目依赖")
            if target:
                notes.append(f"{target} → {scripts[target]}")
        if (p/"pom.xml").is_file():
            add("Java",("mvnw.cmd" if (p/"mvnw.cmd").exists() else "mvn")+" spring-boot:run")
        if any((p/f).exists() for f in ["build.gradle","build.gradle.kts"]):
            add("Gradle","gradlew.bat bootRun" if (p/"gradlew.bat").exists() else "gradle bootRun")
        entry=next((s for s in ["app.py","main.py","manage.py"] if (p/s).exists()),None)
        if entry:
            add("Python","python "+entry+(" runserver" if entry=="manage.py" else ""))
        if (p/"go.mod").exists():
            add("Go","go run .")
        if (p/"Cargo.toml").exists():
            add("Rust","cargo run")
        if (p/"index.html").exists() and not (p/"package.json").exists() and not entry:
            add("HTML","python -m http.server 8000 --bind 127.0.0.1")
    return dict(name=root.name,path=str(root),tags=list(dict.fromkeys(tags)),tasks=tasks,notes=notes,bin="")


def log(key,line):
    history.setdefault(key,deque(maxlen=1200)).append(time.strftime("%H:%M:%S ")+line[:4000])


def collect(key,proc):
    for line in proc.stdout:
        log(key,line.decode("utf-8","replace").rstrip())
    log(key,f"进程 {proc.pid} 退出 · {proc.wait()}")


def running(key):
    return [p for p in jobs.get(key,[]) if p.poll() is None]


def stop(key):
    for proc in running(key):
        sp.run([str(SYSTEM/"taskkill.exe"),"/T","/F","/PID",str(proc.pid)],
               capture_output=True,timeout=12,creationflags=FLAGS)
        proc.wait(timeout=4)


import workspace


def environment(item):
    env=os.environ.copy()
    env["PYTHONUNBUFFERED"]="1"
    env["PYTHONIOENCODING"]="utf-8"
    if item["bin"]:
        bins=[folder(x.strip()) for x in item["bin"].split(";") if x.strip()]
        env["PATH"]=";".join(map(str,bins))+";"+env["PATH"]
        for p in bins:
            if (p/"javac.exe").exists():
                env["JAVA_HOME"]=str(p.parent)
                break
    return env


def launch(key,item):
    if running(key):
        raise ValueError("项目已有进程运行")
    root=folder(item["path"])
    env=environment(item)
    jobs[key]=[]
    log(key,"── "+time.strftime("%Y-%m-%d")+" ──")
    try:
        for task in item["tasks"]:
            cwd=folder(str(root/task["dir"]))
            if not cwd.is_relative_to(root):
                raise ValueError("任务目录必须在项目内")
            proc=sp.Popen('"%s" /d /s /c "%s"' % (SYSTEM/"cmd.exe", task["cmd"]),
                          cwd=cwd,env=env,stdout=sp.PIPE,stderr=sp.STDOUT,stdin=sp.DEVNULL,
                          creationflags=FLAGS)
            jobs[key].append(proc)
            log(key,f"启动进程 {proc.pid} · {cwd.name}")
            threading.Thread(target=collect,args=(key,proc),daemon=True).start()
    except Exception:
        stop(key)
        raise


def metrics():
    net=psutil.net_io_counters()
    mem=psutil.virtual_memory()
    stats={}; uptime={}
    with LOCK:
        for k in jobs:
            rss=0
            for proc in running(k):
                try:
                    root=psutil.Process(proc.pid)
                    uptime[k]=max(0,uptime.get(k,0),time.time()-root.create_time())
                    for child in [root]+root.children(recursive=True):
                        rss+=child.memory_info().rss
                except psutil.Error:
                    pass
            stats[k]=round(rss/1048576)
    return dict(cpu=psutil.cpu_percent(interval=0.18),ram=mem.percent,total=round(mem.total/1073741824,1),
                rx=net.bytes_recv,tx=net.bytes_sent,t=time.monotonic(),stats=stats,uptime=uptime)



import webbrowser
demo_server=None
demo_lines=[]


class Sample(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_GET(self):
        if self.path!="/":
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type","text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write((ROOT/"galaxy.html").read_bytes())
        demo_lines.append(time.strftime("%H:%M:%S")+"   GET /   200   浏览器已取得星图页面")


def demo(op):
    global demo_server
    with LOCK:
        if op=="start" and not demo_server:
            demo_server=ThreadingHTTPServer(("127.0.0.1",0),Sample)
            threading.Thread(target=demo_server.serve_forever,daemon=True).start()
            demo_lines.clear()
            demo_lines.append(time.strftime("%H:%M:%S")+"   GitGalaxy 已启动 · 等待浏览器访问")
        if op=="stop" and demo_server:
            demo_server.shutdown()
            demo_server.server_close()
            demo_server=None
            demo_lines.append(time.strftime("%H:%M:%S")+"   服务已停止，端口已释放")
        url="http://127.0.0.1:%d/"%demo_server.server_port if demo_server else ""
        if op=="open" and url:
            webbrowser.open(url)
        return dict(url=url,lines=demo_lines[-6:])


def discover():
    parent=Path(sys.executable).parent if getattr(sys,"frozen",False) else ROOT.parent
    result=[]
    for name in ("GitGalaxy","DropKit","PromptShelf","ReadmeCraft","RepoLens","PortPilot","EnvDoctor"):
        p=parent/name
        if not p.is_dir() and parent.name=="Windows":
            p=parent.parent/name
        if p.is_dir():
            result.append(str(p))
    return result

import shutil
import socket


def checks(item):
    root=folder(item["path"])
    priority=[str(folder(p.strip())) for p in item["bin"].split(";") if p.strip()]
    search=";".join(priority+[os.environ["PATH"]])
    rows=[]
    for task in item["tasks"]:
        cmd=task["cmd"].strip()
        cwd=folder(str(root/task["dir"]))
        if not cwd.is_relative_to(root):
            raise ValueError("任务目录必须在项目内")
        name=cmd.split('"')[1] if cmd.startswith('"') else cmd.split()[0]
        path=shutil.which(name,path=str(cwd)+";"+search)
        if not path or "windowsapps" in path.lower():
            rows.append([False,name,"无法确认命令入口。检查优先目录或在配置里填写完整路径。"])
        else:
            rows.append([True,name,path])
        if name.lower() in ("npm","npm.cmd","pnpm","yarn") and not (cwd/"node_modules").exists():
            rows.append([False,"项目依赖","未找到 node_modules。请先查阅 README 的安装步骤。"])
        match=re.search(r"-m\s+http\.server\s+(\d+)",cmd)
        if match:
            port=int(match[1])
            if not 1<=port<=65535:
                raise ValueError("端口必须在 1 到 65535 之间")
            with socket.socket() as sock:
                try:
                    sock.bind(("127.0.0.1",port))
                    rows.append([True,str(port),"本地端口当前可用"])
                except OSError:
                    rows.append([False,str(port),"端口占用或不可用。点击更换端口，只调整本项目。"])
    return rows


def webports(key):
    ports=set()
    for parent in running(key):
        try:
            proc=psutil.Process(parent.pid)
            children=[proc]+proc.children(recursive=True)
        except psutil.Error:
            continue
        for child in children:
            try:
                for conn in child.net_connections(kind="tcp4"):
                    if conn.status=="LISTEN" and conn.laddr.ip in ("127.0.0.1","0.0.0.0"):
                        ports.add(conn.laddr.port)
            except psutil.Error:
                pass
    return sorted(ports)


import inventory
def action(a,x):
    if a=="projectscan":
        return workspace.discover(x)
    if a in ("ptyPoll","ptyEnd"):
        with workspace.mutex:
            if a=="ptyEnd":
                workspace.sessions.pop(x["key"]).close()
                return True
            return workspace.sessions[x["key"]].poll(x)
    if a=="inventory":
        return inventory.handle(x,HOME,projects(),java_inventory(paths()[0]) if x.get("op") not in ("status","cancel") else [],running)
    if a=="demo":
        return demo(x["op"])
    if a=="discover":
        return discover()

    if a=="metrics":
        return metrics()
    k=x.get("id","")
    if a=="scan":
        return scan()
    if a in ("ports","services"):
        return system(a)
    if a=="service":
        name=x["name"]
        if not re.fullmatch(SERVICE,name,re.I|re.ASCII) or x["op"] not in ["Start","Stop"]:
            raise ValueError("不支持的服务操作")
        return shell(x["op"]+"-Service -Name '"+name+"'; ConvertTo-Json $true")
    if a=="inspect":
        return inspect(folder(x["path"]))
    if a=="browse":
        import tkinter as tk
        from tkinter import filedialog
        win=tk.Tk()
        win.withdraw()
        win.attributes("-topmost",True)
        try:
            return filedialog.askdirectory(parent=win,mustexist=True)
        finally:
            win.destroy()
    with LOCK:
        all_items=projects()
        if a=="state":
            return [dict(v,id=i,pids=[p.pid for p in running(i)]) for i,v in all_items.items()]
        if a=="save":
            if running(k):
                raise ValueError("请先停止项目")
            v=x["item"]
            folder(v["path"])
            if not v["name"].strip() or not v["tasks"] or not all(t["cmd"].strip() for t in v["tasks"]):
                raise ValueError("请填写名称和启动命令")
            k=k or secrets.token_hex(8)
            db("INSERT OR REPLACE INTO projects VALUES(?,?)",(k,json.dumps({j:v[j] for j in ("name","tasks","tags","bin","path")})))
            return k
        if a=="quit":
            for key in jobs:
                stop(key)
            threading.Thread(target=lambda: (time.sleep(0.5),server.shutdown()),daemon=True).start()
            return True
        if a=="ptyNew":
            if k:
                item=all_items[k]
                env=environment(item)
            else:
                item={"path":str(Path.home()),"bin":""}
                env=os.environ.copy()
                if x.get("exe"):
                    entry=next((row for row in inventory.state["rows"] if row["path"]==x["exe"]),None)
                    if not entry or not Path(entry["path"]).is_file():
                        raise ValueError("环境入口不可用，请重新扫描")
                    item["bin"]=entry["bin"]
                    env=environment(item)
                    if entry["name"]=="Java":
                        env["JAVA_HOME"]=str(Path(entry["bin"]).parent)
                    if entry["name"]=="Python":
                        parent=Path(entry["bin"]).parent
                        if (parent/"pyvenv.cfg").exists():
                            env["VIRTUAL_ENV"]=str(parent)
                            env.pop("PYTHONHOME",None)
            if len(workspace.sessions)>=8:raise ValueError("最多同时打开八个终端")
            key=secrets.token_hex(8)
            workspace.sessions[key]=workspace.Session(item,env)
            return key
        item=all_items[k]
        if a in ("details","checks"):
            try:
                rows=checks(item)+workspace.health(item,environment(item))
            except (ValueError,OSError) as exc:
                if a=="checks":raise
                rows=[[False,"目录",str(exc)]]
            if a=="details":
                return dict(workspace.details(item),checks=rows,ports=webports(k))
            return rows
        if a=="free":
            with socket.socket() as sock:
                sock.bind(("127.0.0.1",0))
                return sock.getsockname()[1]
        if a=="status":
            return dict(running=bool(running(k)),ports=webports(k),
                        failed=any(p.poll() not in (None,0) for p in jobs.get(k,[])))
        if a=="openport":
            port=int(x["port"])
            if port not in webports(k):
                raise ValueError("该端口不再由此项目监听")
            return webbrowser.open(f"http://127.0.0.1:{port}/")
        if a=="logs":
            return list(history[k].copy()) if k in history else []
        if a=="start":
            if item!=x["reviewed"]:
                raise ValueError("配置已变化，请刷新")
            launch(k,item)
        elif a=="stop":
            stop(k)
        elif a=="remove" and not running(k):
            db("DELETE FROM projects WHERE id=?",(k,))
        elif a=="terminal":
            sp.Popen([str(SYSTEM/"cmd.exe"),"/d"],cwd=folder(item["path"]),creationflags=sp.CREATE_NEW_CONSOLE)
        elif a=="folder":
            os.startfile(str(folder(item["path"])))
        else:
            raise ValueError("请先停止项目或刷新")
        return True


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def reply(self,data,status=200,html=False):
        self.send_response(status)
        self.send_header("Content-Type",("text/html" if html else "application/json")+"; charset=utf-8")
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Frame-Options","DENY")
        self.send_header("Content-Security-Policy","default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(data if html else json.dumps(data).encode())

    def do_GET(self):
        if self.path in ("/xterm.js","/fit.js","/xterm.css") and self.headers.get("Host")==host:
            self.send_response(200)
            self.send_header("Content-Type","text/css" if self.path.endswith(".css") else "text/javascript")
            self.end_headers()
            self.wfile.write((ROOT/self.path[1:]).read_bytes())
            return
        if self.path!="/" or self.headers.get("Host")!=host:
            return self.reply(None,404)
        self.reply((ROOT/"index.html").read_bytes(),html=True)

    def do_POST(self):
        if (self.headers.get("Host")!=host or self.headers.get("Origin")!="http://"+host or
            self.headers.get("X-DevNest")!=SECRET):
            return self.reply(None,403)
        try:
            n=int(self.headers["Content-Length"])
            if not 0<n<=100000:
                raise ValueError("请求过大")
            self.reply(action(self.path[1:],json.loads(self.rfile.read(n))))
        except sp.CalledProcessError:
            self.reply("Windows 拒绝操作或服务不可用，请检查系统权限和服务状态",400)
        except Exception as exc:
            self.reply(str(exc),400)


if __name__=="__main__":
    HOME.mkdir(parents=True,exist_ok=True)
    db("CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY,data TEXT NOT NULL)")
    import msvcrt
    instance=open(HOME/"unified.lock","a+b")
    try:
        instance.seek(0)
        msvcrt.locking(instance.fileno(),msvcrt.LK_NBLCK,1)
    except OSError:
        instance.seek(1)
        previous=instance.read().decode()
        if re.fullmatch(r"http://127\.0\.0\.1:\d+/#[-\w]+",previous):
            hwnd=ctypes.windll.user32.FindWindowW(None,"DevNest Studio")
            if hwnd:
                ctypes.windll.user32.ShowWindow(hwnd,9)
                ctypes.windll.user32.SetForegroundWindow(hwnd)
        sys.exit()
    server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
    host="127.0.0.1:"+str(server.server_port)
    url="http://"+host+"/#"+SECRET
    instance.seek(0)
    instance.truncate()
    instance.write(b" "+url.encode())
    instance.flush()
    if "--test" in sys.argv:
        pass
    else:
        window=sp.Popen([str(ROOT/"Desktop.exe")]+(["--check"] if "--check" in sys.argv else []),stdin=sp.PIPE,creationflags=FLAGS)
        window.stdin.write((url+"\n").encode())
        window.stdin.close()
        def watch():
            window.wait()
            server.shutdown()
        threading.Thread(target=watch,daemon=True).start()
    server.serve_forever()
    workspace.close_all()
    demo("stop")
    server.server_close()
    for key in jobs:
        stop(key)
    instance.truncate(0)
    instance.close()








