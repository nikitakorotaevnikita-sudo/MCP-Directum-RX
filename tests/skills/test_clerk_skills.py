"""Навыки делопроизводителя: incoming-classify, deadline-calc, resolution-draft."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SKILLS = ROOT / "docs" / "usecases" / "skills"


def load(skill, name):
    spec = importlib.util.spec_from_file_location(name, SKILLS / skill / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


cls = load("incoming-classify", "classify_incoming")
dl = load("deadline-calc", "calc_deadline")
res = load("resolution-draft", "build_resolution")


def run(skill, script, *args, stdin=None):
    proc = subprocess.run([sys.executable, str(SKILLS / skill / "scripts" / script), *args], input=stdin,
                          capture_output=True, timeout=120)
    return proc.returncode, proc.stdout.decode("utf-8"), proc.stderr.decode("utf-8")


# ---------- incoming-classify ----------

def test_government_request_with_law_and_demand():
    r = cls.classify({"text": "На основании статьи 6 Федерального закона № 8-ФЗ прошу предоставить сведения о "
                              "численности работников в течение 10 дней.",
                      "correspondent": "Министерство экономического развития области"})
    assert r["type"] == "government_request"
    assert r["requires_action"] is True
    assert r["signs"]


def test_person_complaint_is_citizen_request_not_claim():
    r = cls.classify({"text": "Жалуюсь на управляющую компанию, требую произвести перерасчёт.",
                      "correspondent_kind": "person"})
    assert r["type"] == "citizen_request"


def test_contract_with_invoice_is_contract():
    r = cls.classify({"text": "Направляем проект договора. Предмет договора — поставка. Приложение: счёт на оплату."})
    assert r["type"] == "contract"


def test_court_always_court():
    r = cls.classify({"text": "Определение суда о назначении судебного заседания. Прошу представить отзыв.",
                      "correspondent": "Арбитражный суд Владимирской области"})
    assert r["type"] == "court"
    assert r["requires_action"] is True


def test_info_letter_with_confirmation_requires_action():
    r = cls.classify({"text": "Информируем вас об изменении реквизитов. Просим подтвердить получение письма."})
    assert r["type"] == "info_letter"
    assert r["requires_action"] is True


def test_company_complaint_without_demand_is_info():
    r = cls.classify({"text": "Сообщаем, что качество уборки территории снизилось.", "correspondent": "ООО «Ромашка»"})
    assert r["type"] == "info_letter"


def test_government_without_law_and_demand_is_info():
    r = cls.classify({"text": "Информируем о проведении семинара.", "correspondent": "Департамент образования"})
    assert r["type"] == "info_letter"
    assert r["requires_action"] is False


def test_unknown_when_no_markers():
    r = cls.classify({"text": "Добрый день."})
    assert r["type"] == "unknown"
    assert r["confidence"] == "низкая"


def test_classify_cli_bad_input(tmp_path):
    f = tmp_path / "x.json"
    f.write_text("{}", encoding="utf-8")
    code, _, err = run("incoming-classify", "classify_incoming.py", str(f))
    assert code == 2 and "text" in err


def test_classify_cli_txt(tmp_path):
    f = tmp_path / "letter.txt"
    f.write_text("Требуем возместить убытки и уплатить неустойку по договору поставки.", encoding="utf-8")
    code, out, _ = run("incoming-classify", "classify_incoming.py", str(f), "--format", "md")
    assert code == 0 and "Претензия" in out


# ---------- deadline-calc ----------

@pytest.mark.parametrize("text, mode, days", [
    ("просим ответить в течение 5 рабочих дней", "working", 5),
    ("в течение 10 дней со дня получения", "calendar", 10),
    ("в десятидневный срок", "calendar", 10),
    ("в течение пяти рабочих дней", "working", 5),
])
def test_parse_term_days(text, mode, days):
    t = dl.parse_term(text)
    assert t["mode"] == mode and t["days"] == days and t["quote"]


def test_parse_term_date():
    assert dl.parse_term("Ответ направить до 15.12.2026.")["date"] == "2026-12-15"
    assert dl.parse_term("не позднее 3 декабря 2026 г.")["date"] == "2026-12-03"


def test_parse_term_urgent():
    t = dl.parse_term("Срочно! Прошу представить информацию.")
    assert t["urgent"] is True and t["mode"] == "working"


def test_plan_asks_rx_for_working_days():
    r = dl.calculate(received="2026-12-01", today="2026-12-01", term="в течение 5 рабочих дней")
    assert r["status"] == "need_rx"
    assert any("add_working_days(5" in c for c in r["rx_calls"])


def test_calendar_days_rx_call_for_transfer():
    r = dl.calculate(received="2026-12-01", today="2026-12-01", term="в течение 10 дней")
    # 11.12.2026 — пятница; RX-вызов «первый рабочий день начиная с даты»
    assert any("add_working_days(1, date=\"2026-12-10\")" in c for c in r["rx_calls"])


def test_final_with_rx_values():
    # rx_soon = add_working_days(3, date=today): срок раньше этой даты — до срока меньше 3 рабочих дней
    r = dl.calculate(received="2026-12-01", today="2026-12-04", term="в течение 5 рабочих дней",
                     rx_due="2026-12-08", rx_soon="2026-12-09")
    assert r["due"] == "2026-12-08" and r["status"] == "urgent" and r["basis"] == "документ"


def test_overdue():
    r = dl.calculate(received="2026-11-01", today="2026-12-01", term="до 20.11.2026")
    assert r["status"] == "overdue" and r["overdue_days"] == 11


def test_typical_by_type_and_assumption():
    r = dl.calculate(received=None, today="2026-12-01", doc_type="claim", offline=True)
    assert r["basis"] == "типовой" and r["days"] == 10 and r["preliminary"] is True
    assert any("сегодня" in a for a in r["assumptions"])


def test_citizen_request_uses_rx_deadline_note():
    r = dl.calculate(received="2026-12-01", today="2026-12-01", doc_type="citizen_request")
    assert r["due"] == "2026-12-31" and r["basis"] == "закон"
    assert any("get_citizen_request_status" in n for n in r["notes"])


def test_card_deadline_mismatch_noted():
    r = dl.calculate(received="2026-11-01", today="2026-11-02", term="до 20.11.2026", card_deadline="2026-11-25")
    assert any("карточк" in n for n in r["notes"])


def test_no_term_no_type_is_input_error():
    with pytest.raises(dl.InputError):
        dl.calculate(received="2026-12-01", today="2026-12-01")


def test_deadline_cli_md():
    code, out, _ = run("deadline-calc", "calc_deadline.py", "--received", "2026-12-01", "--today", "2026-12-01",
                       "--term", "до 15.12.2026", "--format", "md")
    assert code == 0 and "15.12.2026" in out and "вторник" in out


def test_deadline_cli_bad_date():
    code, _, err = run("deadline-calc", "calc_deadline.py", "--received", "01.12.2026", "--type", "memo")
    assert code == 2 and "--received" in err


# ---------- resolution-draft ----------

def test_build_from_template():
    r = res.build({"doc_type": "government_request", "executor": "Иванов И. И.", "deadline": "2026-12-10",
                   "report_to": "Петрову П. П."})
    assert r["resolution"].startswith("Иванов И. И. — подготовить и направить ответ на запрос")
    assert "до 10.12.2026" in r["resolution"] and "доложить Петрову П. П." in r["resolution"]
    assert r["issues"] == []
    assert r["action_items"][0] == {"assignee": "Иванов И. И.", "deadline": "2026-12-10",
                                    "text": r["action_items"][0]["text"]}


def test_missing_elements_reported():
    r = res.build({"doc_type": "memo"})
    codes = {i["code"] for i in r["issues"]}
    assert {"missing_executor", "missing_deadline"} <= codes
    assert r["action_items"] == []


def test_deadline_after_document_deadline():
    r = res.build({"doc_type": "claim", "executor": "Юридический отдел", "deadline": "2026-12-20",
                   "doc_deadline": "2026-12-15", "report_to": "руководителю"})
    assert "deadline_after_document" in {i["code"] for i in r["issues"]}


def test_vague_wording_and_head_as_executor():
    r = res.build({"executor": "Губернатор", "action": "принять меры", "deadline": "2026-12-10",
                   "report_to": "руководителю"})
    codes = {i["code"] for i in r["issues"]}
    assert {"vague_wording", "head_as_executor"} <= codes


def test_lint_existing_text():
    issues = res.lint("Иванову — рассмотреть вопрос.")
    codes = {i["code"] for i in issues}
    assert {"vague_wording", "missing_deadline", "missing_report"} <= codes


def test_urgent_marked():
    r = res.build({"doc_type": "court", "executor": "Юридический отдел", "deadline": "2026-12-02",
                   "report_to": "руководителю", "urgent": True})
    assert r["resolution"].startswith("СРОЧНО.")


def test_resolution_cli(tmp_path):
    f = tmp_path / "r.json"
    f.write_text(json.dumps({"doc_type": "financial", "executor": "Бухгалтерия", "deadline": "2026-12-04",
                             "report_to": "финансовому директору"}, ensure_ascii=False), encoding="utf-8")
    code, out, _ = run("resolution-draft", "build_resolution.py", str(f), "--format", "md")
    assert code == 0 and "Бухгалтерия" in out
    code, _, err = run("resolution-draft", "build_resolution.py", "-", stdin=b"[1]")
    assert code == 2
