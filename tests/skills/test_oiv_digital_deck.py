"""Навык oiv-digital-deck: презентация «Цифровая зрелость ОИВ» по шаблону ВКС из ответов get_datalens_dashboard."""

import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from pptx import Presentation

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "docs" / "usecases" / "skills" / "oiv-digital-deck"
SCRIPT = SKILL / "scripts" / "build_deck.py"
EXAMPLES = SKILL / "examples"


def load():
    sys.path.insert(0, str(SCRIPT.parent))
    spec = importlib.util.spec_from_file_location("build_deck", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["build_deck"] = module
    spec.loader.exec_module(module)
    return module


deck = load()


def run(*args):
    proc = subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, timeout=180)
    return proc.returncode, proc.stdout.decode("utf-8"), proc.stderr.decode("utf-8")


FILES = {"Сентябрь 2026": "2026-09.json", "Август 2026": "2026-08.json", "Декабрь 2025": "2025-12.json"}


def copy(tmp_path, *periods):
    data = tmp_path / "data"
    data.mkdir()
    for p in periods:
        shutil.copy(EXAMPLES / FILES[p], data / FILES[p])
    return data


def test_periods():
    assert deck.required("Сентябрь 2026") == ("Сентябрь 2026", "Декабрь 2025", ["Август 2026", "Июль 2026"])
    assert deck.previous(1, 2026, 2) == ["Декабрь 2025", "Ноябрь 2025"]
    with pytest.raises(deck.InputError):
        deck.parse_period("09.2026")


def test_need_data_first_then_fallback_month(tmp_path):
    data = copy(tmp_path)
    code, out, _ = run("--quarter", "3", "--year", "2026", "--data", str(data))
    first = json.loads(out)
    assert code == 0 and first["status"] == "need_data"
    assert first["periods"] == ["Сентябрь 2026", "Декабрь 2025"]
    assert first["save_as"] == ["2026-09.json", "2025-12.json"]
    assert 'filters={"Период": "Сентябрь 2026"}' in first["calls"][0]

    for name in first["save_as"]:
        shutil.copy(EXAMPLES / name, data / name)
    code, out, _ = run("--quarter", "3", "--year", "2026", "--data", str(data))
    # за сентябрь платёжный сервис пуст — скрипт просит август
    assert json.loads(out)["periods"] == ["Август 2026"]


def test_build_q3(tmp_path):
    data = copy(tmp_path, "Сентябрь 2026", "Декабрь 2025", "Август 2026")
    out = tmp_path / "deck.pptx"
    code, stdout, stderr = run("--quarter", "3", "--year", "2026", "--data", str(data), "--out", str(out))
    assert code == 0, stderr
    result = json.loads(stdout)
    states = {s.get("показатель"): s["статус"] for s in result["slides"]}
    assert states["1.1.1"] == "данные"
    assert states["1.5"] == "подстановка месяца (Август 2026)"
    assert result["checks"] == []  # баллы дашборда совпадают с методикой

    prs = Presentation(str(out))
    texts = [sh.text_frame.text for s in prs.slides for sh in s.shapes if sh.has_text_frame]
    assert len(prs.slides) >= 8
    assert any("III квартал 2026" in t for t in texts)
    tables = [sh.table for s in prs.slides for sh in s.shapes if sh.has_table]
    mszu = next(t for t in tables if t.cell(0, 0).text == "Исполнительный орган" and "Декабрь 2025, %" in t.cell(0, 1).text)
    assert mszu.cell(1, 0).text == "Минимущество УР" and mszu.cell(1, 2).text == "97,7"
    assert json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))["slides"]


def test_russian_file_names_accepted(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    for period, name in FILES.items():
        shutil.copy(EXAMPLES / name, data / f"{period}.json")
    code, stdout, stderr = run("--period", "Сентябрь 2026", "--data", str(data), "--out", str(tmp_path / "d.pptx"))
    assert code == 0 and json.loads(stdout)["status"] == "ok", stderr


def test_wrong_period_in_file(tmp_path):
    data = copy(tmp_path, "Декабрь 2025")
    shutil.copy(EXAMPLES / "2026-08.json", data / "2026-09.json")
    code, _, err = run("--quarter", "3", "--year", "2026", "--data", str(data), "--out", str(tmp_path / "x.pptx"))
    assert code == 2 and "Август 2026" in err


def test_bad_args(tmp_path):
    code, _, err = run("--data", str(tmp_path))
    assert code == 2 and "--quarter" in err
    (tmp_path / "Сентябрь 2026.json").write_text("{}", encoding="utf-8")
    code, _, err = run("--period", "Сентябрь 2026", "--data", str(tmp_path))
    assert code == 2 and "widgets" in err


def _edit(path, title, fn):
    data = json.loads(path.read_text(encoding="utf-8"))
    for w in data["widgets"]:
        if w["title"] == title:
            fn(w)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _status(stdout):
    return {(s.get("показатель"), s["слайд"]): s["статус"] for s in json.loads(stdout)["slides"]}


def test_112_nodata_when_dashboard_empty(tmp_path):
    data = copy(tmp_path, "Сентябрь 2026", "Декабрь 2025", "Август 2026")
    code, stdout, stderr = run("--quarter", "3", "--year", "2026", "--data", str(data), "--out", str(tmp_path / "d.pptx"))
    assert code == 0, stderr
    assert _status(stdout)[("1.1.2", "МСЗУ")] == "нет данных"
    assert json.loads(stdout)["methodology"] == "изм. 07.11.2024"


def test_mismatch_adds_methodology_column_and_missing_score_is_computed(tmp_path):
    data = copy(tmp_path, "Сентябрь 2026", "Декабрь 2025", "Август 2026")

    def spoil(w):
        idx = w["columns"].index("Балл")
        w["rows"][0][idx] = 0.5      # первый орган: балл дашборда не совпадает с методикой
        w["rows"][1][idx] = None     # второй: балла нет — считается по методике
    _edit(data / "2026-09.json", "Рейтинг работы в Госпабликах", spoil)

    out = tmp_path / "d.pptx"
    code, stdout, stderr = run("--quarter", "3", "--year", "2026", "--data", str(data), "--out", str(out))
    assert code == 0, stderr
    result = json.loads(stdout)
    assert [c["слайд"] for c in result["checks"]] == ["ГОСПАБЛИКИ"]
    state = _status(stdout)[("1.4", "ГОСПАБЛИКИ")]
    assert "расхождение с методикой" in state and "балл по методике" in state
    slide = next(s for s in json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))["slides"]
                 if s.get("indicator") == "1.4")
    assert slide["columns"][-1] == "Балл по методике"
    assert all(r[4] is not None for r in slide["rows"])
    assert "рассчитан по методике" in slide["note"]
