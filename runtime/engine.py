"""Incremental online speech. The first playable file is published before the next request."""
import asyncio
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
import edge_tts
# -I isolates the runtime from global Python; explicitly load trusted bundled code.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from markup import parse_markup, scoped_spans, utf16_len

FIRST = 220
NEXT = 900
CACHE_BUDGET = 384 * 1024 * 1024
CACHE_VERSION = "leeya-chunk-v1"


def split_text(text, first=True):
    """Preserve every character, and prefer sentence or word boundaries."""
    start = offset = 0
    spoken = not first
    while start < len(text):
        limit = NEXT if spoken else FIRST
        end = min(start + limit, len(text))
        if end < len(text):
            sample = text[start:end]
            # Natural boundaries, followed by whitespace; never drop the remainder.
            floor = max(30, limit // 3)
            sentence = [m.end() for m in re.finditer(r'[.!?…]["»”\')\]]*\s+|\n\s*\n', sample)
                        if m.end() >= floor]
            spaces = [m.end() for m in re.finditer(r'\s+', sample) if m.end() >= floor]
            if sentence or spaces:
                end = start + (sentence or spaces)[-1]
        part = text[start:end]
        yield offset, part
        offset += utf16_len(part)
        start = end
        spoken = spoken or bool(part.strip())


def atomic_json(path, value):
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, path)


def link_or_copy(source, dest):
    try:
        os.link(source, dest)
    except OSError:
        shutil.copyfile(source, dest)


def prune_cache(cache):
    """Bound reusable cache size, not the document or the current playback files."""
    entries = []
    size = 0
    for audio in cache.glob("*.mp3"):
        try:
            st = audio.stat()
            entries.append((st.st_mtime, st.st_size, audio))
            size += st.st_size
        except OSError:
            pass
    for _, amount, audio in sorted(entries):
        if size <= CACHE_BUDGET:
            break
        try:
            audio.unlink()
            audio.with_suffix(".json").unlink(missing_ok=True)
            size -= amount
        except OSError:
            pass


async def voices(destination):
    data = await edge_tts.list_voices()
    result = [{"id": v["ShortName"], "locale": v.get("Locale", ""), "gender": v.get("Gender", "")}
              for v in data if v.get("ShortName")]
    result.sort(key=lambda v: (not v["locale"].startswith("es-"), v["locale"], v["id"]))
    Path(destination).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")


async def synthesize_part(text, voice, audio, rate="+0%", pitch="+0Hz", volume="+0%"):
    """Complete exactly one small audio fragment with original word boundaries."""
    marks = []
    kwargs = {}
    if rate != "+0%": kwargs["rate"] = rate
    if pitch != "+0Hz": kwargs["pitch"] = pitch
    if volume != "+0%": kwargs["volume"] = volume
    try:
        request = edge_tts.Communicate(text, voice, boundary="WordBoundary", **kwargs)
    except TypeError:
        request = edge_tts.Communicate(text, voice, **kwargs)
    with audio.open("wb") as output:
        async for item in request.stream():
            kind = item.get("type")
            if kind == "audio":
                output.write(item["data"])
            elif kind in ("WordBoundary", "SentenceBoundary"):
                marks.append({"start": item["offset"] / 10_000_000,
                              "duration": item["duration"] / 10_000_000,
                              "text": item["text"], "kind": kind})
    if audio.stat().st_size == 0:
        raise RuntimeError("El servicio no devolvió audio para un fragmento.")
    return sorted(marks, key=lambda m: m["start"])


async def cached_part(text, voice, cache, destination, rate="+0%", pitch="+0Hz", volume="+0%"):
    # Preserve existing cache entries for unmodified voice settings. Include all
    # synthesis parameters for commands; identical text with a different voice/style is distinct.
    material = CACHE_VERSION + "\0" + voice + "\0" + text
    if (rate, pitch, volume) != ("+0%", "+0Hz", "+0%"):
        material = "leeya-chunk-v2\0" + "\0".join((voice, rate, pitch, volume, text))
    key = hashlib.sha256(material.encode("utf-8")).hexdigest()
    ca, cm = cache / (key + ".mp3"), cache / (key + ".json")
    try:
        marks = json.loads(cm.read_text(encoding="utf-8"))
        if ca.stat().st_size > 0 and isinstance(marks, list):
            link_or_copy(ca, destination)
            os.utime(ca, None)
            return marks, True
    except (OSError, ValueError):
        pass
    tmp = destination.with_suffix(".partial")
    for attempt in range(2):
        try:
            marks = await synthesize_part(text, voice, tmp, rate, pitch, volume)
            break
        except Exception:
            tmp.unlink(missing_ok=True)
            if attempt:
                raise
            await asyncio.sleep(0.6)
    os.replace(tmp, destination)
    # Cache writes are optional: failure must not interrupt playback.
    cache_tmp = cache / (key + f".{os.getpid()}.tmp")
    try:
        link_or_copy(destination, cache_tmp)
        os.replace(cache_tmp, ca)
        atomic_json(cm, marks)
    except OSError:
        cache_tmp.unlink(missing_ok=True)
    return marks, False


async def silence_part(destination, millis, ffmpeg):
    # Match Edge's normal 24 kHz mono MP3 stream. Silence is local; no request.
    subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-y", "-f", "lavfi",
                    "-i", "anullsrc=r=24000:cl=mono", "-t", f"{millis/1000:.3f}",
                    "-c:a", "libmp3lame", "-b:a", "48k", str(destination)], check=True)


def markdown_readable(text):
    """Mask presentation syntax with UTF-16-equivalent spaces, keeping source offsets."""
    def mask(match):
        return " " * utf16_len(match.group())
    def retain(match, group):
        original = match.group()
        left = match.start(group) - match.start()
        right = match.end(group) - match.start()
        return " " * utf16_len(original[:left]) + original[left:right] + " " * utf16_len(original[right:])
    for pattern in (
        r"(?m)^[ \t]{0,3}(?:```|~~~)[^\r\n]*$",
        r"(?m)^[ \t]{0,3}#{1,6}[ \t]+",
        r"(?m)^[ \t]*>[ \t]?",
        r"(?m)^[ \t]*[-+*][ \t]+(?:\[[ xX]\][ \t]+)?",
        r"(?m)^[ \t]*[0-9]+[.)][ \t]+",
        r"(?m)^[ \t]*(?:-{3,}|\*{3,}|_{3,})[ \t]*$",
    ):
        text = re.sub(pattern, mask, text)
    text = re.sub(r"!?\[([^\]\r\n]+)\]\([^\)\r\n]+\)", lambda m: retain(m, 1), text)
    text = re.sub(r"(?<!\\)(\*\*\*|\*\*|__|~~|\*|_|`)([^\r\n]+?)\1", lambda m: retain(m, 2), text)
    text = re.sub(r"(?m)^[ \t]*\|?[ \t]*:?-{3,}:?[ \t]*(?:\|[ \t]*:?-{3,}:?[ \t]*)+\|?[ \t]*$", mask, text)
    text = re.sub(r"(?m)^\|([^\r\n]*\|)[ \t]*$", lambda m: m.group().replace("|", " "), text)
    return text


async def synthesize_progressive(source, voice, directory, cache_path, ffmpeg,
                                 selection_start="0", selection_length=None,
                                 mode="english", english_voice="en-US-GuyNeural",
                                 spanish_voice="es-CL-LorenzoNeural"):
    root, cache = Path(directory), Path(cache_path)
    cache.mkdir(parents=True, exist_ok=True)
    prune_cache(cache)
    # Full document stays local. Only scoped, decoded text spans are sent to Edge.
    text = Path(source).read_bytes().decode("utf-8")
    start = int(selection_start)
    length = utf16_len(text) - start if selection_length is None else int(selection_length)
    if start < 0 or length < 0 or start + length > utf16_len(text):
        raise ValueError("Rango de lectura no válido.")
    spans = parse_markup(text, voice, mode, english_voice, spanish_voice)
    filenames = []
    first = True

    async def publish(offset, original, spoken, style, substitution=False, pause_ms=0):
        nonlocal first
        # Prebuffer only a bounded number of fragments. The controller raises the
        # allowance as playback advances, or sets -1 for a complete export.
        gate = root / "demand"
        while gate.exists():
            try:
                allowance = int(gate.read_text())
                if allowance < 0 or len(filenames) < allowance:
                    break
            except (ValueError, OSError):
                pass
            await asyncio.sleep(0.2)
        stem = f"part-{len(filenames):06d}"
        destination = root / (stem + ".mp3")
        if pause_ms:
            await silence_part(destination, pause_ms, ffmpeg)
            marks, reused = [], False
        else:
            marks, reused = await cached_part(spoken, style.voice, cache, destination,
                                                style.rate, style.pitch, style.volume)
            first = False
        atomic_json(root / (stem + ".json"), {"offset": offset, "text": original, "spoken": spoken,
                    "marks": marks, "reused": reused, "transformed": substitution,
                    "pause": bool(pause_ms), "voice": style.voice})
        filenames.append(destination.name)

    for span in scoped_spans(spans, start, length):
        if span.pause_ms:
            await publish(span.offset, span.text, "", span.style, pause_ms=span.pause_ms)
        elif span.substitution is not None:
            await publish(span.offset, span.text, span.substitution, span.style, substitution=True)
        else:
            for offset, part in split_text(markdown_readable(span.text), first=first):
                spoken = part
                if spoken.strip():
                    await publish(span.offset + offset, part, spoken, span.style)
    if not filenames:
        raise RuntimeError("No hay texto que pueda leerse.")
    final = root / "voz.mp3"
    temporary = root / "voz-final.mp3"
    if len(filenames) == 1:
        link_or_copy(root / filenames[0], temporary)
    else:
        (root / "concat.txt").write_text("".join(f"file '{name}'\n" for name in filenames), encoding="utf-8")
        # No recoding, so the voice's source quality is retained.
        subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-y", "-f", "concat",
                        "-safe", "1", "-i", "concat.txt", "-c:a", "copy", temporary.name],
                       cwd=root, check=True)
    os.replace(temporary, final)
    atomic_json(root / "complete.json", {"parts": len(filenames)})
    prune_cache(cache)


if __name__ == "__main__":
    try:
        if len(sys.argv) == 3 and sys.argv[1] == "voices":
            asyncio.run(voices(sys.argv[2]))
        elif len(sys.argv) in (7, 12) and sys.argv[1] == "progressive":
            asyncio.run(synthesize_progressive(*sys.argv[2:]))
        else:
            raise SystemExit("Comando incorrecto.")
    except ValueError as error:
        print(f"Comandos de lectura: {error}", file=sys.stderr)
        raise SystemExit(2) from None
