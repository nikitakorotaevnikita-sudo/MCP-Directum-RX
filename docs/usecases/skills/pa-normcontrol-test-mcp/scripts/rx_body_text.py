"""Текст из тела версии документа Directum RX (Sungero MCP) — для скриптов навыков pa-*.

Sungero MCP текст не извлекает: get_version_download_link отдаёт ссылку на файл версии (docx, pdf, rtf, txt).
Скрипт превращает файл в простой текст, который ждут check_structure.py, extract_legal_refs.py, flag_markers.py
и compare_texts.py. Главное для docx — восстанавливает автоматическую нумерацию Word («1.», «1.1.», «а)»): без неё
пункты проекта теряют номера и проверки структуры и сравнение по пунктам не работают.

Запуск:  python rx_body_text.py ФАЙЛ|URL|- [-o ТЕКСТ.txt] [--base-url АДРЕС_СТЕНДА]
  ФАЙЛ  — скачанное тело версии; URL — ссылка из get_version_download_link (живёт несколько минут);
  «-»   — тело из stdin.
  -o    — записать текст в файл и вывести только короткую сводку (текст не попадает в контекст беседы).
  --base-url — адрес стенда RX: заменяет http://localhost в ссылке на скачивание (известная проблема стенда).
Коды выхода: 0 — успех; 2 — ошибка входных данных (нет файла, неподдерживаемый формат);
             3 — текста нет (пустой файл, скан без текстового слоя — нужен OCR); 1 — непредвиденная ошибка.
Внешние зависимости: только для pdf — pypdf.
"""

import argparse
import io
import re
import sys
import traceback
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

MAX_BYTES = 50 * 1024 * 1024
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
RUS_LOWER = "абвгдежзиклмнопрстуфхцчшщэюя"  # как в Word: без ё, й, ъ, ы, ь
LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]", "::1"}


class InputError(ValueError):
    """Файл не найден или формат не поддерживается."""


class NoTextError(ValueError):
    """Текста нет: пустой файл или скан без текстового слоя."""


# --- нумерация Word --------------------------------------------------------------------------------------------

def _roman(n: int) -> str:
    out = []
    for value, sym in ((1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"), (90, "XC"),
                       (50, "L"), (40, "XL"), (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")):
        while n >= value:
            out.append(sym)
            n -= value
    return "".join(out)


def _letters(n: int, alphabet: str) -> str:
    # Word после последней буквы удваивает: a … z, aa … zz.
    size = len(alphabet)
    return alphabet[(n - 1) % size] * ((n - 1) // size + 1)


def format_counter(n: int, fmt: str) -> str:
    if fmt == "decimalZero":
        return f"{n:02d}"
    if fmt == "lowerLetter":
        return _letters(n, "abcdefghijklmnopqrstuvwxyz")
    if fmt == "upperLetter":
        return _letters(n, "ABCDEFGHIJKLMNOPQRSTUVWXYZ")
    if fmt == "russianLower":
        return _letters(n, RUS_LOWER)
    if fmt == "russianUpper":
        return _letters(n, RUS_LOWER.upper())
    if fmt == "lowerRoman":
        return _roman(n).lower()
    if fmt == "upperRoman":
        return _roman(n)
    return str(n)


def _val(el, tag, default=None):
    if el is None:
        return default
    child = el.find(W + tag)
    if child is None:
        return default
    return child.get(W + "val", default)


class Numbering:
    """Счётчики списков Word: по абстрактному списку, с перезапуском через startOverride."""

    def __init__(self, numbering_xml, styles_xml):
        self.levels = {}      # abstractNumId -> ilvl -> (start, fmt, lvlText)
        self.nums = {}        # numId -> (abstractNumId, overrides ilvl -> start)
        self.styles = {}      # styleId -> (numId, ilvl, basedOn)
        self.counters = {}    # abstractNumId -> ilvl -> текущее значение
        self.started = set()  # numId, для которых уже применён startOverride
        if numbering_xml is not None:
            root = ET.fromstring(numbering_xml)
            for absn in root.findall(W + "abstractNum"):
                lvls = {}
                for lvl in absn.findall(W + "lvl"):
                    ilvl = int(lvl.get(W + "ilvl", "0"))
                    lvls[ilvl] = (int(_val(lvl, "start", "1") or 1), _val(lvl, "numFmt", "decimal"),
                                  _val(lvl, "lvlText", "") or "")
                self.levels[absn.get(W + "abstractNumId")] = lvls
            for num in root.findall(W + "num"):
                overrides = {}
                for ov in num.findall(W + "lvlOverride"):
                    start = _val(ov, "startOverride")
                    if start is not None:
                        overrides[int(ov.get(W + "ilvl", "0"))] = int(start)
                self.nums[num.get(W + "numId")] = (_val(num, "abstractNumId"), overrides)
        if styles_xml is not None:
            root = ET.fromstring(styles_xml)
            for st in root.findall(W + "style"):
                ppr = st.find(W + "pPr")
                numpr = ppr.find(W + "numPr") if ppr is not None else None
                self.styles[st.get(W + "styleId")] = (_val(numpr, "numId"), _val(numpr, "ilvl"), _val(st, "basedOn"))

    def _from_style(self, style_id):
        num_id = ilvl = None
        seen = set()
        while style_id and style_id not in seen and style_id in self.styles:
            seen.add(style_id)
            s_num, s_ilvl, based = self.styles[style_id]
            num_id = num_id if num_id is not None else s_num
            ilvl = ilvl if ilvl is not None else s_ilvl
            style_id = based
        return num_id, ilvl

    def label(self, ppr):
        """Метка нумерации абзаца («1.2.», «а)», «-») или None."""
        numpr = ppr.find(W + "numPr") if ppr is not None else None
        num_id, ilvl = _val(numpr, "numId"), _val(numpr, "ilvl")
        if num_id is None or ilvl is None:
            s_num, s_ilvl = self._from_style(_val(ppr, "pStyle"))
            num_id = num_id if num_id is not None else s_num
            ilvl = ilvl if ilvl is not None else s_ilvl
        if num_id in (None, "0") or num_id not in self.nums:
            return None
        ilvl = int(ilvl or 0)
        abs_id, overrides = self.nums[num_id]
        lvls = self.levels.get(abs_id)
        if not lvls or ilvl not in lvls:
            return None
        counters = self.counters.setdefault(abs_id, {})
        if num_id not in self.started and overrides:
            self.started.add(num_id)
            for lvl, start in overrides.items():
                counters[lvl] = start - 1
        start, fmt, _ = lvls[ilvl]
        counters[ilvl] = counters[ilvl] + 1 if ilvl in counters else start
        for deeper in [k for k in counters if k > ilvl]:
            del counters[deeper]
        if fmt == "bullet":
            return "-"
        if fmt == "none":
            return lvls[ilvl][2].strip() or None

        def repl(m):
            k = int(m.group(1)) - 1
            if k not in lvls:
                return ""
            value = counters.get(k, lvls[k][0])
            return format_counter(value, lvls[k][1])

        return re.sub(r"%(\d)", repl, lvls[ilvl][2]).strip() or None


# --- docx ------------------------------------------------------------------------------------------------------

def _para_text(p):
    parts = []
    for el in p.iter():
        if el.tag == W + "t":
            parts.append(el.text or "")
        elif el.tag == W + "tab":
            parts.append("\t")
        elif el.tag in (W + "br", W + "cr"):
            parts.append("\n")
    return "".join(parts)


def _render_para(p, numbering, stats):
    text = _para_text(p).strip()
    label = numbering.label(p.find(W + "pPr"))
    if label and text:
        stats["auto_numbered"] += 1
        return f"{label} {text}"
    return text


def _walk(container, numbering, stats, out):
    for el in container:
        if el.tag == W + "p":
            out.append(_render_para(el, numbering, stats))
        elif el.tag == W + "tbl":
            for tr in el.iter(W + "tr"):
                cells = []
                for tc in tr.findall(W + "tc"):
                    cell = []
                    _walk(tc, numbering, stats, cell)
                    cells.append(" ".join(c for c in cell if c))
                out.append(" | ".join(cells))
        elif el.tag in (W + "sdt", W + "sdtContent", W + "customXml", W + "smartTag"):
            _walk(el, numbering, stats, out)


def docx_to_text(data: bytes):
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise InputError("файл повреждён: не открывается как docx") from None
    names = set(z.namelist())
    if "word/document.xml" not in names:
        raise InputError("это zip-архив, но не docx (возможно, xlsx или pptx) — поддерживаются docx, pdf, rtf, txt")
    numbering = Numbering(z.read("word/numbering.xml") if "word/numbering.xml" in names else None,
                          z.read("word/styles.xml") if "word/styles.xml" in names else None)
    body = ET.fromstring(z.read("word/document.xml")).find(W + "body")
    stats = {"auto_numbered": 0}
    out = []
    if body is not None:
        _walk(body, numbering, stats, out)
    return "\n".join(out), stats


# --- pdf, rtf, txt ---------------------------------------------------------------------------------------------

def pdf_to_text(data: bytes):
    try:
        import pypdf
    except ImportError:
        raise InputError("для pdf нужен пакет pypdf — установите его в среде выполнения кода") from None
    try:
        reader = pypdf.PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            reader.decrypt("")
        pages = [(page.extract_text() or "") for page in reader.pages]
    except Exception as exc:  # noqa: BLE001
        raise InputError(f"pdf не читается: {exc}") from None
    text = "\n".join(p.strip("\n") for p in pages)
    if len(re.sub(r"\s", "", text)) < 20:
        raise NoTextError("в pdf нет текстового слоя (скан) — текст можно получить только через OCR")
    return text, {"pages": len(pages)}


_RTF_SKIP = {"fonttbl", "colortbl", "stylesheet", "info", "pict", "header", "footer", "listtable",
             "listoverridetable", "rsidtbl", "themedata", "colorschememapping", "latentstyles", "datastore"}


def rtf_to_text(data: bytes):
    raw = data.decode("latin-1")
    m = re.search(r"\\ansicpg(\d+)", raw)
    codepage = f"cp{m.group(1)}" if m else "cp1251"
    out, stack, skip, uc, pending = [], [], False, 1, bytearray()
    i, n = 0, len(raw)

    def flush():
        if pending:
            out.append(pending.decode(codepage, errors="replace"))
            pending.clear()

    while i < n:
        ch = raw[i]
        if ch == "{":
            stack.append((skip, uc))
            i += 1
            if raw.startswith("\\*", i):
                skip = True
            continue
        if ch == "}":
            skip, uc = stack.pop() if stack else (False, 1)
            i += 1
            continue
        if ch == "\\":
            m = re.match(r"\\([a-zA-Z]+)(-?\d+)? ?|\\'([0-9a-fA-F]{2})|\\(.)", raw[i:])
            if not m:
                i += 1
                continue
            i += m.end()
            word, arg, hexbyte, sym = m.group(1), m.group(2), m.group(3), m.group(4)
            if skip:
                continue
            if hexbyte:
                pending.append(int(hexbyte, 16))
                continue
            flush()
            if sym:
                out.append({"~": "\u00a0", "-": "", "_": "-"}.get(sym, sym if sym in "\\{}" else ""))
            elif word in _RTF_SKIP:
                skip = True
            elif word in ("par", "line", "row"):
                out.append("\n")
            elif word == "tab" or word == "cell":
                out.append("\t")
            elif word == "uc":
                uc = int(arg or 1)
            elif word == "u":
                code = int(arg)
                out.append(chr(code + 65536 if code < 0 else code))
                i += uc  # пропустить замещающий символ
            continue
        if ch in "\r\n":
            i += 1
            continue
        if not skip:
            flush()
            out.append(ch)
        i += 1
    flush()
    text = "".join(out)
    return "\n".join(line.strip() for line in text.split("\n")), {}


def decode_text(data: bytes) -> str:
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1251", errors="replace")


def extract(data: bytes, extension: str = None):
    """Текст и сведения (format, auto_numbered, chars, lines) из байтов тела версии."""
    ext = (extension or "").lower().lstrip(".")
    if data.startswith(b"\xd0\xcf\x11\xe0"):
        raise InputError("старый формат Word (.doc) не поддерживается — нужен docx (пересохранить в RX или Word)")
    if data.startswith(b"PK"):
        text, info = docx_to_text(data)
        info["format"] = "docx"
    elif data.startswith(b"%PDF") or ext == "pdf":
        text, info = pdf_to_text(data)
        info["format"] = "pdf"
    elif data.lstrip().startswith(b"{\\rtf") or ext == "rtf":
        text, info = rtf_to_text(data)
        info["format"] = "rtf"
    else:
        text, info = decode_text(data), {"format": "txt"}
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\n{3,}", "\n\n", text).strip("\n")
    if not text.strip():
        raise NoTextError("в файле нет текста")
    info.setdefault("auto_numbered", 0)
    info["chars"] = len(text)
    info["lines"] = text.count("\n") + 1
    return text, info


# --- ввод ------------------------------------------------------------------------------------------------------

def rewrite_url(url: str, base_url: str = None) -> str:
    """Заменить localhost в ссылке на адрес стенда (адрес — схема и хост из base_url, путь ссылки сохраняется)."""
    if not base_url:
        return url
    parts = urllib.parse.urlsplit(url)
    if (parts.hostname or "").lower() not in LOCAL_HOSTS:
        return url
    base = urllib.parse.urlsplit(base_url if "://" in base_url else "https://" + base_url)
    return urllib.parse.urlunsplit((base.scheme, base.netloc, parts.path, parts.query, parts.fragment))


def read_input(source: str, base_url: str = None):
    if source == "-":
        return sys.stdin.buffer.read(), None
    if re.match(r"https?://", source, re.I):
        url = rewrite_url(source, base_url)
        try:
            with urllib.request.urlopen(url, timeout=60) as resp:  # noqa: S310 — только http(s)
                data = resp.read(MAX_BYTES + 1)
        except Exception as exc:  # noqa: BLE001
            raise InputError(f"не удалось скачать файл ({exc}). Ссылка живёт несколько минут — запросите новую; "
                             f"если в ссылке localhost — укажите --base-url") from None
        if len(data) > MAX_BYTES:
            raise InputError("файл больше 50 МБ")
        return data, None
    p = Path(source)
    if not p.is_file():
        raise InputError(f"файл не найден: {source}")
    if p.stat().st_size > MAX_BYTES:
        raise InputError("файл больше 50 МБ")
    return p.read_bytes(), p.suffix


def _write(stream, s: str):
    try:
        stream.buffer.write(s.encode("utf-8"))
        stream.buffer.flush()
    except AttributeError:
        stream.write(s)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        _write(sys.stderr, f"Ошибка аргументов: {message}\n{self.format_usage()}")
        sys.exit(2)


def main(argv=None) -> int:
    parser = _Parser(description="Текст из тела версии документа RX (docx, pdf, rtf, txt) для скриптов навыков.")
    parser.add_argument("input", help="файл тела версии, ссылка на скачивание или «-» (stdin)")
    parser.add_argument("-o", "--output", help="записать текст в файл, в вывод — только сводка")
    parser.add_argument("--base-url", help="адрес стенда RX для замены localhost в ссылке")
    parser.add_argument("--debug", action="store_true", help="выводить трассировку при ошибке")
    args = parser.parse_args(argv)
    try:
        data, ext = read_input(args.input, args.base_url)
        text, info = extract(data, ext)
        if args.output:
            Path(args.output).write_text(text + "\n", encoding="utf-8")
            numbered = f", автонумерация восстановлена в абзацах: {info['auto_numbered']}" if info["format"] == "docx" else ""
            _write(sys.stdout, f"{info['format']}: {info['chars']} символов, {info['lines']} строк{numbered} → "
                               f"{args.output}\n")
        else:
            _write(sys.stdout, text + "\n")
        return 0
    except InputError as exc:
        _write(sys.stderr, f"Ошибка входных данных: {exc}\n")
        return 2
    except NoTextError as exc:
        _write(sys.stderr, f"Текста нет: {exc}\n")
        return 3
    except Exception as exc:  # noqa: BLE001
        if args.debug:
            traceback.print_exc()
        _write(sys.stderr, f"Непредвиденная ошибка: {exc}\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
