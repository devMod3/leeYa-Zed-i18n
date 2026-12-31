"""leeYa for Zed: private local controller, independent of the editor process."""
import argparse
from bisect import bisect_right
import fcntl
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(os.environ.get("LEEYA_HOME", Path(__file__).resolve().parents[3]))
DATA = ROOT / "Data"
DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
RUN = DATA / "run"
RUN.mkdir(mode=0o700, exist_ok=True)
SOCK = RUN / "control.sock"
PLAYER = RUN / "mpv.sock"
SETTINGS = DATA / "settings.json"
CATALOG = DATA / "voices.json"
ENGINE = Path(__file__).with_name("engine.py")
DEFAULTS = dict(voice="es-CL-LorenzoNeural", speed=1.0, volume=100, mode="same",
                english="en-US-GuyNeural", spanish="es-CL-LorenzoNeural")
ENV = {k: v for k, v in os.environ.items() if not k.startswith("ZED_")}
os.umask(0o077)


def atomic(path, value):
    tmp = path.with_name(path.name + "." + str(os.getpid()) + ".tmp")
    tmp.write_text(value, encoding="utf-8")
    os.replace(tmp, path)


def settings():
    try:
        return DEFAULTS | json.loads(SETTINGS.read_text())
    except (OSError, ValueError, TypeError):
        return DEFAULTS.copy()


def tool(name):
    # Resolve executables at install time, not from a project's PATH.
    try:
        known = json.loads((DATA / "tools.json").read_text())
        return known[name]
    except (OSError, ValueError, KeyError, TypeError):
        return shutil.which(name) or name


def ipc(command):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(1.0)
        s.connect(str(PLAYER))
        s.sendall((json.dumps({"command": command, "request_id": 1}) + "\n").encode())
        with s.makefile("rb") as f:
            for line in f:
                msg = json.loads(line)
                if msg.get("request_id") == 1:
                    if msg.get("error") != "success":
                        raise RuntimeError("mpv: " + str(msg.get("error")))
                    return msg.get("data")
    raise RuntimeError("mpv no responde")


def prop(key, default=None):
    try:
        return ipc(["get_property", key])
    except (OSError, RuntimeError):
        return default


def terminate(proc):
    if proc and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def duration(path):
    result = subprocess.run([tool("ffprobe"), "-v", "error", "-show_entries", "format=duration",
                             "-of", "default=nw=1:nk=1", str(path)],
                            capture_output=True, text=True, timeout=5, check=True, env=ENV)
    return float(result.stdout.strip())


def caption_at(metadata, at):
    """A real timestamp-driven caption (not an estimated editor cursor)."""
    if not metadata or metadata.get("pause"):
        return {"before": "", "current": "", "after": "Pausa" if metadata else "", "quality": "pause"}
    marks = []
    for mark in metadata.get("marks", []):
        try:
            text = " ".join(str(mark["text"]).split())
            start = float(mark["start"])
            if text:
                marks.append((start, text, mark.get("kind", "")))
        except (KeyError, ValueError, TypeError):
            continue
    marks.sort(key=lambda item: item[0])
    spoken = " ".join(str(metadata.get("spoken") or metadata.get("text") or "").split())
    if not marks:
        return {"before": "", "current": "", "after": spoken[:330], "quality": "fragment"}
    starts = [m[0] for m in marks]
    index = bisect_right(starts, max(0.0, float(at or 0))) - 1
    if index < 0:
        return {"before": "", "current": "", "after": " ".join(x[1] for x in marks[:12])[:330], "quality": "waiting"}
    current = marks[index][1]
    source_range = None
    original = str(metadata.get("text") or "")
    try:
        base = int(metadata["offset"])
        if metadata.get("transformed"):
            source_range = [base, base + len(original.encode("utf-16-le")) // 2]
        else:
            scan = 0
            for _, word, _ in marks[:index + 1]:
                match = re.search(r"\s+".join(re.escape(part) for part in word.split()), original[scan:], re.IGNORECASE)
                if match is None:
                    source_range = None
                    break
                first, last = scan + match.start(), scan + match.end()
                source_range = [base + len(original[:first].encode("utf-16-le")) // 2,
                                base + len(original[:last].encode("utf-16-le")) // 2]
                scan = last
    except (TypeError, KeyError, ValueError):
        source_range = None
    # Context comes from actual speech-boundary events, not character estimates.
    before = " ".join(m[1] for m in marks[max(0, index-3):index])
    after = " ".join(m[1] for m in marks[index+1:index+10])
    quality = "sentence" if marks[index][2] == "SentenceBoundary" or (not marks[index][2] and " " in current) else "word"
    return {"before": before[-35:], "current": current[:150], "after": after[:140], "quality": quality, "range_utf16": source_range}

class Controller:
    def __init__(self):
        self.cfg = settings()
        self.session = None
        self.generator = self.player = self.refresh = self.exporter = None
        self.export_temp = None
        self.export_dest = None
        self.parts = []
        self.paused = False
        self.complete = False
        self.export_request = None
        self.message = "Listo"
        self.played = False
        self.last_index = 0
        self.pending_seek = None
        self.failed = False
        self.source_label = ""
        self.source_id = ""
        self.caption_path = None
        self.caption_meta = {}

    def stop(self):
        terminate(self.generator)
        terminate(self.player)
        terminate(self.exporter)
        self.generator = self.player = self.exporter = None
        if self.export_temp:
            self.export_temp.unlink(missing_ok=True)
        self.export_temp = self.export_request = None
        if self.session:
            shutil.rmtree(self.session, ignore_errors=True)
        self.session = None
        PLAYER.unlink(missing_ok=True)
        self.parts = []
        self.paused = self.complete = self.played = False
        self.pending_seek = None
        self.last_index = 0
        self.message = "Detenido"
        self.failed = False
        self.source_label = ""
        self.source_id = ""
        self.caption_path = None
        self.caption_meta = {}

    def start(self, request):
        text = request.get("text")
        if request.get("native_text_file"):
            snapshot = Path(request["native_text_file"])
            if (snapshot.parent.resolve() != (ROOT / "requests").resolve()
                or snapshot.is_symlink() or not re.fullmatch(r"[0-9a-f-]+\.txt", snapshot.name)):
                raise ValueError("Ruta de lectura no válida.")
            text = snapshot.read_bytes().decode("utf-8")
        if text is None:
            path = Path(request["path"])
            try:
                text = path.read_bytes().decode("utf-8-sig")
            except UnicodeDecodeError:
                raise ValueError("El archivo debe ser texto UTF-8.")
            if "\0" in text:
                raise ValueError("No es un archivo de texto.")
            row, col = request.get("row", 1), request.get("col", 1)
            lines = text.split("\n")
            lines = [x + "\n" for x in lines[:-1]] + lines[-1:]
            if row < 1 or row > len(lines) + 1:
                raise ValueError("La posición no coincide con el archivo guardado.")
            line = lines[row - 1] if row <= len(lines) else ""
            raw = line.encode("utf-8")
            # Zed Point columns are byte offsets, zero-based internally.
            if not 1 <= col <= len(raw) + 1:
                raise ValueError("Guarda los cambios antes de leer desde el cursor.")
            start = sum(len(x) for x in lines[:row-1]) + len(raw[:col-1].decode("utf-8"))
        else:
            start = 0
        if not text[start:].strip():
            raise ValueError("No hay texto para leer desde esta posición.")
        self.stop()
        self.source_id = str(request.get("source_id", ""))
        self.source_label = Path(request["path"]).name if request.get("path") else "Documento activo"
        self.session = Path(tempfile.mkdtemp(prefix="lectura-", dir=RUN))
        source = self.session / "source.txt"
        source.write_bytes(text.encode("utf-8"))
        offset = len(text[:start].encode("utf-16-le")) // 2
        length = len(text[start:].encode("utf-16-le")) // 2
        atomic(self.session / "demand", "5")
        # Only private local paths and numbers are command-line arguments.
        args = [sys.executable, "-I", str(ENGINE), "progressive", str(source), self.cfg["voice"],
                str(self.session), str(DATA / "cache"), tool("ffmpeg"),
                str(offset), str(length), self.cfg["mode"], self.cfg["english"], self.cfg["spanish"]]
        with (self.session / "engine.log").open("wb") as log:
            self.generator = subprocess.Popen(args, stdout=log, stderr=log, env=ENV)
        with (self.session / "mpv.log").open("wb") as log:
            self.player = subprocess.Popen([
                tool("mpv"), "--no-config", "--load-scripts=no", "--idle=yes", "--keep-open=no",
                "--no-video", "--audio-display=no", "--force-window=no", "--no-terminal",
                "--input-ipc-server=" + str(PLAYER), "--volume=" + str(self.cfg["volume"]),
                "--speed=" + str(self.cfg["speed"]), "--audio-pitch-correction=yes"
            ], stdout=log, stderr=log, env=ENV)
        self.message = "Preparando el primer fragmento"

    def state(self):
        index = prop("playlist-pos", -1) if self.player and PLAYER.exists() else -1
        at = prop("time-pos", 0) if index is not None and index >= 0 else 0
        if index is not None and index >= 0:
            self.last_index = index
        pos = sum(p[1] for p in self.parts[:max(0, self.last_index)]) + float(at or 0)
        ready = sum(p[1] for p in self.parts)
        ended = self.complete and self.played and (index is None or index < 0) and self.pending_seek is None
        if ended:
            pos = ready
        phase = ("error" if self.failed else "idle" if not self.session else "finished" if ended
                 else "paused" if self.paused else "playing" if index is not None and index >= 0
                 else "buffering")
        caption = {}
        if phase in ("playing", "paused") and index is not None and 0 <= index < len(self.parts):
            path = self.parts[index][0].with_suffix(".json")
            if path != self.caption_path:
                try:
                    self.caption_meta = json.loads(path.read_text(encoding="utf-8"))
                    self.caption_path = path
                except (OSError, ValueError):
                    self.caption_meta = {}
            caption = caption_at(self.caption_meta, at)
        return dict(message="Lectura terminada" if ended and self.message == "Leyendo" else self.message,
                    phase=phase, source=self.source_label, source_id=self.source_id, voice=self.cfg["voice"], speed=self.cfg["speed"],
                    volume=self.cfg["volume"], mode=self.cfg["mode"], paused=self.paused,
                    active=bool(self.session), complete=self.complete, ended=ended,
                    position=round(pos, 1), ready=round(ready, 1),
                    fragments=len(self.parts), caption=caption)

    def tick(self):
        if self.refresh and self.refresh.poll() is not None:
            if self.refresh.returncode == 0:
                os.replace(DATA / "voices.tmp", CATALOG)
                self.message = "Catálogo actualizado"
            else:
                self.message = "No se pudo actualizar el catálogo"
            self.refresh = None
        if self.exporter and self.exporter.poll() is not None:
            if self.exporter.returncode == 0:
                try:
                    # Atomic publication without overwriting an existing output.
                    os.link(self.export_temp, self.export_dest)
                    self.message = "Exportado: " + str(self.export_dest)
                except OSError as e:
                    self.message = "No se publicó la exportación: " + str(e)
            else:
                self.message = "FFmpeg no pudo exportar (comprueba el códec)"
            self.export_temp.unlink(missing_ok=True)
            self.exporter = self.export_temp = None
        if not self.session:
            return
        if self.player and self.player.poll() is not None:
            terminate(self.generator)
            self.generator = self.player = None
            self.failed = True
            self.message = "mpv se cerró. Comprueba la salida de audio."
            return
        if self.player and PLAYER.exists():
            if not self.parts and self.paused:
                ipc(["set_property", "pause", True])
            while True:
                stem = "part-%06d" % len(self.parts)
                part = self.session / (stem + ".mp3")
                if not part.with_suffix(".json").exists():
                    break
                d = duration(part)
                # Append-play starts audio only when idle; existing playback is not replaced.
                ipc(["loadfile", str(part), "append-play"])
                self.parts.append((part, d))
                self.played = True
                if self.paused:
                    ipc(["set_property", "pause", True])
                self.message = "En pausa" if self.paused else "Leyendo"
            index = prop("playlist-pos", -1)
            if index is not None and index >= 0:
                self.last_index = index
            if self.pending_seek:
                target, seconds = self.pending_seek
                if prop("path") == str(self.parts[target][0]):
                    ipc(["seek", seconds, "absolute+exact"])
                    self.pending_seek = None
            allowance = -1 if self.export_request else max(5, self.last_index + 5)
            gate = self.session / "demand"
            if gate.read_text() != str(allowance):
                atomic(gate, str(allowance))
        if (self.session / "complete.json").exists():
            self.complete = True
        if self.generator and self.generator.poll() is not None:
            if self.generator.returncode and not self.complete:
                self.failed = True
                self.message = "No se pudo generar el audio. Revisa conexión, voz y etiquetas."
                self.export_request = None
            self.generator = None
        if self.complete and self.export_request:
            self.begin_export()

    def begin_export(self):
        dest = Path(self.export_request)
        self.export_request = None
        ext = dest.suffix.lower()
        codecs = {".mp3": ["-c:a", "copy"], ".ogg": ["-c:a", "libvorbis", "-q:a", "5"],
                  ".wav": ["-c:a", "pcm_s16le"], ".opus": ["-c:a", "libopus", "-b:a", "64k"]}
        if dest.exists():
            raise ValueError("El archivo ya existe.")
        if ext not in codecs or not dest.parent.is_dir():
            raise ValueError("Usa un destino existente con extensión mp3, ogg, wav u opus.")
        fd, name = tempfile.mkstemp(prefix=".leeya-", suffix=ext, dir=dest.parent)
        os.close(fd)
        self.export_temp, self.export_dest = Path(name), dest
        with (self.session / "export.log").open("wb") as log:
            self.exporter = subprocess.Popen([tool("ffmpeg"), "-nostdin", "-v", "error", "-y", "-i",
                str(self.session / "voz.mp3"), *codecs[ext], str(self.export_temp)],
                stdout=log, stderr=log, env=ENV)
        self.message = "Convirtiendo audio"

    def seek(self, delta, absolute=False):
        if not self.parts:
            raise ValueError("Todavía no hay audio preparado.")
        s = self.state()
        target = max(0, min(s["ready"] - 0.05, delta if absolute else s["position"] + delta))
        index = 0
        for i, (_, d) in enumerate(self.parts):
            index = i
            if target < d:
                break
            target -= d
        target = max(0, target)
        if prop("playlist-pos", -1) == index:
            ipc(["seek", target, "absolute+exact"])
        else:
            ipc(["set_property", "playlist-pos", index])
            self.pending_seek = (index, target)

    def command(self, r):
        op = r["op"]
        if op == "start":
            try:
                self.start(r)
            except (OSError, subprocess.SubprocessError):
                self.stop()
                raise
        elif op in ("toggle", "pause", "resume"):
            if not self.session:
                raise ValueError("Primero ejecuta Leer.")
            ended = self.state()["ended"]
            self.paused = (not self.paused and not ended) if op == "toggle" else op == "pause"
            if PLAYER.exists():
                ipc(["set_property", "pause", self.paused])
                if not self.paused and ended:
                    ipc(["set_property", "playlist-pos", 0])
            self.message = "En pausa" if self.paused else "Leyendo"
        elif op == "stop":
            self.stop()
        elif op in ("seek", "seek_absolute"):
            self.seek(float(r["value"]), absolute=op == "seek_absolute")
        elif op in ("speed", "volume", "voice", "mode"):
            value = r["value"]
            if op == "speed":
                value = float(value)
                if not 0.5 <= value <= 3.0:
                    raise ValueError("Velocidad entre 0.5 y 3.0")
            elif op == "volume":
                value = int(value)
                if not 0 <= value <= 100:
                    raise ValueError("Volumen entre 0 y 100")
            elif op == "voice":
                if not re.fullmatch(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]+)+Neural(?:HD)?", value):
                    raise ValueError("Identificador de voz no válido")
            elif value not in ("same", "english"):
                raise ValueError("Modalidad: same o english")
            self.cfg[op] = value
            atomic(SETTINGS, json.dumps(self.cfg, indent=2))
            if op in ("speed", "volume") and PLAYER.exists():
                ipc(["set_property", op, value])
            self.message = "Ajuste guardado" + ("; se aplica en la próxima lectura" if op in ("voice", "mode") else "")
        elif op == "catalog":
            if not self.refresh:
                with (DATA / "catalog.log").open("wb") as log:
                    self.refresh = subprocess.Popen([sys.executable, "-I", str(ENGINE), "voices",
                        str(DATA / "voices.tmp")], stdout=log, stderr=log, env=ENV)
            self.message = "Actualizando catálogo"
        elif op == "export":
            if not self.session or (not self.generator and not self.complete):
                raise ValueError("No hay lectura exportable.")
            if self.exporter or self.export_request:
                raise ValueError("Ya hay una exportación en curso.")
            dest = Path(r["value"]).expanduser().absolute()
            if dest.exists() or not dest.parent.is_dir() or dest.suffix.lower() not in (".mp3", ".ogg", ".wav", ".opus"):
                raise ValueError("Destino nuevo .mp3, .ogg, .wav o .opus, en una carpeta existente.")
            self.export_request = str(dest)
            self.message = "Preparando exportación completa"
        elif op in ("status", "voices"):
            pass
        else:
            raise ValueError("Acción desconocida")
        return self.state()


def daemon():
    # Prevent competing controllers and never unlink a live socket.
    with (RUN / "lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        SOCK.unlink(missing_ok=True)
        PLAYER.unlink(missing_ok=True)
        ctl = Controller()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
            server.bind(str(SOCK))
            SOCK.chmod(0o600)
            server.listen(10)
            server.settimeout(0.2)
            last = time.monotonic()
            try:
                while True:
                    try:
                        conn, _ = server.accept()
                    except socket.timeout:
                        conn = None
                    if conn:
                        last = time.monotonic()
                        with conn:
                            conn.settimeout(4)
                            try:
                                with conn.makefile("rb") as stream:
                                    line = stream.readline(2 * 1024 * 1024)
                                    req = json.loads(line)
                                if req["op"] == "shutdown":
                                    conn.sendall(b'{"ok":true}\n')
                                    break
                                answer = dict(ok=True, **ctl.command(req))
                            except Exception as e:
                                answer = dict(ok=False, message=str(e))
                            try:
                                conn.sendall((json.dumps(answer, ensure_ascii=False) + "\n").encode())
                            except OSError:
                                pass
                    try:
                        ctl.tick()
                    except Exception as e:
                        ctl.message = "Error de reproducción: " + str(e)
                    if not ctl.session and not ctl.refresh and time.monotonic() - last > 900:
                        break
            finally:
                ctl.stop()
                terminate(ctl.refresh)
                SOCK.unlink(missing_ok=True)


def send(request, spawn=True):
    def exchange():
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(20)
            s.connect(str(SOCK))
            s.sendall((json.dumps(request, ensure_ascii=False) + "\n").encode())
            with s.makefile("rb") as f:
                return json.loads(f.readline())
    try:
        result = exchange()
    except (FileNotFoundError, ConnectionRefusedError):
        if not spawn:
            return {"ok": True, "message": "Detenido"}
        with (DATA / "controller.log").open("ab") as log:
            subprocess.Popen([sys.executable, "-I", str(Path(__file__).resolve()), "daemon"],
                             stdout=log, stderr=log, stdin=subprocess.DEVNULL,
                             start_new_session=True, env=ENV)
        deadline = time.monotonic() + 8
        while True:
            try:
                result = exchange()
                break
            except (FileNotFoundError, ConnectionRefusedError):
                if time.monotonic() > deadline:
                    raise RuntimeError("No inicia el motor local. Revisa Data/controller.log.")
                time.sleep(0.1)
    if not result.get("ok"):
        raise ValueError(result.get("message", "Error"))
    return result


def request_from_editor(kind):
    selected = os.environ.get("ZED_SELECTED_TEXT", "")
    if kind != "file" and selected.strip():
        return dict(op="start", text=selected)
    path = os.environ.get("ZED_FILE", "")
    if not path or not Path(path).is_file():
        raise ValueError("Selecciona texto o guarda el archivo en Zed primero.")
    return dict(op="start", path=path, row=1 if kind == "file" else int(os.environ.get("ZED_ROW", "1")),
                col=1 if kind == "file" else int(os.environ.get("ZED_COLUMN", "1")))


def gui_context(auto_read=False):
    """Capture context from this Zed task only; never scrape another application."""
    context = {"token": uuid.uuid4().hex}
    for kind in ("read", "file"):
        try:
            context[kind] = request_from_editor(kind)
        except (ValueError, OSError, UnicodeError) as e:
            if kind == "read":
                context["error"] = str(e)
    if context.get("read"):
        req = context["read"]
        context["source"] = Path(req["path"]).name if req.get("path") else "Selección de texto"
    if auto_read and context.get("read"):
        try:
            send(context["read"])
        except Exception as e:
            context["error"] = str(e)
    return context


def launch_gui(auto_read=False):
    app = ROOT / "panel/leeYaPanel.app"
    if not (app / "Contents/MacOS/leeYaPanel").is_file():
        raise RuntimeError("No se encuentra el panel gráfico. Ejecuta el instalador de leeYa 0.3.1.")
    atomic(RUN / "panel-context.json", json.dumps(gui_context(auto_read), ensure_ascii=False))
    # LaunchServices reuses the accessory application; no terminal UI stays open.
    subprocess.run(["/usr/bin/open", "-g", str(app)], check=True)


def bridge():
    """Persistent JSON-lines connection from the native panel to the local daemon."""
    for line in sys.stdin:
        try:
            request = json.loads(line)
            if not isinstance(request, dict):
                raise ValueError("Orden no válida.")
            result = send(request)
        except Exception as e:
            result = {"ok": False, "message": str(e)}
        print(json.dumps(result, ensure_ascii=False), flush=True)


def print_state(s):
    print(s.get("message", ""))
    if "voice" in s:
        print(f'{s["voice"]} • {s["speed"]:.2f}× • {s["volume"]}% • {s["mode"]}')
        print(f'{s["position"]:.1f}s / {s["ready"]:.1f}s preparados'
              + (" (completo)" if s["complete"] else ""))


def panel():
    print("leeYa · Controles\nIntro: refrescar estado; p: pausa/reanuda; s: detener")
    print("r: leer selección/cursor  |  f: archivo completo  |  - / +: 10 segundos")
    print("v: voz  |  c: catálogo  |  t: velocidad  |  a: volumen  |  m: modalidad")
    print("e: exportar  |  q: cerrar panel sin detener")
    while True:
        try:
            print_state(send(dict(op="status")))
            op = input("leeYa › ").strip().lower()
            if op == "q":
                return
            if op in ("r", "f"):
                r = request_from_editor("file" if op == "f" else "read")
            elif op in ("p", "s", "c", "-", "+"):
                r = dict(op={"p":"toggle","s":"stop","c":"catalog","-":"seek","+":"seek"}[op])
                if op in ("-", "+"):
                    r["value"] = -10 if op == "-" else 10
            elif op == "v":
                try:
                    needle = input("Buscar voz (es-CL, Multilingual, etc.): ").strip().lower()
                    voices = [v for v in json.loads(CATALOG.read_text()) if needle in v["id"].lower()]
                    for i, v in enumerate(voices[:80], 1):
                        print(f'{i:2d}  {v["id"]}')
                    value = input("Número de la lista o identificador completo: ").strip()
                    if value.isdecimal() and 1 <= int(value) <= min(len(voices), 80):
                        value = voices[int(value)-1]["id"]
                except FileNotFoundError:
                    value = input("Catálogo no descargado. Escribe identificador o usa c: ").strip()
                r = dict(op="voice", value=value)
            elif op in ("t", "a", "m", "e"):
                prompt = {"t":"Velocidad (0.5–3.0): ","a":"Volumen (0–100): ",
                          "m":"same (misma voz) / english (voz por idioma): ",
                          "e":"Ruta de salida nueva (.mp3/.ogg/.wav/.opus): "}[op]
                r = dict(op={"t":"speed","a":"volume","m":"mode","e":"export"}[op], value=input(prompt).strip())
            elif not op:
                continue
            else:
                print("Acción desconocida.")
                continue
            print(send(r)["message"])
        except (EOFError, KeyboardInterrupt):
            return
        except Exception as e:
            print("Error:", e)


def main():
    parser = argparse.ArgumentParser(prog="leeya")
    parser.add_argument("action", choices=["daemon","read","file","toggle","stop","seek","speed",
                                           "volume","voice","mode","catalog","export","status","panel","shutdown","bridge"])
    parser.add_argument("value", nargs="?")
    args = parser.parse_args()
    if args.action == "daemon":
        daemon()
    elif args.action == "bridge":
        bridge()
    elif args.action == "panel":
        if sys.platform == "darwin":
            launch_gui(auto_read=args.value == "read")
        elif not sys.stdin.isatty() or not sys.stdout.isatty():
            panel()
        else:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            from tui import launch
            launch(send, request_from_editor, CATALOG, settings() | {"phase":"idle", "message":"Conectando…"},
                   auto_read=args.value == "read")
    else:
        r = request_from_editor(args.action) if args.action in ("read", "file") else dict(op=args.action, value=args.value)
        print_state(send(r, spawn=args.action != "shutdown"))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError, UnicodeError, subprocess.CalledProcessError) as e:
        print("leeYa:", e, file=sys.stderr)
        sys.exit(1)
