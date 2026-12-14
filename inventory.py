"""Read-only Windows development tool discovery. No executable probing."""
import ctypes as ct
import json
import os
import re
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path
import psutil

names=dict(zip("java python node git go rustc docker mysql psql redis-cli cmake g++ clang cl mvn gradle".split(),
               "Java Python Node.js Git Go Rust Docker MySQL PostgreSQL Redis CMake G++ LLVM MSVC Maven Gradle".split()))
FILES={k+(".cmd" if k=="mvn" else ".bat" if k=="gradle" else ".exe"):v for k,v in names.items()}
state=dict(running=False,count=0,errors=0,rows=[],scope="",skipped=0)
lock=threading.Lock()
cancel=threading.Event()


def drives():
    return [d+":/" for d in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if ct.windll.kernel32.GetDriveTypeW(d+":/")==3]


def version(p):
    if p.name.lower()=="java.exe":
        release=p.parent.parent/"release"
        if release.is_file():
            with release.open("rb") as f:
                m=re.search(rb'(?m)^JAVA_VERSION="([^"]+)"',f.read(65536))
                if m:
                    return m[1].decode(errors="replace")
    lib=ct.windll.version
    size=lib.GetFileVersionInfoSizeW(str(p),None)
    if 0<size<4000000:
        data=ct.create_string_buffer(size)
        ptr=ct.c_void_p()
        n=ct.c_uint()
        if lib.GetFileVersionInfoW(str(p),0,size,data) and lib.VerQueryValueW(data,"\\",ct.byref(ptr),ct.byref(n)) and n.value>=24:
            v=ct.cast(ptr,ct.POINTER(ct.c_uint32))
            a,b=v[4],v[5]
            return ".".join(map(str,[a>>16,a&65535,b>>16,b&65535]))
    return "未知"


def manager(p):
    text=p.as_posix().lower()
    for key,name in [("conda-meta","Conda"),("/.jdks/","JetBrains"),("/.volta/","Volta"),("/nvm/","NVM"),("/fnm","fnm"),("/.pyenv/","pyenv"),("/.rustup/","rustup"),("/.gradle/","Gradle"),("/jbr/","IDE 内置")]:
        if key in text:
            return name
    if (p.parent/"conda-meta").is_dir():
        return "Conda"
    if (p.parent.parent/"pyvenv.cfg").exists():
        return "venv"
    return ""


def ide(projects):
    appdata=Path(os.getenv("APPDATA",Path.home()))
    for xml in (appdata/"JetBrains").glob("*/options/jdk.table.xml"):
        try:
            if xml.stat().st_size>4000000:continue
            for node in ET.parse(xml).iter("homePath"):
                yield node.get("value","").replace("$USER_HOME$",str(Path.home())),xml.parents[1].name
        except (ET.ParseError,OSError):
            continue
    configs=[appdata/"Code/User/settings.json"]
    configs.extend(Path(v["path"])/".vscode/settings.json" for v in projects.values())
    for file in configs:
        try:
            if file.stat().st_size>2000000:continue
            text=file.read_text(encoding="utf-8-sig",errors="replace")
            for match in re.finditer(r'"(?:python.defaultInterpreterPath|python.pythonPath|java.home|java.jdt.ls.java.home|path|typescript.tsdk)"\s*:\s*("(?:\\.|[^"\\])*")',text):
                value=json.loads(match[1]).replace("$"+"{workspaceFolder}",str(file.parents[1]))
                yield os.path.expandvars(value),"VS Code"
        except (OSError,ValueError):
            continue


def quick(projects,java,custom):
    for p in os.get_exec_path():
        yield p,"PATH"
    for item in java:
        yield item["home"],"Java 清单"
    yield from ide(projects)
    for item in projects.values():
        for entry in item["bin"].split(";"):
            yield entry,"项目配置"
        for sub in [".venv","venv"]:
            yield Path(item["path"])/sub,"项目环境"
    for entry in custom:
        yield entry,"手动目录"
    home=Path.home()
    local=Path(os.getenv("LOCALAPPDATA",home))
    for var in ["NVM_HOME","VOLTA_HOME","CONDA_PREFIX","PYENV_ROOT","FNM_DIR"]:
        if os.getenv(var):
            p=Path(os.getenv(var))
            yield p,var
            for child in p.glob("*"):
                yield child,var
    for parent in [home/"miniconda3",home/"anaconda3",home/".conda"]:
        yield parent,"Conda"
        for child in (parent/"envs").glob("*"):
            yield child,"Conda"
    for parent in [local/"Programs/Python",local/"nvm",local/"Volta/tools/image/node",home/".volta/tools/image/node",home/".pyenv/pyenv-win/versions",home/".rustup/toolchains"]:
        for child in parent.glob("*"):
            yield child,"版本管理目录"


def run(roots,projects,java,custom,cache):
    found={}
    def record(file,source):
        try:
            if file.name.lower() not in FILES or not file.is_file():return
            real=file.resolve()
            key=(real.parent,FILES[file.name.lower()])
            if key not in found:
                found[key]=dict(name=key[1],path=str(real),bin=str(real.parent),version=version(real),sources=[])
            for label in [source,manager(real)]:
                if label and label not in found[key]["sources"]:
                    found[key]["sources"].append(label)
        except (OSError,RuntimeError,ValueError):
            state["errors"]+=1
    def error(exc):
        state["errors"]+=1
    try:
        for raw,label in quick(projects,java,custom):
            if cancel.is_set():return
            p=Path(raw)
            if not p.is_absolute() or str(p).startswith("\\\\"):continue
            if p.is_file():
                record(p,label)
            else:
                for directory in [p,p/"bin",p/"Scripts"]:
                    if directory.is_dir():
                        for name in FILES:record(directory/name,label)
        for root in roots:
            stack=[root]
            while stack:
                if cancel.is_set():return
                path=stack.pop()
                state["count"]+=1
                if state["count"]%1000==0:time.sleep(.005)
                try:
                    with os.scandir(path) as it:
                        for e in it:
                            if cancel.is_set():return
                            if e.is_dir(follow_symlinks=False):
                                if e.name.lower() in ("$recycle.bin","system volume information") or e.is_junction() or e.is_symlink():
                                    state["skipped"]+=1
                                else:stack.append(e.path)
                            elif e.name.lower() in FILES and not e.is_symlink():
                                record(Path(e.path),"深度扫描")
                except OSError as exc:error(exc)
        if not cancel.is_set():
            rows=sorted(found.values(),key=lambda v:(v["name"],v["bin"]))
            cache.write_text(json.dumps(rows),encoding="utf8")
            state["rows"]=rows
    except Exception as exc:
        state["message"]=str(exc)
    finally:
        if cancel.is_set():state["message"]="已取消，保留上次结果"
        state["running"]=False


def handle(x,home,projects,java,running):
    cache=home/"inventory.json"
    pref=home/"roots.json"
    with lock:
        custom=json.loads(pref.read_text()) if pref.exists() else []
        if not state["rows"] and cache.exists() and not state["running"]:
            state["rows"]=json.loads(cache.read_text())
        op=x.get("op")
        if op=="cancel":cancel.set()
        if op in ("add","remove","full","quick","custom"):
            if state["running"]:raise ValueError("请先等待或取消当前扫描")
            if op=="add":
                p=Path(x["path"])
                if not p.is_absolute() or not p.is_dir():raise ValueError("请选择有效目录")
                if str(p) not in custom:custom.append(str(p))
            if op=="remove":custom.remove(x["path"])
            pref.write_text(json.dumps(custom))
            roots=drives() if op=="full" else custom if op!="quick" else []
            state.update(running=True,count=0,errors=0,skipped=0,scope=op,message="")
            cancel.clear()
            threading.Thread(target=run,args=(roots,projects,java,custom,cache),daemon=True).start()
        observed={}
        for key in projects:
            for proc in running(key):
                try:
                    for child in psutil.Process(proc.pid).children(recursive=True):
                        if child.name().lower() in FILES:
                            observed.setdefault(key,[]).append(str(Path(child.exe()).resolve()))
                except psutil.Error:pass
        return dict(state,custom=custom,active=observed,drives=drives())
