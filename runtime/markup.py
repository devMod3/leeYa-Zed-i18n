"""leeYa reading commands. This is application markup, not raw Azure SSML."""
from dataclasses import dataclass, replace
from datetime import date
import re


def utf16_len(text):
    return len(text.encode("utf-16-le")) // 2


def utf16_slice(text, start, end):
    if start == 0 and end == utf16_len(text):
        return text
    return text.encode("utf-16-le")[start * 2:end * 2].decode("utf-16-le")


@dataclass(frozen=True)
class SpeechStyle:
    voice: str
    locale: str
    rate: str = "+0%"
    pitch: str = "+0Hz"
    volume: str = "+0%"
    keep_voice: bool = False


@dataclass(frozen=True)
class Span:
    offset: int
    text: str
    style: SpeechStyle
    substitution: str | None = None
    pause_ms: int = 0


# Only recognized commands are treated as markup; ordinary brackets and Markdown survive.
ALIASES = {
    "en": "en", "es": "es", "en-misma": "en-misma", "es-misma": "es-misma",
    "misma-voz": "keep-voice", "same-voice": "keep-voice",
    "pausa": "pause", "pause": "pause", "break": "pause",
    "velocidad": "rate", "rate": "rate", "tono": "pitch", "pitch": "pitch",
    "volumen": "volume", "volume": "volume", "voz": "voice", "voice": "voice",
    "énfasis": "emphasis", "enfasis": "emphasis", "emphasis": "emphasis",
    "lento": "slow", "rapido": "fast", "rápido": "fast",
    "pron": "sub", "sub": "sub", "say-as": "say-as",
    "deletrear": "characters", "digitos": "digits", "dígitos": "digits",
    "phoneme": "phoneme",
}
TOKEN = re.compile(r"(?<!\\)(?:\{\{/?[\w-]+(?:=[^{}\r\n]*)?\}\}|\[/?[\w-]+(?:=[^\]\r\n]*)?\]|</?[\w-]+(?:=[^>\r\n]*)?>|(?<!\{)\{/?[\w-]+(?:=[^{}\r\n]*)?\}|\(/?[\w-]+(?:=[^)\r\n]*)?\))", re.UNICODE)
BODY = re.compile(r"^(/?)([\w-]+)(?:=(.*))?$", re.UNICODE)

def token_parts(token):
    width = 2 if token.startswith("{{") else 1
    closing, name, value = BODY.fullmatch(token[width:-width]).groups()
    return closing, name.lower(), value, token[:width]

VOICE = re.compile(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]+)+Neural(?:HD)?", re.IGNORECASE)
TRANSFORMS = {"sub", "say-as", "characters", "digits"}
ES_DIGITS = "cero uno dos tres cuatro cinco seis siete ocho nueve".split()
EN_DIGITS = "zero one two three four five six seven eight nine".split()
ES_MONTHS = "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split()
EN_MONTHS = "January February March April May June July August September October November December".split()


def default_locale(voice):
    return "en" if voice.lower().startswith("en-") else "es"


def signed_setting(value, unit, minimum, maximum, label):
    value = (value or "").strip()
    match = re.fullmatch(r"([+-]?\d+)\s*" + re.escape(unit), value, re.IGNORECASE)
    if not match or not minimum <= int(match[1]) <= maximum:
        raise ValueError(f"[{label}] requiere un valor entre {minimum:+d}{unit} y {maximum:+d}{unit}.")
    return f"{int(match[1]):+d}{unit}"


def duration_ms(value):
    match = re.fullmatch(r"(\d+(?:[.,]\d+)?)\s*(ms|s)", (value or "").strip(), re.IGNORECASE)
    if not match:
        raise ValueError("Usa [pausa=800ms] o [pausa=1.5s].")
    millis = round(float(match[1].replace(",", ".")) * (1000 if match[2].lower() == "s" else 1))
    if not 50 <= millis <= 30000:
        raise ValueError("La pausa debe durar entre 50 ms y 30 s.")
    return millis


def interpret(text, command, value, locale):
    """Textual interpretation, not SSML phonemes or a server say-as element."""
    if command == "sub":
        if not value or not value.strip():
            raise ValueError("[pron] y [sub] necesitan un texto de sustitución: [pron=alias]palabra[/pron].")
        return value.strip()
    kind = (value or "").strip().lower() if command == "say-as" else command
    english = locale == "en"
    if kind == "digits":
        words = EN_DIGITS if english else ES_DIGITS
        if not any(c in "0123456789" for c in text):
            raise ValueError("El comando digits necesita al menos un dígito.")
        return " ".join(words[int(c)] if c in "0123456789" else c for c in text if not c.isspace())
    if kind == "characters":
        return ", ".join(c for c in text if not c.isspace())
    if kind == "date":
        try:
            d = date.fromisoformat(text.strip())
        except ValueError:
            raise ValueError("[say-as=date] usa el formato AAAA-MM-DD.") from None
        return f"{EN_MONTHS[d.month-1]} {d.day}, {d.year}" if english else f"{d.day} de {ES_MONTHS[d.month-1]} de {d.year}"
    if kind == "time":
        match = re.fullmatch(r"(\d{1,2}):(\d{2})", text.strip())
        if not match or not (0 <= int(match[1]) <= 23 and 0 <= int(match[2]) <= 59):
            raise ValueError("[say-as=time] usa HH:MM de 00:00 a 23:59.")
        h, m = int(match[1]), int(match[2])
        if english:
            return f"{h % 12 or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"
        return f"{h} horas" + (f" y {m} minutos" if m else "")
    if kind in ("number", "cardinal"):
        if not re.fullmatch(r"[+-]?\d+(?:[.,]\d+)*", text.strip()):
            raise ValueError("[say-as=number] necesita una cifra numérica.")
        return text.strip()
    raise ValueError("say-as admite digits, characters, date, time y number.")


def parse_markup(document, main_voice, mode="english", english_voice="en-US-GuyNeural",
                 spanish_voice="es-CL-LorenzoNeural"):
    """Return source-aligned spans; validate all known tags before any network request."""
    if mode not in ("english", "same"):
        raise ValueError("Modalidad de idiomas desconocida.")
    if mode == "english" and (not english_voice.lower().startswith("en-") or not spanish_voice.lower().startswith("es-")):
        raise ValueError("Configura identificadores de voces en inglés y español en Idiomas.")
    style = SpeechStyle(main_voice, default_locale(main_voice))
    spans = []
    stack = []
    cursor = offset = 0
    transform = None

    # Markdown literals and ordinary links must not activate speech instructions.
    protected = sorted((m.start(), m.end()) for pattern in (
        r"(?ms)^[ \t]{0,3}(```+|~~~+)[^\n]*\n.*?(?:^[ \t]{0,3}\1[ \t]*$|\Z)",
        r"`+[^`\r\n]+`+",
        r"!?\[[^\]\r\n]+\]\([^\r\n)]*\)",
    ) for m in re.finditer(pattern, document))
    pos = 0
    furthest = -1
    for match in TOKEN.finditer(document):
        while pos < len(protected) and protected[pos][0] <= match.start():
            furthest = max(furthest, protected[pos][1])
            pos += 1
        if match.start() < furthest:
            continue
        closing, name, value, delimiter = token_parts(match[0])
        command = ALIASES.get(name)
        if command is None:
            continue
        if delimiter == "(" and not closing and value is None and not re.search(
            r"\(/" + re.escape(name) + r"\)", document[match.end():], re.I
        ):
            continue
        if command == "phoneme":
            raise ValueError("La fonética IPA no está disponible en Edge-TTS. Usa [pron=alias]texto[/pron].")
        if transform is not None:
            expected, start, start_offset, transform_style, arg, expected_delimiter = transform
            if not closing or command != expected or value is not None or delimiter != expected_delimiter:
                raise ValueError("No anides instrucciones dentro de pron, sub, say-as, deletrear o digitos.")
            raw = document[start:match.start()]
            if not raw.strip():
                raise ValueError("Una instrucción de pronunciación no puede estar vacía.")
            spoken = interpret(raw, expected, arg, transform_style.locale)
            spans.append(Span(start_offset, raw, transform_style, spoken))
            offset = start_offset + utf16_len(raw) + utf16_len(match[0])
            cursor = match.end()
            transform = None
            continue
        plain = document[cursor:match.start()]
        if plain:
            spans.append(Span(offset, plain, style))
        offset += utf16_len(plain)
        token_offset = offset
        offset += utf16_len(match[0])
        cursor = match.end()
        if closing:
            if value is not None or not stack or stack[-1][0] != command or stack[-1][2] != delimiter:
                raise ValueError(f"Etiqueta de cierre inesperada: [/{name}]. Revisa el orden de apertura y cierre.")
            _, style, _ = stack.pop()
            continue
        if command == "pause":
            spans.append(Span(token_offset, match[0], style, pause_ms=duration_ms(value)))
            continue
        if command in TRANSFORMS:
            transform = (command, cursor, offset, style, value, delimiter)
            continue
        old = style
        if command in ("en", "es", "en-misma", "es-misma"):
            if value is not None:
                raise ValueError(f"Usa [{name}]texto[/{name}], sin parámetro.")
            locale = command[:2]
            target = english_voice if locale == "en" else spanish_voice
            keep = style.keep_voice or command.endswith("-misma") or mode == "same"
            style = replace(style, voice=style.voice if keep else target, locale=locale)
        elif command == "keep-voice":
            if value is not None:
                raise ValueError("Usa [misma-voz]texto[/misma-voz], sin parámetro.")
            style = replace(style, keep_voice=True)
        elif command == "voice":
            target = (value or "").strip()
            if not VOICE.fullmatch(target):
                raise ValueError("Usa un identificador de voz: [voz=en-US-GuyNeural]texto[/voz].")
            style = replace(style, voice=target, locale=default_locale(target))
        elif command == "rate":
            style = replace(style, rate=signed_setting(value, "%", -50, 100, name))
        elif command == "pitch":
            style = replace(style, pitch=signed_setting(value, "Hz", -50, 50, name))
        elif command == "volume":
            style = replace(style, volume=signed_setting(value, "%", -100, 100, name))
        elif command == "emphasis":
            if value is not None:
                raise ValueError("Usa [enfasis]texto[/enfasis], sin parámetro.")
            # Edge cannot request the real SSML emphasis tag; a mild prosody preset approximates it.
            style = replace(style, rate="-8%", pitch="+5Hz", volume="+12%")
        elif command in ("slow", "fast"):
            if value is not None:
                raise ValueError(f"Usa [{name}]texto[/{name}], sin parámetro.")
            style = replace(style, rate="-15%" if command == "slow" else "+15%")
        stack.append((command, old, delimiter))
    if transform is not None:
        raise ValueError("Falta cerrar una instrucción de pronunciación.")
    if stack:
        raise ValueError(f"Falta cerrar la instrucción [{stack[-1][0]}].")
    tail = document[cursor:]
    if tail:
        spans.append(Span(offset, tail, style))
    return spans


def scoped_spans(spans, start, length):
    """Read only the user-selected UTF-16 range while retaining surrounding markup context."""
    end = start + length
    for span in spans:
        span_end = span.offset + utf16_len(span.text)
        lo, hi = max(start, span.offset), min(end, span_end)
        if lo >= hi:
            continue
        full = lo == span.offset and hi == span_end
        if span.pause_ms and not full:
            continue
        text = utf16_slice(span.text, lo - span.offset, hi - span.offset)
        # A partially selected alias is read literally, not expanded beyond the selection.
        yield Span(lo - start, text, span.style, span.substitution if full else None, span.pause_ms)
