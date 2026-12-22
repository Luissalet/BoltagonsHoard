"""Turn a text, a Markdown note or a document into what a voice should read, and keep what it leaves out.

A page is written for the eye. :func:`script` drops the menus, the notices, the notes and the captions, tells a table row
by row, says that there is code instead of reading it, and puts the pauses where the structure of the text asks for them.
What it leaves out goes to ``Script.skipped`` with its reason and its place, so a person can look at it.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from urllib.parse import urlsplit

MAX_PHRASE = 420
SENTENCE_PAUSE, ITEM_PAUSE, PARAGRAPH_PAUSE, HEADING_PAUSE, SCENE_PAUSE = 160, 320, 520, 850, 1300
CHAPTER_LEAD = 1100         # before a heading that opens a chapter
TABLE_ROWS = 8              # a longer table is described, not recited

REASONS = {
    "menu": ("Menú o botones", "Menu or buttons"), "notice": ("Aviso de la página", "Page notice"),
    "related": ("Enlace a otro artículo", "Link to another article"), "image": ("Imagen", "Image"),
    "caption": ("Pie de figura", "Caption"), "note": ("Nota al pie", "Footnote"), "citation": ("Cita bibliográfica", "Citation"),
    "references": ("Bibliografía", "References"), "header": ("Cabecera o número de página", "Page header or number"),
    "address": ("Dirección", "Address"), "code": ("Código", "Code"), "formula": ("Fórmula", "Formula"),
    "table": ("Filas de una tabla larga", "Rows of a long table"), "source": ("Fuente de los datos", "Source of the data"),
}

_ABBREVIATIONS = re.compile(
    r"(?:(?<!\w)(?:sr|sra|srta|sres|sras|dr|dra|dres|d|dña|prof|profa|ud|uds|vd|vds|núm|n|nº|pág|págs|pp|cap|caps|arts?|ap|apdo|ej|p|aprox|"
    r"avda|av|pza|plza|ctra|tel|teléf|tfno|figs?|vols?|ed|ee|uu|s|a|c|ss|j|jj|cc|rr|ff|min|máx|mín|dir|expte|fdo|gral|dpto|depto|izq|dcha|"
    r"cf|cfr|i|e|trad|mr|mrs|ms|st|vs|no|nos|etc|ch|sec|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec|incl|approx|gen|sen|rep|gov|capt|lt|sgt|"
    r"col|rev|hon|inc|ltd|co|corp|al|u\.s|e\.g|i\.e)|\b[A-ZÁÉÍÓÚÑ])\.$", re.IGNORECASE)
_ENDS_ANYWAY = re.compile(r"(?:etc|[ap]\.m|a\. ?C|d\. ?C|al|co|inc|ltd|corp|u\.s)\.$", re.IGNORECASE)
_ENDS_IN_UNIT = re.compile(r"(?:\d\s?|[°º])(?:min|[a-zA-Z])\.$")
_SENTENCE = re.compile(r"(?<=[.!?…])([\"'»”’)\]]*)\s+(?=[\"'«“‘(\[¿¡—–-]*[A-ZÁÉÍÓÚÜÑ0-9])")
_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
_ITEM = re.compile(r"^(\s*)(?:([-*+•‣◦])|(\d{1,3})[.)])\s+(?:\[[ xX]\]\s+)?(.*)$")
_FENCE = re.compile(r"^\s*(`{3,}|~{3,})\s*([\w+#.-]*)")
_RULE = re.compile(r"^\s*(?:([-*_=•·])\s*){3,}$")
_IMAGE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]\[]*)\]\(([^)\s]*)(?:\s+\"[^\"]*\")?\)")
_FOOTNOTE = re.compile(r"^\s*\[\^([^\]]+)\]:\s*(.*)$")
_SPANISH = set("el la los las de del que y en un una es por con para se no lo su al como más pero sus le ya este porque cuando".split())
_ENGLISH = set("the of and to in is that it was for on are as with his they at be this have from or had by but what were when".split())

_YEAR = r"(?:1[5-9]|20)\d{2}[a-z]?"
_CITES = re.compile(
    rf"\s*\((?=[^()]*{_YEAR})(?:(?:v[ée]ase|ver|cf\.|see|e\.g\.,?|p\. ej\.,?)\s+)?"
    rf"(?:[A-ZÁÉÍÓÚÑ][^();\d]*,?\s*{_YEAR}(?:,\s*{_YEAR})*(?:,\s*(?:pp?|págs?)\.\s*[\d–-]+)?(?:;\s*)?)+\)"
    rf"|\s*\({_YEAR},\s*(?:pp?|págs?)\.\s*[\d–-]+\)"
    r"|\s*\[\d{1,3}(?:\s*[,;–-]\s*\d{1,3})*\]"
    r"|\s*\[(?:cita requerida|citation needed|nota \d+|note \d+)\]")
_SEE = re.compile(r"\s*\((?:(?:v[ée]ase|ver|see|cf\.)\s+)?(?:la\s+|the\s+)?(?:figs?\.|figuras?|figures?|tablas?|tables?|cuadros?|gr[áa]ficos?|anexos?|appendix)\s*[\dIVX]+[a-z]?(?:\s*(?:,|y|and|a|-)\s*[\dIVX]+)*\)",
                  re.IGNORECASE)
_SEE_INSIDE = re.compile(r";\s*(?:v[ée]ase\s+|see\s+)?(?:la\s+)?(?:figs?\.|figuras?|figures?|tablas?|tables?)\s*[\dIVX]+[a-z]?(?=\))", re.IGNORECASE)
_RAISED_NOTE = re.compile(r"(?<=[a-záéíóúñA-ZÁÉÍÓÚÑ»”)\].,])[¹²³⁴⁵⁶⁷⁸⁹⁰]+(?![\w⁰¹²³⁴⁵⁶⁷⁸⁹])")
_UNIT_BEFORE = re.compile(r"(?:^|[\s\d/])(?:k|c|m|d|h|µ|n)?m$")
_CAPTION = re.compile(r"^(?:\*{1,2}|_)?\s*(?:figura|fig\.|figure|tabla|table|cuadro|gr[áa]fico|chart|imagen|image|ilustraci[óo]n|mapa|foto(?:graf[íi]a)?|photo)\s*(?:n\.?º\s*)?(?:\d+[a-z]?|[IVX]+)?\s*(?:\*{1,2}|_)?\s*[.:—–|]",
                      re.IGNORECASE)
_CREDIT = re.compile(r"\b(?:foto(?:graf[íi]a)?s?|imagen|cr[ée]ditos?|photo(?:graph)?|image|credit|courtesy)\s*(?::|/|by\b)", re.IGNORECASE)
_SOURCE = re.compile(r"^(?:\*|_)*\s*(?:fuentes?|sources?|elaboraci[óo]n propia)\s*:", re.IGNORECASE)
_RELATED = re.compile(
    r"^\W*(?:lee(?:r)? tambi[ée]n|tambi[ée]n te puede interesar|te puede interesar|te recomendamos|m[áa]s sobre|noticias? relacionadas?|art[íi]culos? relacionados?|contenidos? relacionados?|"
    r"related(?: (?:articles?|stories|posts?))?|read (?:also|next|more)|see also|you (?:may|might) also like|more (?:on|from|stories)|recommended|keep reading|sigue leyendo)\b\s*(?::|\.|-|—|$)?",
    re.IGNORECASE)
_NOTICE = re.compile(
    r"cookies?\b.{0,80}(?:acept|consent|experienc|mejorar|accept|use|privacy)|(?:acept|utiliz|usa|we use|accept).{0,40}\bcookies?\b|todos los derechos reservados|all rights reserved|^\W*(?:©|copyright\b)|"
    r"^\W*(?:suscr[íi]be(?:te|se)|subscribe|sign (?:in|up)|log ?in|reg[íi]str(?:ate|ese)|inicia(?:r)? sesi[óo]n|newsletters?|bolet[íi]n|publicidad|advertisement|sponsored|anuncio|contenido patrocinado|"
    r"skip to (?:main )?content|saltar al contenido|ir al contenido|volver arriba|back to top|cargando|loading|men[úu]|buscar|search|comentarios?|comments?|deja (?:un|tu) comentario|leave a comment|"
    r"s[íi]guenos|follow us|comparte|compartir|share(?: this)?(?: article| story| post)?|copiar enlace|copy link|imprimir|print|configurar|aceptar todas?|rechazar(?: todas?)?|accept all|reject all|política de privacidad|"
    r"privacy policy|aviso legal|terms of (?:use|service)|contacto|contact us|about us|qui[ée]nes somos)\b[^.!?]{0,60}$", re.IGNORECASE)
_READING_TIME = re.compile(r"(?:\s*[·|•,–-]\s*)?\b(?:\d+\s*min(?:utos?|utes?|s)?\.?\s*(?:de lectura|read(?:ing time)?)|(?:tiempo de lectura|reading time)\s*:?\s*\d+\s*min(?:utos?|utes?)?\.?)", re.IGNORECASE)
_ONLY_ADDRESS = re.compile(
    r"^\W*(?:(?:m[áa]s (?:informaci[óo]n|detalles)|read more|more (?:information|info|details)|fuente|source|disponible|available|enlace|link|web|url|v[ée]ase|see|visit[ae]?|en|at|en l[íi]nea|online)\b[\s\w]{0,20})?"
    r"[\s:—-]*(?:<?https?://\S+>?|www\.\S+|doi:\s*\S+)\W*$", re.IGNORECASE)
_REFERENCES = re.compile(
    r"^\W*(?:\d+\.?\s*)?(?:referencias(?: bibliogr[áa]ficas)?|bibliograf[íi]a|obras citadas|notas(?: al pie)?|enlaces externos|v[ée]ase tambi[ée]n|references|bibliography|works cited|footnotes|notes|external links|see also|further reading|"
    r"comentarios|comments|related articles|art[íi]culos relacionados)\W*$", re.IGNORECASE)
_LANGUAGES = {"py": "Python", "python": "Python", "js": "JavaScript", "javascript": "JavaScript", "ts": "TypeScript", "typescript": "TypeScript", "java": "Java", "c": "C", "cpp": "C++", "c++": "C++",
              "cs": "C#", "csharp": "C#", "go": "Go", "rust": "Rust", "rs": "Rust", "sql": "SQL", "html": "HTML", "css": "CSS", "json": "JSON", "yaml": "YAML", "yml": "YAML", "r": "R", "php": "PHP", "ruby": "Ruby"}
_SHELL = {"bash", "sh", "shell", "zsh", "console", "powershell", "ps1", "cmd", "bat", "terminal"}


@dataclass(frozen=True)
class Phrase:
    text: str
    pause_ms: int = SENTENCE_PAUSE
    mark: str = ""
    kind: str = "text"      # text, heading, item, quote, table or aside (said by the reader, not in the text)
    paragraph: int = 0
    say: str = ""           # what the voice says when it is not the text itself
    speaker: str = ""

    @property
    def spoken(self) -> str:
        return self.say or self.text


@dataclass
class Skipped:
    kind: str
    text: str
    before: int = 0         # the index of the phrase that comes after it

    def wire(self) -> dict:
        es, en = REASONS[self.kind]
        return {"kind": self.kind, "label": {"es": es, "en": en}, "text": self.text[:2000], "before": self.before}


@dataclass
class Script:
    lang: str
    phrases: list[Phrase] = field(default_factory=list)
    skipped: list[Skipped] = field(default_factory=list)


def guess_language(text: str) -> str:
    words = re.findall(r"[a-záéíóúüñ]+", text[:20_000].lower())
    spanish = sum(word in _SPANISH for word in words) + 2 * len(re.findall(r"[ñ¿¡]", text[:20_000]))
    return "en-US" if sum(word in _ENGLISH for word in words) > spanish else "es-ES"


def plain(text: str) -> str:
    """What a person would see of a line of Markdown or simple HTML."""
    text = _IMAGE.sub(r"\1", text)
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
            capital = re.match(r"[«\"“(¿¡]*[A-ZÁÉÍÓÚÑ]", text[match.end():])
            if not (capital and (_ENDS_ANYWAY.search(part) or _ENDS_IN_UNIT.search(part))):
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


# ------------------------------------------------------------------------------------------------ blocks

@dataclass
class _Block:
    kind: str               # text, heading, item, quote, table, code, formula, rule or a reason to leave it out
    text: str
    level: int = 0
    number: int = 0
    rows: list[list[str]] = field(default_factory=list)


def _page_furniture(lines: list[str]) -> set[int]:
    """The lines a printed page repeats: its header, its footer and its number. The first header stays, as the title."""
    found: set[int] = set()
    short = [(index, re.sub(r"\d+", "#", " ".join(line.split()))) for index, line in enumerate(lines) if 0 < len(line.strip()) < 90 and not re.match(r"\s*(?:[#>|*+-]|\d+[.)]\s)", line)]
    seen = Counter(text for _, text in short)
    numbers = [index for index, line in enumerate(lines) if re.fullmatch(r"\s*(?:[-–—]\s*)?(?:(?:p[áa]g(?:ina)?|page)\.?\s*)?\d{1,4}(?:\s*(?:de|of|/)\s*\d{1,4})?(?:\s*[-–—])?\s*", line, re.IGNORECASE)
               and (index == 0 or not lines[index - 1].strip()) and (index + 1 == len(lines) or not lines[index + 1].strip())]
    if len(numbers) >= 2 or any(re.search(r"p[áa]g|page|de|of|/", lines[index], re.IGNORECASE) for index in numbers):
        found.update(numbers)
    first: set[str] = set()
    for index, text in short:
        if seen[text] >= 3 and text.strip("# ") and not re.search(r"[.!?:]\s*$", text) or (seen[text] == 2 and len(numbers) >= 2 and text.strip("# ") and not re.search(r"[.!?:,]\s*$", text)):
            if text in first or index in found:
                found.add(index)
            first.add(text)
    return found


#: «834 palabras · 22/12/2026», under the title of a text that an app wrote out.
_COUNTED = re.compile(r"\W*\d[\d.,]*\s*(?:palabras|words|caracteres|characters)\b(?:\s*[·|,–—-]\s*[\w/.,: -]{0,40})?\W*", re.IGNORECASE)


def _is_menu(line: str) -> bool:
    links = _LINK.findall(line)
    if not links:
        return False
    rest = re.sub(r"[\W_]+", "", _LINK.sub("", _IMAGE.sub("", line)))
    inside = sum(len(text) for text, _ in links)
    return len(rest) <= max(3, inside // 8) and (len(links) >= 2 or all(url in ("", "#") or url.startswith("#") for _, url in links))


def _blocks(text: str) -> list[_Block]:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n\n").split("\n")
    if lines and lines[0].strip() == "---" and "---" in (line.strip() for line in lines[1:40]):
        lines = lines[next(i for i, line in enumerate(lines[1:], 1) if line.strip() == "---") + 1:]
    furniture = _page_furniture(lines)
    blocks: list[_Block] = []
    paragraph: list[str] = []
    fence, code, language, formula = "", [], "", False
    split_page = False

    def flush() -> None:
        nonlocal split_page
        if not paragraph:
            return
        joined = " ".join(paragraph)
        paragraph.clear()
        last = next((block for block in reversed(blocks) if block.kind != "header"), None)
        if split_page and last is not None and last.kind == "text" and re.search(r"[\w,;-]$", last.text) and re.match(r"[a-záéíóúñü(«]", joined):
            last.text = last.text[:-1] + joined if re.search(r"[a-záéíóúñ]-$", last.text) else f"{last.text} {joined}"
        else:
            blocks.append(_Block("text", joined))
        split_page = False

    index = 0
    while index < len(lines):
        line = lines[index]
        index += 1
        opened = _FENCE.match(line)
        if fence:
            if opened and opened[1][0] == fence[0] and len(opened[1]) >= len(fence):
                blocks.append(_Block("code", "\n".join(code), level=len([part for part in code if part.strip()]), rows=[[language]]))
                fence, code = "", []
            else:
                code.append(line)
            continue
        if opened:
            flush()
            fence, language = opened[1], opened[2].lower()
            continue
        if line.strip() in ("$$", r"\[", r"\]"):
            flush()
            if formula:
                blocks.append(_Block("formula", "\n".join(code)))
                code = []
            formula = not formula
            continue
        if formula:
            code.append(line)
            continue
        if index - 1 in furniture:
            flush()
            blocks.append(_Block("header", line.strip()))
            continue
        if not line.strip():
            was = bool(paragraph)
            flush()
            if not was and blocks and blocks[-1].kind == "header":
                split_page = True
            continue
        if re.fullmatch(r"\s*\$\$.+\$\$\s*", line):
            flush()
            blocks.append(_Block("formula", line.strip().strip("$")))
            continue
        note = _FOOTNOTE.match(line)
        if note:
            flush()
            body = [note[2]]
            while index < len(lines) and re.match(r"\s{2,}\S", lines[index]):
                body.append(lines[index].strip())
                index += 1
            blocks.append(_Block("note", " ".join(body)))
            continue
        heading, item = _HEADING.match(line), _ITEM.match(line)
        if _RULE.match(line):
            if paragraph and set(line.strip()) <= {"=", "-"}:  # a heading underlined by hand
                words = " ".join(paragraph)
                paragraph.clear()
                blocks.append(_Block("heading", words, 1 if "=" in line else 2))
            else:
                flush()
                blocks.append(_Block("rule", ""))
            continue
        if heading:
            flush()
            blocks.append(_Block("heading", heading[2], len(heading[1])))
            continue
        stripped = line.strip()
        if stripped.startswith("|") and stripped.endswith("|") and len(stripped) > 1 or (re.match(r"^\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+$", line) and paragraph and "|" in paragraph[-1]):
            header = paragraph.pop() if paragraph and not stripped.startswith("|") else None
            flush()
            rows = [header] if header else []
            rows.append(stripped)
            while index < len(lines) and "|" in lines[index] and lines[index].strip():
                rows.append(lines[index].strip())
                index += 1
            cells = [[plain(cell) for cell in re.split(r"(?<!\\)\|", row.strip().strip("|"))] for row in rows]
            ruled = any(all(re.fullmatch(r":?-{2,}:?", cell) or not cell for cell in row) for row in cells)
            cells = [row for row in cells if not all(re.fullmatch(r":?-{2,}:?", cell) or not cell for cell in row)]
            if cells:
                blocks.append(_Block("table", "\n".join(rows), level=int(ruled), rows=cells))
            continue
        if item and not (paragraph and item[3] and int(item[3]) != 1 and not (blocks and blocks[-1].kind == "item")):
            flush()
            body = [item[4]]
            while index < len(lines) and re.match(r"\s{2,}\S", lines[index]) and not _ITEM.match(lines[index]) and not _FENCE.match(lines[index]):
                body.append(lines[index].strip())
                index += 1
            blocks.append(_Block("item", " ".join(body), len(item[1]) // 2, int(item[3] or 0)))
            continue
        if re.match(r"^\s*>", line):
            flush()
            quoted = [re.sub(r"^\s*(?:>\s?)+", "", line)]
            while index < len(lines) and re.match(r"^\s*>", lines[index]):
                quoted.append(re.sub(r"^\s*(?:>\s?)+", "", lines[index]))
                index += 1
            for part in re.split(r"\n\s*\n", "\n".join(quoted)):
                if part.strip():
                    blocks.append(_Block("quote", " ".join(part.split())))
            continue
        alone = _kind_of_line(stripped, blocks[-1] if blocks and not paragraph else None)
        if alone:
            flush()
            blocks.append(_Block(alone, stripped))
            continue
        # A word cut at the end of a line of a printed page.
        if paragraph and re.search(r"[a-záéíóúñ]-$", paragraph[-1]) and re.match(r"[a-záéíóúñ]", stripped):
            paragraph[-1] = paragraph[-1][:-1] + stripped
        else:
            paragraph.append(stripped)
    if fence and code:
        blocks.append(_Block("code", "\n".join(code), level=len(code), rows=[[language]]))
    flush()
    return blocks


def _kind_of_line(line: str, before: _Block | None) -> str:
    """Why a line on its own is not read, or an empty string."""
    if _IMAGE.fullmatch(line) or re.fullmatch(r"\[!\[[^\]]*\]\([^)]*\)\]\([^)]*\)", line) or re.fullmatch(r"<img[^>]*>", line, re.IGNORECASE):
        return "image"
    if _is_menu(line):
        return "menu"
    words = plain(line)
    if before is not None and before.kind == "image" and (re.fullmatch(r"([*_]).+\1", line) or _CREDIT.search(line)) or (_CAPTION.match(line) and len(words) < 400):
        return "caption"
    if _SOURCE.match(line) and len(words) < 240 or (_CREDIT.match(words) and len(words) < 120):
        return "source"
    if _RELATED.match(words) and (len(words) < 160 or "](" in line) and (len(words) < 40 or ":" in words[:40] or "](" in line):
        return "related"
    if _ONLY_ADDRESS.match(line):
        return "address"
    if len(words) < 220 and _NOTICE.search(words) or _COUNTED.fullmatch(words):
        return "notice"
    if len(re.findall(r"\s\|\s", line)) >= 2 and all(len(part.split()) <= 3 for part in line.split("|")):
        return "menu"
    if re.fullmatch(r"(?:#\w+\s*){2,}", line):
        return "menu"
    return ""


# ------------------------------------------------------------------------------------------------ the script

def _clean(text: str, note) -> str:
    """The text of a paragraph without its calls to notes, citations and figures."""
    def drop(kind: str):
        def gone(match: re.Match[str]) -> str:
            note(kind, match.group().strip(" ;"))
            return ""
        return gone

    text = re.sub(r"\[\^[^\]]+\]", "", _IMAGE.sub(lambda match: (note("image", match[1] or "—"), "")[1], text))
    text = _SEE_INSIDE.sub(drop("citation"), _SEE.sub(drop("citation"), text))
    text = _CITES.sub(drop("citation"), text)
    text = _RAISED_NOTE.sub(lambda match: match.group() if _UNIT_BEFORE.search(text[:match.start()]) or text[match.start() - 1:match.start()].isdigit() else "", text)
    text = re.sub(r"\s*<sup>.*?</sup>", "", text)
    text = _READING_TIME.sub(drop("notice"), text)
    text = re.sub(r"\\\((.+?)\\\)|(?<!\$)\$(?=\S)([^$\n]*[\\^_{][^$\n]*)(?<=\S)\$", lambda match: _small_formula(match[1] or match[2]), text)
    return re.sub(r"\s+([,.;:])", r"\1", text)


def _small_formula(body: str) -> str:
    """``E = mc^2`` can be said; a sum over indexes cannot."""
    if len(body) > 40 or re.search(r"\\(?!times|cdot|approx|leq|geq|neq|pm|alpha|beta|gamma|pi|sigma|mu|lambda|delta|theta)[a-zA-Z]+|_\{|\\\\", body):
        return "[[formula]]"
    for name, sign in (("times", "×"), ("cdot", "×"), ("approx", "≈"), ("leq", "≤"), ("geq", "≥"), ("neq", "≠"), ("pm", "±")):
        body = body.replace("\\" + name, sign)
    return re.sub(r"[\\{}]", " ", body)


def _tell_table(rows: list[list[str]], ruled: bool, spanish: bool, note) -> list[tuple[str, str]]:
    """``(shown, said)`` of a table, as somebody would tell it."""
    head, body = (rows[0], rows[1:]) if ruled or len(rows) > 1 and not any(re.search(r"\d", cell) for cell in rows[0]) else ([], rows)
    if not body:
        return [(", ".join(cell for cell in rows[0] if cell), "")]
    count = len(body)
    columns = [cell for cell in head[1:] if cell]
    listed = _join(columns, spanish)
    if head and columns:
        what = f"{head[0]}, {listed}" if head[0] and len(columns) == 1 else listed
        intro = (f"Una tabla con {count} {'fila' if count == 1 else 'filas'}: {what}." if spanish else f"A table with {count} {'row' if count == 1 else 'rows'}: {what}.")
    else:
        intro = f"Una tabla con {count} filas." if spanish else f"A table with {count} rows."
    told = [("", intro)]

    def row_text(row: list[str]) -> str:
        name, cells = row[0], row[1:]
        if head and len(columns) > 1:
            parts = [f"{title.lower() if title[:2] != title[:2].upper() else title}, {cell}" for title, cell in zip(head[1:], cells) if cell]
        else:
            parts = [cell for cell in cells if cell]
        return f"{name}: {'; '.join(parts)}." if name and parts else "; ".join([name, *parts]).strip("; ") + "."

    if count <= TABLE_ROWS and max(map(len, rows)) <= 7:
        return [*told, *((", ".join(cell for cell in row if cell), row_text(row)) for row in body if any(row))]
    # A long table is described: its first rows and the extremes of each column of figures.
    told += [(", ".join(cell for cell in row if cell), row_text(row[:7])) for row in body[:3]]
    for index in range(1, min(6, max(map(len, rows)))):
        numbers = []
        for row in body:
            value = _figure(row[index], spanish) if index < len(row) else None
            if value is not None:
                numbers.append((value, row))
        if len(numbers) >= max(4, count * 0.8) and len({value for value, _ in numbers}) > 2:
            low, high = min(numbers, key=lambda pair: pair[0])[1], max(numbers, key=lambda pair: pair[0])[1]
            title = head[index] if index < len(head) and head[index] else (f"columna {index + 1}" if spanish else f"column {index + 1}")
            told.append(("", f"En {title}, el valor más alto es {high[index]}, de {high[0]}, y el más bajo, {low[index]}, de {low[0]}." if spanish
                         else f"In {title}, the highest is {high[index]}, for {high[0]}, and the lowest is {low[index]}, for {low[0]}."))
    note("table", "\n".join(" | ".join(row) for row in body[3:]))
    return told


def _figure(cell: str, spanish: bool) -> float | None:
    match = re.fullmatch(r"\W*(-?[\d.,]+)\s?\D{0,12}", cell)
    if not match:
        return None
    raw = match[1].strip(".,")
    raw = raw.replace(".", "").replace(",", ".") if spanish else raw.replace(",", "")
    try:
        return float(raw)
    except ValueError:
        return None


def _join(words: list[str], spanish: bool) -> str:
    if len(words) < 2:
        return "".join(words)
    last = words[-1]
    link = ("e" if re.match(r"h?i(?![aeo])", last.lower()) else "y") if spanish else "and"
    return f"{', '.join(words[:-1])} {link} {last}"


def script(text: str, *, title: str = "", lang: str | None = None, everything: bool = False) -> Script:
    """What to read of a text and what was left out. ``everything`` reads the notes, the captions and the notices too."""
    lang = lang or guess_language(text)
    spanish = not lang.lower().startswith("en")
    result = Script(lang)
    out, skipped = result.phrases, result.skipped
    blocks = _blocks(text)
    interview = sum(bool(re.match(r"^\W*[PQ][.:]\s", block.text)) for block in blocks) >= 1 and sum(bool(re.match(r"^\W*[RA][.:]\s", block.text)) for block in blocks) >= 1
    paragraph, refs_level, lead = 0, 0, 0

    def note(kind: str, words: str) -> None:
        if words.strip():
            skipped.append(Skipped(kind, words.strip(), len(out)))

    def add(shown: str, pause: int, *, mark: str = "", kind: str = "text", say: str = "") -> None:
        out.append(Phrase(shown, pause, mark, kind, paragraph, say if say != shown else ""))

    def longer(pause: int) -> None:
        if out and out[-1].pause_ms < pause:
            last = out[-1]
            out[-1] = Phrase(last.text, pause, last.mark, last.kind, last.paragraph, last.say)

    for position, block in enumerate(blocks):
        kind, body = block.kind, block.text
        if kind == "heading":
            refs_level = 0 if refs_level and block.level <= refs_level else refs_level
            if _REFERENCES.match(plain(body)) and not everything and position > 0:
                refs_level = block.level
                note("references", plain(body))
                continue
        if refs_level and not everything:
            if skipped and skipped[-1].kind == "references":
                skipped[-1].text = f"{skipped[-1].text}\n{plain(body)}"
            else:
                note("references", plain(body))
            continue
        if kind in REASONS and kind not in ("code", "formula", "table"):
            if not everything or kind in ("menu", "header", "image"):
                note(kind, plain(body) or body)
                continue
            kind = "text"
        if kind == "rule":
            longer(SCENE_PAUSE)
            continue
        if kind in ("code", "formula"):
            paragraph += 1
            note(kind, body)
            if kind == "formula":
                say = "Aquí hay una fórmula." if spanish else "There is a formula here."
            else:
                name, count = block.rows[0][0] if block.rows else "", max(1, block.level)
                known = _LANGUAGES.get(name)
                if name in _SHELL:
                    say = ("Aquí hay una orden de terminal." if count == 1 else f"Aquí hay {count} órdenes de terminal.") if spanish else ("There is a terminal command here." if count == 1 else f"There are {count} terminal commands here.")
                else:
                    of, lines = (f" en {known}" if spanish else f" in {known}") if known else "", (("línea" if count == 1 else "líneas") if spanish else ("line" if count == 1 else "lines"))
                    say = f"Aquí hay un código{of}, de {count} {lines}." if spanish else f"There is some code here{of}, {count} {lines} long."
            add("", PARAGRAPH_PAUSE, kind="aside", say=say)
            continue
        if kind == "table":
            paragraph += 1
            told = _tell_table(block.rows, bool(block.level), spanish, note)
            for index, (shown, said) in enumerate(told):
                add(shown, ITEM_PAUSE if index + 1 < len(told) else PARAGRAPH_PAUSE, kind="table" if shown else "aside", say=said)
            continue
        cleaned = _clean(body, note)
        if "[[formula]]" in cleaned:
            note("formula", body)
            cleaned = cleaned.replace("[[formula]]", "una fórmula" if spanish else "a formula")
        spoken = plain(cleaned)
        if not any(char.isalnum() for char in spoken):
            continue
        paragraph += 1
        if kind == "heading":
            ended = spoken if spoken[-1] in ".!?…:»\"”" else spoken + "."
            if out:
                longer(CHAPTER_LEAD if block.level <= 2 else HEADING_PAUSE)
            add(ended, HEADING_PAUSE, mark=spoken[:200] if block.level <= 3 else "", kind="heading")
            continue
        parts = [part for part in sentences(spoken) if any(char.isalnum() for char in part)]
        for index, part in enumerate(parts):
            last = index + 1 == len(parts)
            following = blocks[position + 1].kind if position + 1 < len(blocks) else ""
            pause = SENTENCE_PAUSE if not last else ITEM_PAUSE if kind == "item" and following == "item" else PARAGRAPH_PAUSE
            say = ""
            if index == 0:
                if kind == "item" and block.number:
                    say = f"{block.number}: {part}" if len(parts[0]) < 400 else ""
                elif kind == "quote" and not (out and out[-1].text.endswith(":")) and not (position and blocks[position - 1].kind == "quote"):
                    say = f"{'Cita' if spanish else 'Quote'}: {part}"
                elif interview and re.match(r"^[PQRA][.:]\s", part):
                    names = {"P": "Pregunta", "R": "Respuesta", "Q": "Question", "A": "Answer"}
                    say = f"{names[part[0]]}. {part[2:].strip()}"
            if re.match(r"^[—–-]\s*(?=[\w¿¡«])", say or part):
                say = re.sub(r"^[—–-]\s*", "", say or part)  # the dash of a dialogue is for the eye
            add(part, pause, kind=kind, say=say)
    if out and not out[0].mark:
        first = out[0]
        out[0] = Phrase(first.text, first.pause_ms, title[:200], first.kind, first.paragraph, first.say)
    return result


def phrases(text: str, *, title: str = "") -> list[Phrase]:
    return script(text, title=title).phrases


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
