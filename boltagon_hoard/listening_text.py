"""Turn a text, a Markdown note or a document into the phrases a voice can read, with pauses and chapters."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

MAX_PHRASE = 420
SENTENCE_PAUSE, ITEM_PAUSE, PARAGRAPH_PAUSE, HEADING_PAUSE = 160, 320, 520, 850

_ABBREVIATIONS = re.compile(
    r"(?:\b(?:sr|sra|srta|sres|dr|dra|d|dña|prof|ud|uds|vd|vds|núm|num|pág|págs|cap|art|ej|p|aprox|avda|tel|fig|vol|ed|ee|uu|s|a|"
    r"mr|mrs|ms|st|vs|no|etc|e\.g|i\.e)|\b[A-ZÁÉÍÓÚÑ])\.$", re.IGNORECASE)
_SENTENCE = re.compile(r"(?<=[.!?…])([\"'»”’)\]]*)\s+(?=[\"'«“‘(\[¿¡—–-]*[A-ZÁÉÍÓÚÜÑ0-9])")
_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
_ITEM = re.compile(r"^\s*(?:[-*+•]|\d{1,3}[.)])\s+(?:\[[ xX]\]\s+)?(.*)$")
_FENCE = re.compile(r"^\s*(```|~~~)")
_RULE = re.compile(r"^\s*([-*_=]\s*){3,}$")
_SPANISH = set("el la los las de del que y en un una es por con para se no lo su al como más pero sus le ya este porque cuando".split())
_ENGLISH = set("the of and to in is that it was for on are as with his they at be this have from or had by but what were when".split())


@dataclass(frozen=True)
class Phrase:
    text: str
    pause_ms: int = SENTENCE_PAUSE
    mark: str = ""
    kind: str = "text"      # text, heading or item
    paragraph: int = 0


def guess_language(text: str) -> str:
    words = re.findall(r"[a-záéíóúüñ]+", text[:20_000].lower())
    spanish = sum(word in _SPANISH for word in words) + 2 * len(re.findall(r"[ñ¿¡]", text[:20_000]))
    return "en-US" if sum(word in _ENGLISH for word in words) > spanish else "es-ES"


def plain(text: str) -> str:
    """What a person would say of a line of Markdown or simple HTML."""
    text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\[\^[^\]]+\]:?", "", text)
    text = re.sub(r"\[([^\]]+)\](?:\([^)]*\)|\[[^\]]*\])", r"\1", text)
    text = re.sub(r"<(https?://[^>\s]+)>", r"\1", text)
    text = re.sub(r"</?[a-zA-Z][^>]*>", " ", text)
    text = re.sub(r"https?://[^\s)>\]]+", lambda found: (urlsplit(found.group()).hostname or "").removeprefix("www."), text)
    text = re.sub(r"`+([^`]*)`+", r"\1", text)
    text = re.sub(r"(?<![\w*])(\*{1,3}|_{1,3}|~~)(?=\S)(.+?)(?<=\S)\1(?![\w*])", r"\2", text)
    text = re.sub(r"\\([\\`*_{}\[\]()#+\-.!|>~])", r"\1", text)
    return " ".join(text.split())


def sentences(text: str) -> list[str]:
    found: list[str] = []
    start = 0
    for match in _SENTENCE.finditer(text):
        part = text[start:match.end(1)].strip()
        if _ABBREVIATIONS.search(part):
            continue
        found.append(part)
        start = match.end()
    found.append(text[start:].strip())
    return [piece for part in found if part for piece in _shorter(part)]


def _shorter(text: str) -> list[str]:
    """A sentence with no end in sight is cut where a reader would breathe."""
    pieces = []
    while len(text) > MAX_PHRASE:
        window = text[:MAX_PHRASE]
        cut = max((window.rfind(mark) + len(mark) for mark in ("; ", ": ", ", ", " — ") if window.rfind(mark) > MAX_PHRASE // 3), default=0)
        cut = cut or window.rfind(" ") + 1 or MAX_PHRASE
        pieces.append(text[:cut].strip())
        text = text[cut:].strip()
    return [*pieces, text] if text else pieces


def _blocks(text: str):
    """``(kind, text, level)`` of each block: headings, list items and paragraphs. Code is not read aloud."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n\n").split("\n")
    if lines and lines[0].strip() == "---" and "---" in (line.strip() for line in lines[1:40]):
        lines = lines[next(i for i, line in enumerate(lines[1:], 1) if line.strip() == "---") + 1:]
    paragraph: list[str] = []
    fenced = False

    def flush():
        joined = " ".join(paragraph)
        paragraph.clear()
        return joined

    for line in lines:
        if _FENCE.match(line):
            fenced = not fenced
            if paragraph:
                yield "text", flush(), 0
            continue
        if fenced:
            continue
        heading, item = _HEADING.match(line), _ITEM.match(line)
        table = line.strip().startswith("|") and line.strip().endswith("|") and len(line.strip()) > 1
        if not line.strip() or _RULE.match(line) or heading or item or table:
            if paragraph:
                yield "text", flush(), 0
        if heading:
            yield "heading", heading.group(2), len(heading.group(1))
        elif item and not _RULE.match(line):
            yield "item", item.group(1), 0
        elif table:
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            if not all(re.fullmatch(r":?-{2,}:?", cell) or not cell for cell in cells):
                yield "item", ", ".join(cell for cell in cells if cell), 0
        elif line.strip() and not _RULE.match(line):
            words = re.sub(r"^\s*>+\s?", "", line).strip()
            # A word cut at the end of a line of a printed page.
            if paragraph and re.search(r"[a-záéíóúñ]-$", paragraph[-1]) and re.match(r"[a-záéíóúñ]", words):
                paragraph[-1] = paragraph[-1][:-1] + words
            else:
                paragraph.append(words)
    if paragraph:
        yield "text", flush(), 0


def phrases(text: str, *, title: str = "") -> list[Phrase]:
    result: list[Phrase] = []
    paragraph = 0
    for kind, body, level in _blocks(text):
        spoken = plain(body)
        if not any(char.isalnum() for char in spoken):
            continue
        paragraph += 1
        if kind == "heading":
            ended = spoken if spoken[-1] in ".!?…:" else spoken + "."
            result.append(Phrase(ended, HEADING_PAUSE, spoken[:200] if level <= 3 else "", "heading", paragraph))
            continue
        parts = [part for part in sentences(spoken) if any(char.isalnum() for char in part)]
        for index, part in enumerate(parts):
            pause = SENTENCE_PAUSE if index + 1 < len(parts) else ITEM_PAUSE if kind == "item" else PARAGRAPH_PAUSE
            result.append(Phrase(part, pause, "", kind, paragraph))
    if result and not result[0].mark:
        first = result[0]
        result[0] = Phrase(first.text, first.pause_ms, title[:200], first.kind, first.paragraph)
    return result


def units_text(units: list[dict]) -> str:
    """The units of a document (sections, pages, slides) as one text with headings."""
    parts = []
    for unit in units:
        body = (unit.get("text") or "").strip()
        title = " ".join((unit.get("title") or "").split())
        if title and unit.get("kind") not in ("page",) and not body.startswith(title):
            parts.append(f"## {title}")
        if body:
            parts.append(body)
    return "\n\n".join(parts)
