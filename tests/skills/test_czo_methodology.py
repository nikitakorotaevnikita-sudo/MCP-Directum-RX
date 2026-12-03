"""Навык czo-methodology: пороги методики ЦЗО, расчёт и проверка баллов, справка."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "docs" / "usecases" / "skills" / "czo-methodology"
SCRIPT = SKILL / "scripts" / "score.py"
sys.path.insert(0, str(SCRIPT.parent))
import score as czo  # noqa: E402

DATA, INDEX = czo.load()


def run(*args, stdin=None):
    proc = subprocess.run([sys.executable, str(SCRIPT), *args], input=stdin, capture_output=True, timeout=60)
    return proc.returncode, proc.stdout.decode("utf-8"), proc.stderr.decode("utf-8")


@pytest.mark.parametrize("indicator, value, expected", [
    ("1.1.1", 97.7, 0.75), ("1.1.1", 65, 0.75), ("1.1.1", 64.99, 0.5), ("1.1.1", 44.6, 0.25), ("1.1.1", 10, 0),
    ("1.1.2", 98, 0.75), ("1.1.2", 80, 0.5), ("1.5", 15.4, 0.5), ("1.5", 50, 1), ("1.5", 80, 1.5),
    ("1.10", 59, 0.5), ("1.10", 91, 1.5), ("1.3", 79.9, 1), ("1.4", 92.1, 1.5), ("1.2", 100, 1.5), ("1.2", 99.9, 1),
    ("1.6", 90.9, 1), ("1.8", 95, 1.5), ("1.7.1", 80, 1),
])
def test_scores(indicator, value, expected):
    assert czo.score(INDEX, indicator, value)["score"] == expected


def test_gisogd_proportional():
    assert czo.score(INDEX, "1.9", 612.5, best=1225)["score"] == 0.75
    with pytest.raises(czo.InputError):
        czo.score(INDEX, "1.5", 50, best=100)


def test_all_ten_indicators_and_oiv_scope():
    ids = [i["id"] for i in DATA["indicators"]]
    assert ids == ["1.1.1", "1.1.2", "1.2", "1.3", "1.4", "1.5", "1.6", "1.7", "1.8", "1.9", "1.10"]
    oiv = {i["id"] for i in DATA["indicators"] if "ОИВ" in i["applies_to"]}
    assert oiv == {"1.1.1", "1.1.2", "1.3", "1.4", "1.5", "1.10"}


def test_check_finds_mismatch():
    result = czo.check(INDEX, [{"indicator": "1.5", "name": "Минспорт УР", "value": 50, "score": 1.0},
                               {"indicator": "1.1.1", "name": "X", "value": 44.6, "score": 0.75},
                               {"indicator": "1.5", "name": "без балла", "value": 50, "score": None}])
    assert result["checked"] == 2
    assert result["mismatches"] == [{"row": 1, "indicator": "1.1.1", "name": "X", "value": 44.6, "score": 0.75,
                                     "expected": 0.25}]


def test_reference_is_generated_from_json():
    md = (SKILL / "references" / "methodology.md").read_text(encoding="utf-8")
    assert md == czo.markdown(DATA), "обновите: python scripts/score.py --markdown > references/methodology.md"


def test_deck_skill_has_same_methodology():
    copy = ROOT / "docs" / "usecases" / "skills" / "oiv-digital-deck" / "assets" / "methodology.json"
    assert copy.read_text(encoding="utf-8") == (SKILL / "methodology.json").read_text(encoding="utf-8"), \
        "скопируйте methodology.json из czo-methodology в oiv-digital-deck/assets"


def test_cli():
    code, out, _ = run("1.1.1", "72.1")
    assert code == 0 and json.loads(out)["score"] == 0.75
    code, out, _ = run("--check", "-", stdin=json.dumps([{"indicator": "1.10", "value": 59, "score": 0.5}]).encode())
    assert code == 0 and json.loads(out)["mismatches"] == []
    code, _, err = run("9.9", "10")
    assert code == 2 and "нет показателя" in err
    code, _, err = run()
    assert code == 2
