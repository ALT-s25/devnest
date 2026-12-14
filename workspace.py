import os
import re
import json
import shutil
import threading
from pathlib import Path
from collections import deque
from winpty import PtyProcess

markers={"pom.xml":"Maven","build.gradle":"Gradle","build.gradle.kts":"Gradle",
         "package.json":"Node.js","go.mod":"Go","cargo.toml":"Rust","index.html":"HTML",
         "app.py":"Python","main.py":"Python","requirements.txt":"Python","pyproject.toml":"Python"}
skip={".git",".idea","node_modules","target","build","dist","vendor",".venv","venv",
      "__pycache__","$recycle.bin","system volume information",".gradle",".m2",".cache"}
progress=dict(busy=False,dirs=0,errors=0,results=[],message="")
cancel=threading.Event()
mutex=threading.Lock()


def walk(root):
    pending=[Path(root)]
    try:
        while pending and not cancel.is_set():
            path=pending.pop()
            progress["dirs"]+=1
            files=set()
            try:
                with os.scandir(path) as entries:
                    for e in entries:
                        if e.is_symlink() or e.is_junction():continue
                        if e.is_dir():
                            if e.name.lower() not in skip:pending.append(Path(e.path))
                        else:files.add(e.name.lower())
                tags=sorted({markers[f] for f in files if f in markers})
                if tags:
                    progress["results"].append(dict(path=str(path),name=path.name,tags=tags))
                    if len(progress["results"])>=500:
                        progress["message"]="已显示前 500 项，请缩小扫描目录"
                        break
            except OSError:
                progress["errors"]+=1
    finally:
        if cancel.is_set():progress["message"]="已停止，保留已发现的项目"
        progress["busy"]=False


def discover(x):
    with mutex:
        if x.get("op")=="start" and not progress["busy"]:
            p=Path(x["path"])
            if not p.is_absolute() or not p.is_dir():raise ValueError("请选择有效的项目父目录")
            cancel.clear()
            progress.update(busy=True,dirs=0,errors=0,results=[],message="")
            threading.Thread(target=walk,args=(p,),daemon=True).start()
        elif x.get("op")=="cancel":
            cancel.set()
        return dict(progress,results=progress["results"].copy())


def text(file,limit=65536):
    try:
        with file.open("rb") as f:
            return f.read(limit).decode("utf-8-sig","replace")
    except OSError:
        return ""


def health(item,env):
    results=[]
    for task in item["tasks"]:
        path=(Path(item["path"])/task["dir"]).resolve()
        if not path.is_relative_to(Path(item["path"]).resolve()):continue
        def add(ok,label,msg):
            results.append([bool(ok),label,msg])
        for file in [".env.example",".env.sample"]:
            if (path/file).is_file() and not (path/".env").exists():
                add(False,"环境配置",f"发现 {file}，请核对是否需创建 .env。不要提交密钥。")
                break
        if (path/"package.json").exists():
            try:
                data=json.loads(text(path/"package.json",1000000))
                engine=data.get("engines",{}).get("node","未声明")
                node=shutil.which("node.exe",path=env["PATH"])
                add(node,"Node.js",f"项目要求 {engine} · "+(node or "请选择 Node.js 版本"))
                m=re.search(r"\bnpm run ([\w:.-]+)",task["cmd"])
                if m and m[1] not in data.get("scripts",{}):
                    add(False,"启动脚本","未声明 "+m[1]+"，请核对 package.json 的 scripts")
            except (ValueError,AttributeError):
                add(False,"package.json","检查 JSON 格式或文件大小")
        pom=text(path/"pom.xml")
        if pom or (path/"build.gradle").exists() or (path/"build.gradle.kts").exists():
            javac=shutil.which("javac.exe",path=env["PATH"])
            req=re.search(r"<(?:java.version|maven.compiler.release|maven.compiler.source)>\s*(?:1\.)?(\d+)",pom)
            actual=re.search(r'JAVA_VERSION="(?:1\.)?(\d+)',text(Path(javac).parent.parent/"release")) if javac else None
            add(javac,"JDK",javac or "缺少 javac，请到开发环境选择完整 JDK")
            if req and actual:
                ok=int(actual[1])>=int(req[1])
                add(ok,"Java 版本",f"声明 {req[1]} · 当前 {actual[1]}"+("" if ok else "，请切换更高版本 JDK"))
        if (path/"requirements.txt").exists() and not (path/".venv").exists():
            add(False,"Python 依赖","未发现 .venv。若未使用外部环境，请先创建虚拟环境并核对 requirements.txt")
    return results


def details(item):
    p=Path(item["path"])
    head=text(p/".git/HEAD",500).strip()
    branch=head.removeprefix("ref: refs/heads/") if head else "无本地分支信息"
    readme=text(p/"README.md",24000) or text(p/"README",24000)
    return dict(branch=branch,readme=readme or "未找到 README",files=sorted(f for f in markers if (p/f).exists()))


class Session:
    def __init__(self,item,env):
        self.data=deque(maxlen=120)
        self.proc=PtyProcess.spawn([str(Path(os.environ["SystemRoot"])/"System32/cmd.exe"),"/d"],
                                   cwd=item["path"],env=env,dimensions=(24,100))
        self.done=False
        threading.Thread(target=self.collect,daemon=True).start()

    def collect(self):
        try:
            while True:
                value=self.proc.read(4096)
                if not value:break
                self.data.append(value)
        except (OSError,EOFError,RuntimeError):
            pass
        finally:self.done=True

    def poll(self,x):
        if not self.done:
            if x.get("size"):
                cols,rows=x["size"]
                self.proc.setwinsize(max(4,min(150,rows)),max(15,min(350,cols)))
            if x.get("input"):self.proc.write(x["input"])
        data="".join(self.data.popleft() for _ in range(len(self.data)))
        return dict(data=data,done=self.done)

    def close(self):
        if not self.done:self.proc.close(force=True)


sessions={}


def close_all():
    for session in list(sessions.values()):
        try:session.close()
        except Exception:pass
