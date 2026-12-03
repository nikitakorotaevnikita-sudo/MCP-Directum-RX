"""Навык vks-deck: любая презентация в оформлении ВКС по JSON-спецификации."""

import json
import subprocess
import sys
from pathlib import Path

from pptx import Presentation

ROOT = Path(__file__).resolve().parents[2]
SKILLS = ROOT / "docs" / "usecases" / "skills"
SKILL = SKILLS / "vks-deck"
SCRIPT = SKILL / "scripts" / "render_template.py"


def run(spec, out):
    path = out.with_suffix(".json")
    path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([sys.executable, str(SCRIPT), str(path), str(out)], capture_output=True, timeout=180)
    return proc.returncode, proc.stdout.decode("utf-8"), proc.stderr.decode("utf-8")


def texts(prs):
    return [[sh.text_frame.text for sh in s.shapes if sh.has_text_frame] for s in prs.slides]


def test_example_deck_renders_all_slide_types(tmp_path):
    spec = json.loads((SKILL / "examples" / "discipline_deck.json").read_text(encoding="utf-8"))
    out = tmp_path / "deck.pptx"
    code, stdout, stderr = run(spec, out)
    assert code == 0, stderr
    prs = Presentation(str(out))
    assert len(prs.slides) == 1 + len(spec["slides"])  # титул + слайды
    all_text = texts(prs)
    assert any("Исполнительская дисциплина" in t for t in all_text[0])
    assert any("ИСПОЛНИТЕЛЬСКАЯ ДИСЦИПЛИНА" in t for t in all_text[1])  # своя шапка вместо «ПОКАЗАТЕЛИ…»
    assert any("91,4 %" in t for t in all_text[1])  # metrics
    assert any("Переносы сроков" in t for t in all_text[2])  # bullets
    tables = [sh.table for s in prs.slides for sh in s.shapes if sh.has_table]
    assert len(tables) == 1 and tables[0].cell(1, 0).text == "Отдел цифровых сервисов"
    assert any("Опрос проводится" in t for t in all_text[5])  # nodata


def test_default_header_and_per_slide_header(tmp_path):
    spec = {"title": "T", "slides": [{"type": "bullets", "block": "Б", "title": "x", "items": ["a"]},
                                     {"type": "bullets", "block": "Б", "title": "y", "items": ["b"], "header": "Свой"}]}
    out = tmp_path / "d.pptx"
    assert run(spec, out)[0] == 0
    all_text = texts(Presentation(str(out)))
    assert any("ПОКАЗАТЕЛИ ОПЕРАТИВНОГО РЕЙТИНГА" in t for t in all_text[1])
    assert any("СВОЙ" in t for t in all_text[2])


def test_spec_errors(tmp_path):
    out = tmp_path / "d.pptx"
    for spec, message in [({"title": "x"}, "slides"),
                          ({"slides": [{"type": "chart"}]}, "неизвестный type"),
                          ({"slides": [{"type": "bullets", "items": [str(i) for i in range(9)]}]}, "больше 8"),
                          ({"slides": [{"type": "metrics", "items": []}]}, "нет items"),
                          ({"slides": [{"type": "table", "rows": []}]}, "columns")]:
        code, _, err = run(spec, out)
        assert code == 2 and message in err, (spec, err)


def test_renderer_is_shared_with_oiv_deck():
    oiv = SKILLS / "oiv-digital-deck" / "scripts" / "render_template.py"
    assert oiv.read_text(encoding="utf-8") == SCRIPT.read_text(encoding="utf-8"), \
        "скопируйте vks-deck/scripts/render_template.py в oiv-digital-deck/scripts"
    assert (SKILLS / "oiv-digital-deck" / "assets" / "template.pptx").read_bytes() == \
        (SKILL / "assets" / "template.pptx").read_bytes()
