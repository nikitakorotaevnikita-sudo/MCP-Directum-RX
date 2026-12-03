"""Отрисовка презентации в оформлении ВКС Удмуртской Республики (шаблон — assets/template.pptx навыка).

Вход — JSON-спецификация колоды:
  title, subtitle, source_note — титульный слайд (тёмно-синий фон, герб);
  header — верхняя строка шапки слайдов (по умолчанию «ПОКАЗАТЕЛИ ОПЕРАТИВНОГО РЕЙТИНГА», можно своё);
  slides — список слайдов:
    section  — раздел: {"type": "section", "title"};
    table    — таблица: {"type": "table", "block", "title", "target", "columns", "rows", "decimals", "change_col",
               "score_col", "thresholds", "note"}; больше 15 строк — две таблицы рядом, больше 30 — несколько слайдов;
    bullets  — тезисы: {"type": "bullets", "block", "title", "items": ["…", …] (до 8), "note"};
    metrics  — ключевые цифры: {"type": "metrics", "block", "title", "items": [{"label", "value", "hint"}] (до 6), "note"};
    nodata   — нет данных: {"type": "nodata", "block", "title", "note"}.
  У любого слайда, кроме section, можно задать свой header.
Берутся три слайда шаблона: 1 — титул, 2 — раздел, 3 — слайд с шапкой, линиями и «Целевым показателем». Шрифты
RF Rufo / RF Rufo Black, тонкие чёрные границы таблиц, заливка ячейки score_col по уровню (зелёный / жёлтый /
красный), динамика (change_col) — зелёным или красным текстом.

Запуск: python render_template.py deck.json out.pptx [--template путь.pptx]
Коды выхода: 0 — успех, 2 — ошибка спецификации или шаблона, 1 — непредвиденная ошибка.
"""

import copy
import json
import sys
from pathlib import Path

from lxml import etree
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Pt

TEMPLATE = Path(__file__).resolve().parents[1] / "assets" / "template.pptx"
FONT, FONT_BOLD = "RF Rufo", "RF Rufo Black"
TIER = {"good": RGBColor(0x63, 0xBE, 0x7B), "mid": RGBColor(0xF9, 0xEA, 0x84), "bad": RGBColor(0xFF, 0x50, 0x50)}
UP, DOWN, BLACK, GREY = RGBColor(0x63, 0xBE, 0x7B), RGBColor(0xFF, 0x00, 0x00), RGBColor(0, 0, 0), RGBColor(0x59, 0x59, 0x59)
ROWS_PER_TABLE = 15
AREA_X, AREA_Y, AREA_W, AREA_BOTTOM = 335360, 1700000, 11520000, 6560000
DECK: dict = {}  # настройки текущей колоды (header)
SHAPE_TAGS = {qn("p:sp"), qn("p:pic"), qn("p:graphicFrame"), qn("p:cxnSp"), qn("p:grpSp")}


class SpecError(ValueError):
    pass


# ---------- клонирование слайдов шаблона ----------

def clone_slide(prs, src):
    new = prs.slides.add_slide(src.slide_layout)
    tree = new.shapes._spTree
    for el in list(tree):
        if el.tag in SHAPE_TAGS:
            tree.remove(el)
    rid_map = {}
    for rid, rel in src.part.rels.items():
        if rel.reltype.endswith("/image"):
            rid_map[rid] = new.part.relate_to(rel.target_part, rel.reltype)
    def remap(el):
        copied = copy.deepcopy(el)
        for node in copied.iter():
            for attr in (qn("r:embed"), qn("r:link"), qn("r:id")):
                if node.get(attr) in rid_map:
                    node.set(attr, rid_map[node.get(attr)])
        return copied

    for el in src.shapes._spTree:
        if el.tag in SHAPE_TAGS:
            tree.append(remap(el))
    # фон слайда (картинка или заливка) — у титула и разделов он задан на самом слайде
    src_bg = src._element.cSld.find(qn("p:bg"))
    if src_bg is not None:
        cSld = new._element.cSld
        old = cSld.find(qn("p:bg"))
        if old is not None:
            cSld.remove(old)
        cSld.insert(0, remap(src_bg))
    return new


def drop_slides(prs, count):
    ids = prs.slides._sldIdLst
    for sld in list(ids)[:count]:
        prs.part.drop_rel(sld.get(qn("r:id")))
        ids.remove(sld)


def shape(slide, name, contains=None):
    for sh in slide.shapes:
        if sh.name == name and (contains is None or (sh.has_text_frame and contains in sh.text_frame.text)):
            return sh
    return None


def remove(sh):
    if sh is not None:
        sh._element.getparent().remove(sh._element)


def set_text(sh, text):
    """Заменить текст, сохранив оформление первого run."""
    tf = sh.text_frame
    para = tf.paragraphs[0]
    runs = para.runs
    proto = copy.deepcopy(runs[0]._r) if runs else None
    for p in tf.paragraphs[1:]:
        p._p.getparent().remove(p._p)
    for child in list(para._p):
        if child.tag in (qn("a:r"), qn("a:br"), qn("a:fld")):
            para._p.remove(child)
    end = para._p.find(qn("a:endParaRPr"))

    def put(el):
        if end is not None:
            end.addprevious(el)
        else:
            para._p.append(el)

    for i, line in enumerate(str(text).split("\n")):
        if i:
            put(etree.Element(qn("a:br")))
        if proto is not None:
            r = copy.deepcopy(proto)
            r.find(qn("a:t")).text = line
            put(r)
        else:
            r = etree.Element(qn("a:r"))
            etree.SubElement(r, qn("a:t")).text = line
            put(r)


# ---------- слайды ----------

def title_slide(prs, base, spec):
    s = clone_slide(prs, base)
    box = shape(s, "TextBox 5")
    if box is not None:
        set_text(box, spec.get("title", ""))
        p = box.text_frame.add_paragraph()
        p.alignment = PP_ALIGN.CENTER
        run = p.add_run()
        run.text = spec.get("subtitle", "")
        run.font.size, run.font.name, run.font.color.rgb = Pt(24), FONT, RGBColor(0xFF, 0xFF, 0xFF)
    note(s, spec.get("source_note"), RGBColor(0xBF, 0xBF, 0xBF))


def section_slide(prs, base, title):
    s = clone_slide(prs, base)
    box = shape(s, "TextBox 9")
    if box is not None:
        set_text(box, title)


def indicator_slide(prs, base, item):
    s = clone_slide(prs, base)
    remove(shape(s, "Таблица 5"))
    remove(shape(s, "Rectangle 3"))
    head = shape(s, "Заголовок 1", "ПОКАЗАТЕЛИ")
    if head is not None:
        runs = [r for p in head.text_frame.paragraphs for r in p.runs]
        if runs:
            runs[-1].text = (item.get("block") or "").upper()
            header = item.get("header") or DECK.get("header")
            if header:
                runs[0].text = str(header).upper()
    for sh in list(s.shapes):  # пустой заголовок-заполнитель шаблона
        if sh.name == "Заголовок 1" and sh.has_text_frame and not sh.text_frame.text.strip():
            remove(sh)
    sub = shape(s, "TextBox 3")
    if sub is not None:
        set_text(sub, item.get("title", ""))
        sub.width = Emu(8600000)
        sub.text_frame.word_wrap = True
        for r in sub.text_frame.paragraphs[0].runs:
            r.font.size = Pt(18 if len(item.get("title", "")) < 70 else 14)
    target = shape(s, "TextBox 12")
    if target is not None:
        if item.get("target"):
            set_text(target, item["target"])
        else:
            remove(target)
    return s


def note(slide, text, color=GREY):
    if not text:
        return
    box = slide.shapes.add_textbox(Emu(387875), Emu(6672000), Emu(11385134), Emu(180000))
    tf = box.text_frame
    tf.word_wrap = True
    tf.margin_top = tf.margin_bottom = 0
    run = tf.paragraphs[0].add_run()
    run.text = text
    run.font.size, run.font.name, run.font.color.rgb = Pt(7), FONT, color


SHORT = [("Удмуртской Республики", "УР"), ("Удмуртской Республике", "УР"), ("при Правительстве УР", "при Пр-ве УР"),
         ("Министерство", "Мин-во"), ("Государственный комитет", "Госкомитет"), ("Главное управление", "ГУ"),
         ("Комитет по делам", "Комитет по"), ("муниципального образования", "МО"), ("Муниципальное образование", "МО")]


def _short(text):
    """Типовые сокращения названий органов — как в ноябрьской презентации («Минимущество УР»)."""
    if not isinstance(text, str) or len(text) < 30:
        return text
    for full, short in SHORT:
        text = text.replace(full, short)
    return text


def _fmt(value, decimals, is_change):
    if value is None or value == "":
        return "—"
    if isinstance(value, bool):
        return "да" if value else "нет"
    if isinstance(value, (int, float)):
        if is_change and abs(value) < 1e-9:
            return "—"
        text = f"{value:.{decimals}f}" if decimals is not None else (f"{value:g}" if isinstance(value, float) else str(value))
        text = text.replace(".", ",")
        return "+" + text if is_change and value > 0 else text
    return str(value)


def _tier(value, thresholds):
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    for limit, level in thresholds or []:
        if value >= limit:
            return level
    return None


def _cell(cell, text, size, bold, color, align, fill=None):
    cell.margin_left = cell.margin_right = Emu(36000)
    cell.margin_top = cell.margin_bottom = Emu(12000)
    cell.vertical_anchor = MSO_ANCHOR.MIDDLE
    if fill is not None:
        cell.fill.solid()
        cell.fill.fore_color.rgb = fill
    else:
        cell.fill.background()
    para = cell.text_frame.paragraphs[0]
    para.alignment = align
    cell.text_frame.word_wrap = True
    run = para.add_run()
    run.text = text
    run.font.size, run.font.bold, run.font.color.rgb = Pt(size), False, color
    run.font.name = FONT_BOLD if bold else FONT
    tcPr = cell._tc.get_or_add_tcPr()
    for tag in ("a:lnL", "a:lnR", "a:lnT", "a:lnB"):
        ln = etree.SubElement(tcPr, qn(tag), w="6350")
        solid = etree.SubElement(ln, qn("a:solidFill"))
        etree.SubElement(solid, qn("a:srgbClr"), val="000000")
    # заливка должна идти после границ — переносим её в конец
    for fill_el in tcPr.findall(qn("a:solidFill")) + tcPr.findall(qn("a:noFill")):
        tcPr.remove(fill_el)
        tcPr.append(fill_el)


def add_table(slide, item, rows, x, y, w, size):
    columns = item["columns"]
    decimals = item.get("decimals") or [None] * len(columns)
    change_col, score_col = item.get("change_col"), item.get("score_col")
    thresholds = item.get("thresholds")
    first = _first_width(w, len(columns))
    heights = _row_heights(rows, first, size)
    head_h = int(Pt(size) * 3.2)
    height = head_h + sum(heights)
    gf = slide.shapes.add_table(len(rows) + 1, len(columns), Emu(x), Emu(y), Emu(w), Emu(height))
    tbl = gf.table
    tblPr = gf._element.graphic.graphicData.tbl.tblPr
    for attr in ("firstRow", "bandRow"):
        tblPr.set(attr, "0")
    style = tblPr.find(qn("a:tableStyleId"))
    if style is not None:
        tblPr.remove(style)
    tbl.columns[0].width = Emu(first)
    for i in range(1, len(columns)):
        tbl.columns[i].width = Emu(int((w - first) / (len(columns) - 1)))
    for c, name in enumerate(columns):
        _cell(tbl.cell(0, c), str(name), size - 2, False, BLACK, PP_ALIGN.CENTER)
    tbl.rows[0].height = Emu(head_h)
    for r, row in enumerate(rows, start=1):
        level = _tier(row[score_col], thresholds) if score_col is not None and score_col < len(row) else None
        for c in range(len(columns)):
            value = row[c] if c < len(row) else None
            color = BLACK
            if c == change_col and isinstance(value, (int, float)) and abs(value) > 1e-9:
                color = UP if value > 0 else DOWN
            fill = TIER.get(level) if c == score_col and level else None
            _cell(tbl.cell(r, c), _fmt(value, decimals[c] if c < len(decimals) else None, c == change_col), size,
                  c not in (0, change_col), color, PP_ALIGN.LEFT if c == 0 else PP_ALIGN.CENTER, fill)
        tbl.rows[r].height = Emu(heights[r - 1])


def table_slides(prs, base, item):
    if not item.get("columns"):
        raise SpecError(f"слайд «{item.get('title')}»: нет columns")
    rows = [[_short(r[0])] + list(r[1:]) if r else r for r in item.get("rows") or []]
    per_slide = ROWS_PER_TABLE * 2
    chunks = [rows[i:i + per_slide] for i in range(0, len(rows), per_slide)] or [[]]
    ncols = len(item["columns"])
    for chunk in chunks:
        s = indicator_slide(prs, base, item)
        if not chunk:
            nodata_box(s, "Нет строк за период")
        elif len(chunk) > ROWS_PER_TABLE:
            half = (len(chunk) + 1) // 2
            w = (AREA_W - 200000) // 2
            start = 12 if ncols <= 5 else 10
            size = min(fit_size(chunk[:half], w, ncols, start), fit_size(chunk[half:], w, ncols, start))
            add_table(s, item, chunk[:half], AREA_X, AREA_Y, w, size)
            add_table(s, item, chunk[half:], AREA_X + w + 200000, AREA_Y, w, size)
        else:
            w = AREA_W if ncols > 4 else 9500000
            size = fit_size(chunk, w, ncols, 16 if ncols <= 5 or len(chunk) <= 8 else 13 if ncols <= 6 else 11)
            add_table(s, item, chunk, AREA_X, AREA_Y, w, size)
        note(s, item.get("note"))


def _first_width(w, ncols):
    return int(w * (0.36 if ncols <= 5 else 0.26))


def _lines(text, width, size):
    """Сколько строк займёт текст в колонке шириной width (EMU) при кегле size — грубая оценка."""
    per_line = max(4, int((width - 72000) / (Pt(size) * 0.36)))
    return max(1, -(-len(str(text or "")) // per_line))


def _row_heights(rows, width, size):
    return [int(Pt(size) * (1.25 * _lines(r[0] if r else "", width, size) + 0.75)) for r in rows]


def fit_size(rows, w, ncols, start):
    """Наибольший кегль (не больше start), при котором шапка и строки помещаются в область таблицы."""
    size = start
    while size > 7:
        total = int(Pt(size) * 3.2) + sum(_row_heights(rows, _first_width(w, ncols), size))
        if total <= AREA_BOTTOM - AREA_Y:
            break
        size -= 1
    return size


def nodata_box(slide, text):
    box = slide.shapes.add_textbox(Emu(1500000), Emu(2700000), Emu(9200000), Emu(1500000))
    tf = box.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    para = tf.paragraphs[0]
    para.alignment = PP_ALIGN.CENTER
    run = para.add_run()
    run.text = text
    run.font.size, run.font.name, run.font.color.rgb = Pt(20), FONT, GREY


def bullets_slide(prs, base, item):
    items = [str(x) for x in item.get("items") or [] if str(x).strip()]
    if not items:
        raise SpecError(f"слайд «{item.get('title')}»: нет items")
    if len(items) > 8:
        raise SpecError(f"слайд «{item.get('title')}»: больше 8 тезисов — разбейте на два слайда")
    s = indicator_slide(prs, base, item)
    box = s.shapes.add_textbox(Emu(AREA_X + 150000), Emu(AREA_Y), Emu(AREA_W - 300000), Emu(AREA_BOTTOM - AREA_Y))
    tf = box.text_frame
    tf.word_wrap = True
    size = 22 if len(items) <= 4 and sum(map(len, items)) < 400 else 18 if sum(map(len, items)) < 900 else 15
    for i, text in enumerate(items):
        para = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        para.space_after = Pt(size * 0.6)
        marker = para.add_run()
        marker.text = "■  "
        marker.font.size, marker.font.name, marker.font.color.rgb = Pt(size - 6), FONT, RGBColor(0xC0, 0x00, 0x00)
        run = para.add_run()
        run.text = text
        run.font.size, run.font.name, run.font.color.rgb = Pt(size), FONT, BLACK
    note(s, item.get("note"))


def metrics_slide(prs, base, item):
    items = [x for x in item.get("items") or [] if isinstance(x, dict) and str(x.get("value", "")).strip()]
    if not items:
        raise SpecError(f"слайд «{item.get('title')}»: нет items с value")
    if len(items) > 6:
        raise SpecError(f"слайд «{item.get('title')}»: больше 6 цифр — разбейте на два слайда")
    s = indicator_slide(prs, base, item)
    cols = 3 if len(items) > 4 else len(items) if len(items) <= 3 else 2
    rows = -(-len(items) // cols)
    gap = 250000
    w = (AREA_W - gap * (cols - 1)) // cols
    h = min(2100000, (AREA_BOTTOM - AREA_Y - gap * (rows - 1)) // rows)
    for i, m in enumerate(items):
        x = AREA_X + (i % cols) * (w + gap)
        y = AREA_Y + (i // cols) * (h + gap)
        card = s.shapes.add_shape(1, Emu(x), Emu(y), Emu(w), Emu(h))
        card.fill.solid()
        card.fill.fore_color.rgb = RGBColor(0xF2, 0xF4, 0xF8)
        card.line.color.rgb = RGBColor(0x1F, 0x3A, 0x68)
        tf = card.text_frame
        tf.word_wrap = True
        tf.vertical_anchor = MSO_ANCHOR.MIDDLE
        lines = [(str(m["value"]), 40 if len(str(m["value"])) <= 8 else 28, FONT_BOLD, RGBColor(0xC0, 0x00, 0x00)),
                 (str(m.get("label") or ""), 16, FONT, BLACK), (str(m.get("hint") or ""), 12, FONT, GREY)]
        first = True
        for text, size, font, color in lines:
            if not text:
                continue
            para = tf.paragraphs[0] if first else tf.add_paragraph()
            first = False
            para.alignment = PP_ALIGN.CENTER
            run = para.add_run()
            run.text = text
            run.font.size, run.font.name, run.font.color.rgb = Pt(size), font, color
    note(s, item.get("note"))


def build(spec, out, template=TEMPLATE):
    if not isinstance(spec, dict) or not isinstance(spec.get("slides"), list):
        raise SpecError("нужен объект с полем slides (список)")
    prs = Presentation(str(template))
    original = len(prs.slides)
    if original < 3:
        raise SpecError("в шаблоне меньше трёх слайдов")
    base_title, base_section, base_indicator = prs.slides[0], prs.slides[1], prs.slides[2]
    DECK.clear()
    DECK.update(header=spec.get("header"))
    title_slide(prs, base_title, spec)
    for item in spec["slides"]:
        kind = item.get("type")
        if kind == "section":
            section_slide(prs, base_section, item.get("title", ""))
        elif kind == "table":
            table_slides(prs, base_indicator, item)
        elif kind == "bullets":
            bullets_slide(prs, base_indicator, item)
        elif kind == "metrics":
            metrics_slide(prs, base_indicator, item)
        elif kind == "nodata":
            s = indicator_slide(prs, base_indicator, item)
            nodata_box(s, item.get("note") or "Нет исходных данных")
        else:
            raise SpecError(f"неизвестный type «{kind}» (есть: section, table, bullets, metrics, nodata)")
    drop_slides(prs, original)
    prs.save(out)


def _write(stream, text):
    stream.buffer.write(text.encode("utf-8"))
    stream.flush()


def main(argv):
    args = list(argv[1:])
    template = TEMPLATE
    if "--template" in args:
        i = args.index("--template")
        template = Path(args[i + 1])
        del args[i:i + 2]
    if len(args) != 2:
        _write(sys.stderr, "Запуск: python render_template.py deck.json out.pptx [--template шаблон.pptx]\n")
        return 2
    try:
        with open(args[0], encoding="utf-8") as f:
            spec = json.load(f)
        if not template.is_file():
            raise SpecError(f"нет шаблона: {template}")
        build(spec, args[1], template)
        _write(sys.stdout, args[1] + "\n")
        return 0
    except (SpecError, json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
        _write(sys.stderr, f"Ошибка спецификации: {exc}\n")
        return 2
    except Exception as exc:  # noqa: BLE001
        _write(sys.stderr, f"Непредвиденная ошибка: {exc}\n")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
