"""Тесты адаптера rx_body_text.py: тело версии документа из Sungero MCP (docx, pdf, rtf, txt) → простой текст
для скриптов навыков pa-*. Данные синтетические."""

import importlib.util
import io
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SKILLS = ROOT / "docs" / "usecases" / "skills"
COPIES = [SKILLS / name / "scripts" / "rx_body_text.py"
          for name in ("pa-normcontrol-test-mcp", "pa-legal-basis-test-mcp", "pa-anticorruption-test-mcp", "pa-compare-test-mcp")]
SCRIPT = COPIES[0]

_spec = importlib.util.spec_from_file_location("rx_body_text", SCRIPT)
mod = importlib.util.module_from_spec(_spec)
sys.modules["rx_body_text"] = mod
_spec.loader.exec_module(mod)

_cs_spec = importlib.util.spec_from_file_location("check_structure_for_body", SKILLS / "pa-normcontrol-test-mcp" / "scripts" / "check_structure.py")
check_structure = importlib.util.module_from_spec(_cs_spec)
sys.modules["check_structure_for_body"] = check_structure
_cs_spec.loader.exec_module(check_structure)

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def run_cli(*args, stdin=None):
    proc = subprocess.run([sys.executable, str(SCRIPT), *args], input=stdin, capture_output=True, timeout=120)
    return proc.returncode, proc.stdout.decode("utf-8"), proc.stderr.decode("utf-8")


# --- построение синтетического docx ---------------------------------------------------------------------------

def para(text, num_id=None, ilvl=0, style=None, deleted=None):
    ppr = ""
    if style or num_id is not None:
        inner = f'<w:pStyle w:val="{style}"/>' if style else ""
        if num_id is not None:
            inner += f'<w:numPr><w:ilvl w:val="{ilvl}"/><w:numId w:val="{num_id}"/></w:numPr>'
        ppr = f"<w:pPr>{inner}</w:pPr>"
    runs = f'<w:r><w:t xml:space="preserve">{text}</w:t></w:r>' if text else ""
    if deleted:
        runs += f"<w:del><w:r><w:delText>{deleted}</w:delText></w:r></w:del>"
    return f"<w:p>{ppr}{runs}</w:p>"


def table(rows):
    body = "".join("<w:tr>" + "".join(f"<w:tc>{para(c)}</w:tc>" for c in row) + "</w:tr>" for row in rows)
    return f"<w:tbl>{body}</w:tbl>"


NUMBERING = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:numbering xmlns:w="{W}">
  <w:abstractNum w:abstractNumId="0">
    <w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="decimal"/><w:lvlText w:val="%1."/></w:lvl>
    <w:lvl w:ilvl="1"><w:start w:val="1"/><w:numFmt w:val="decimal"/><w:lvlText w:val="%1.%2."/></w:lvl>
    <w:lvl w:ilvl="2"><w:start w:val="1"/><w:numFmt w:val="russianLower"/><w:lvlText w:val="%3)"/></w:lvl>
  </w:abstractNum>
  <w:abstractNum w:abstractNumId="1">
    <w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="bullet"/><w:lvlText w:val="•"/></w:lvl>
  </w:abstractNum>
  <w:abstractNum w:abstractNumId="2">
    <w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="upperRoman"/><w:lvlText w:val="%1."/></w:lvl>
  </w:abstractNum>
  <w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>
  <w:num w:numId="2"><w:abstractNumId w:val="1"/></w:num>
  <w:num w:numId="3"><w:abstractNumId w:val="0"/>
    <w:lvlOverride w:ilvl="0"><w:startOverride w:val="1"/></w:lvlOverride></w:num>
  <w:num w:numId="4"><w:abstractNumId w:val="2"/></w:num>
</w:numbering>"""

STYLES = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="{W}">
  <w:style w:type="paragraph" w:styleId="Punkt"><w:pPr><w:numPr><w:numId w:val="1"/></w:numPr></w:pPr></w:style>
  <w:style w:type="paragraph" w:styleId="PunktChild"><w:basedOn w:val="Punkt"/></w:style>
</w:styles>"""


def make_docx(body_xml, numbering=NUMBERING, styles=STYLES):
    document = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                f'<w:document xmlns:w="{W}"><w:body>{body_xml}<w:sectPr/></w:body></w:document>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", document)
        if numbering:
            z.writestr("word/numbering.xml", numbering)
        if styles:
            z.writestr("word/styles.xml", styles)
    return buf.getvalue()


ENTRY = "Настоящее постановление вступает в силу со дня его официального опубликования."


def project_docx():
    return make_docx("".join([
        para("ПОСТАНОВЛЕНИЕ"),
        para("Об утверждении порядка"),
        para("Утвердить прилагаемый порядок.", num_id=1, ilvl=0),
        para("Установить срок до 01.03.2027.", num_id=1, ilvl=1),
        para("Определить ответственных:", num_id=1, ilvl=1),
        para("отдел правовой работы;", num_id=1, ilvl=2),
        para("отдел кадров.", num_id=1, ilvl=2),
        para("Контроль возложить на заместителя.", num_id=1, ilvl=0, deleted="СТАРЫЙ ТЕКСТ"),
        para("маркированный пункт", num_id=2),
        para(""),
        table([["Показатель", "Значение"], ["Срок", "30 дней"]]),
        para(ENTRY, style="PunktChild"),
    ]))


def test_docx_auto_numbering_restored():
    text, info = mod.extract(project_docx())
    lines = text.splitlines()
    assert info["format"] == "docx"
    assert "1. Утвердить прилагаемый порядок." in lines
    assert "1.1. Установить срок до 01.03.2027." in lines
    assert "1.2. Определить ответственных:" in lines
    assert "а) отдел правовой работы;" in lines
    assert "б) отдел кадров." in lines
    assert "2. Контроль возложить на заместителя." in lines
    assert "- маркированный пункт" in lines
    assert "Показатель | Значение" in lines and "Срок | 30 дней" in lines
    assert f"3. {ENTRY}" in lines  # нумерация из стиля (через basedOn) продолжает список
    assert "СТАРЫЙ ТЕКСТ" not in text  # удалённый в режиме исправлений текст не попадает
    assert info["auto_numbered"] == 8


def test_docx_output_is_consumable_by_check_structure():
    text, _ = mod.extract(project_docx())
    res = check_structure.check(text)
    numbers = [p["number"] for p in res["structure"]["points"]]
    assert numbers[:6] == ["1", "1.1", "1.2", "а)", "б)", "2"]
    assert not [i for i in res["issues"] if i["type"] in ("numbering_gap", "numbering_duplicate", "no_entry_into_force")]


def test_docx_start_override_and_roman():
    body = "".join([
        para("Первый.", num_id=1), para("Второй.", num_id=1),
        para("Заново.", num_id=3),
        para("Раздел", num_id=4), para("Раздел", num_id=4),
    ])
    lines = mod.extract(make_docx(body))[0].splitlines()
    assert lines == ["1. Первый.", "2. Второй.", "1. Заново.", "I. Раздел", "II. Раздел"]


def test_docx_without_numbering_part():
    text, info = mod.extract(make_docx(para("Просто текст.", num_id=1), numbering=None, styles=None))
    assert text.strip() == "Просто текст."
    assert info["auto_numbered"] == 0


def test_format_counter_variants():
    assert mod.format_counter(28, "russianLower") == "я"
    assert mod.format_counter(29, "russianLower") == "аа"
    assert mod.format_counter(3, "lowerLetter") == "c"
    assert mod.format_counter(14, "lowerRoman") == "xiv"
    assert mod.format_counter(5, "decimalZero") == "05"
    assert mod.format_counter(7, "unknownFormat") == "7"


# --- прочие форматы ------------------------------------------------------------------------------------------

def test_rtf_cp1251_and_unicode():
    rtf = (rb"{\rtf1\ansi\ansicpg1251{\fonttbl{\f0 Times;}}{\*\generator X;}"
           rb"\f0 1. \'cf\'f0\'ee\'e5\'ea\'f2\par 2. \u1058?\u1077?\u1082?\u1089?\u1090?\par}")
    text, info = mod.extract(rtf)
    assert info["format"] == "rtf"
    assert text.splitlines()[:2] == ["1. Проект", "2. Текст"]
    assert "Times" not in text and "generator" not in text


def test_plain_text_utf8_and_cp1251():
    assert mod.extract("1. Пункт.\r\n2. Ещё.".encode("utf-8"))[0] == "1. Пункт.\n2. Ещё."
    assert mod.extract("1. Пункт.".encode("cp1251"))[0] == "1. Пункт."


def test_old_doc_and_xlsx_rejected():
    with pytest.raises(mod.InputError, match="doc"):
        mod.extract(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 100)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/workbook.xml", "<x/>")
    with pytest.raises(mod.InputError, match="docx"):
        mod.extract(buf.getvalue())


def test_empty_input_is_no_text():
    with pytest.raises(mod.NoTextError):
        mod.extract(b"   \n ")


def test_pdf_text_and_scan():
    pypdf = pytest.importorskip("pypdf")
    pytest.importorskip("reportlab")
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen import canvas

    pdfmetrics.registerFont(TTFont("DejaVuBody", str(SKILLS / "pdf-report" / "fonts" / "DejaVuSans.ttf")))
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4, invariant=1)
    c.setFont("DejaVuBody", 12)
    c.drawString(72, 800, "1. Утвердить порядок.")
    c.drawString(72, 780, "2. Контроль оставляю за собой.")
    c.showPage()
    c.save()
    text, info = mod.extract(buf.getvalue())
    assert info["format"] == "pdf" and "1. Утвердить порядок." in text

    writer = pypdf.PdfWriter()
    writer.add_blank_page(width=595, height=842)
    scan = io.BytesIO()
    writer.write(scan)
    with pytest.raises(mod.NoTextError, match="OCR"):
        mod.extract(scan.getvalue())


# --- ссылки и CLI ----------------------------------------------------------------------------------------------

def test_rewrite_localhost_url():
    url = "http://localhost/Storage/public/read?token=abc"
    assert mod.rewrite_url(url, "https://rx.example.org") == "https://rx.example.org/Storage/public/read?token=abc"
    assert mod.rewrite_url(url, "https://rx.example.org/Client/") == "https://rx.example.org/Storage/public/read?token=abc"
    assert mod.rewrite_url("http://127.0.0.1:8080/Storage/x", "http://rx.test") == "http://rx.test/Storage/x"
    assert mod.rewrite_url("https://rx.real/Storage/x", "http://rx.test") == "https://rx.real/Storage/x"
    assert mod.rewrite_url(url, None) == url


def test_cli_writes_file_and_prints_short_summary(tmp_path):
    src = tmp_path / "body.docx"
    src.write_bytes(project_docx())
    out = tmp_path / "project.txt"
    code, stdout, stderr = run_cli(str(src), "-o", str(out))
    assert code == 0, stderr
    assert "docx" in stdout and "автонумерация" in stdout
    assert "Утвердить" not in stdout  # текст не выводится в контекст
    assert "1. Утвердить прилагаемый порядок." in out.read_text(encoding="utf-8")


def test_cli_stdout_and_exit_codes(tmp_path):
    code, stdout, _ = run_cli("-", stdin="1. Пункт.".encode("utf-8"))
    assert code == 0 and stdout.strip() == "1. Пункт."
    code, _, stderr = run_cli(str(tmp_path / "missing.docx"))
    assert code == 2 and "не найден" in stderr
    blank = tmp_path / "blank.txt"
    blank.write_bytes(b"  ")
    code, _, stderr = run_cli(str(blank))
    assert code == 3


def test_copies_in_all_skills_are_identical():
    first = COPIES[0].read_bytes()
    for copy in COPIES[1:]:
        assert copy.read_bytes() == first, f"{copy} отличается от {COPIES[0]}"
