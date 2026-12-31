"""Install only the private engine used by the native patch."""
import json, os, sys, shutil, subprocess, shlex
from pathlib import Path
import argparse

HOME = Path.home()
ROOT = HOME / ".leeya-native"
SRC = Path(__file__).resolve().parent
OLD = Path(os.environ.get("XDG_DATA_HOME", HOME / ".local/share")) / "leeya-zed"
def read(path):
    try: return json.loads(path.read_text())
    except (ValueError, OSError): return {}
def atomic(path, data):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(data, encoding="utf-8")
    os.replace(tmp, path)
def main():
    p = argparse.ArgumentParser()
    for name in ("mpv", "ffmpeg", "ffprobe"):
        p.add_argument("--"+name, type=Path)
    a = p.parse_args()
    old = read(OLD/"Data/tools.json")
    installed = read(ROOT/"Data/tools.json")
    tools = {}
    for name in ("mpv", "ffmpeg", "ffprobe"):
        options = [getattr(a,name), installed.get(name), old.get(name), shutil.which(name),
                   OLD/"dependencias"/name, ROOT/"tools"/name,
                   HOME/"Desktop/leeYa-Zed-i18n"/name]
        if name=="mpv":
            options += [base/"mpv.app/Contents/MacOS/mpv" for base in (Path("/Applications"),HOME/"Applications",OLD/"dependencias",HOME/"Desktop/leeYa-Zed-i18n")]
        else:
            options += [Path("/Applications/getme.app/Contents/Resources/herramientas")/name,
                        HOME/"Applications/getme/getme.app/Contents/Resources/herramientas"/name,
                        HOME/"Applications/leeYa/leeYa.app/Contents/Resources/tools"/name]
        for opt in options:
            if opt and Path(opt).is_file() and os.access(opt,os.X_OK):
                tools[name]=str(Path(opt).resolve()); break
        if name not in tools:
            raise SystemExit(f"Falta {name}. Indica --{name} /ruta/al/binario")
        subprocess.run([tools[name], "--version" if name=="mpv" else "-version"],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=15)
    for name in ("Data/run", "requests", "bin", "runtime"):
        (ROOT/name).mkdir(parents=True,exist_ok=True,mode=0o700)
    ROOT.chmod(0o700)
    venv=ROOT/"venv"
    if not (venv/"bin/python").is_file():
        subprocess.run([sys.executable,"-m","venv",str(venv)],check=True)
    py=venv/"bin/python"
    check="import edge_tts; assert edge_tts.__version__=='7.4.3'"
    if subprocess.run([str(py),"-c",check],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode:
        subprocess.run([str(py),"-m","pip","install","edge-tts==7.4.3"],check=True)
    subprocess.run([str(py),"-c",check],check=True)
    wrapper=ROOT/"bin/leeya"
    if (ROOT/"Data/run/control.sock").exists() and wrapper.is_file():
        subprocess.run([str(wrapper),"shutdown"],check=True)
    for name in ("control.py","engine.py","markup.py"):
        atomic(ROOT/"runtime"/name,(SRC/name).read_text())
    atomic(ROOT/"Data/tools.json",json.dumps(tools,indent=2))
    # The former extension's preferences and catalog are read only, and are optional.
    for name in ("settings.json","voices.json"):
        old_file=OLD/"Data"/name
        if old_file.is_file() and not (ROOT/"Data"/name).exists():
            atomic(ROOT/"Data"/name,old_file.read_text())
    atomic(wrapper,"#!/bin/sh\nexport LEEYA_HOME="+shlex.quote(str(ROOT))+"\nexec "+shlex.quote(str(py))+" -I "+shlex.quote(str(ROOT/"runtime/control.py"))+' "$@"\n')
    wrapper.chmod(0o700)
    print("Motor privado instalado:", ROOT)
    print(json.dumps(tools,indent=2))
if __name__=="__main__":
    main()
