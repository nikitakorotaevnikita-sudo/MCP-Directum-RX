"""Скрипты навыков УРОГ принимают записи Sungero MCP (find_entities / get_entity по GD.CitizenRequests.*).

Данные синтетические: свойства по системным именам, ссылки — объекты с id и displayValue, даты — ISO с временем.
"""

import importlib.util
import json
import subprocess
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKILLS = ROOT / "docs" / "usecases" / "skills"
TODAY = date(2026, 12, 8)


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, SKILLS / rel)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


terms = load("check_terms_sg", "og-terms-test-mcp/scripts/check_terms.py")
repeats = load("find_repeats_sg", "og-repeat-test-mcp/scripts/find_repeats.py")
digest = load("due_digest_sg", "og-control-test-mcp/scripts/due_digest.py")
letter = load("check_letter_sg", "og-letters-test-mcp/scripts/check_letter.py")
review = load("review_answers_sg", "og-answer-review-test-mcp/scripts/review_answers.py")
heatmap = load("build_heatmap_sg", "og-heatmap-test-mcp/scripts/build_heatmap.py")
STANDARD = json.loads((SKILLS / "og-answer-review-test-mcp" / "standard" / "standard.json").read_text(encoding="utf-8"))


def link(i, text):
    return {"id": i, "displayValue": text}


def rec(i=1, **kw):
    base = {"entityType": "GD.CitizenRequests.Request", "Id": i, "hyperlink": f"http://rx.example/Sungero?type=g&id={i}",
            "Name": f"Обращение {i}", "RegistrationNumber": f"{i}-ОГ", "RequestDate": "2026-11-01T10:15:00+03:00",
            "RegistrationDate": "2026-11-02T00:00:00+03:00", "Deadline": "2026-12-02T00:00:00+03:00",
            "InitialDeadline": "2026-12-02T00:00:00+03:00", "LifeCycleState": "Active",
            "Assignee": link(63, "Смирнов А. В."), "FullName": "Петров Пётр Петрович", "IsRepeated": False,
            "QuestionsNames": "1154. Перебои в водоснабжении / 0684. Ремонт дорог"}
    base.update(kw)
    return base


# --- общий адаптер ---

def test_from_sungero_maps_fields_and_questions():
    r = terms.from_sungero(rec())
    assert r["registration_number"] == "1-ОГ" and r["url"].endswith("id=1")
    assert r["registration_date"] == "2026-11-02" and r["deadline"] == "2026-12-02"
    assert r["assignee"] == "Смирнов А. В." and r["applicant"] == "Петров Пётр Петрович"
    assert r["questions"] == [{"question": "Перебои в водоснабжении", "code": "1154"},
                              {"question": "Ремонт дорог", "code": "0684"}]
    assert r["prolongations_unknown"] and r["review_results_unknown"]


def test_from_sungero_keeps_old_format():
    old = {"id": 5, "registration_number": "5-ОГ", "deadline": "2026-12-01"}
    assert terms.from_sungero(old) is old


def test_split_without_codes_and_slash_inside_name():
    assert terms._sg_split("Перебои / Ремонт дорог") == ["Перебои", "Ремонт дорог"]
    assert terms._sg_split("1154. Свет / тепло / 0684. Дороги") == ["1154. Свет / тепло", "0684. Дороги"]
    assert terms._sg_split(None) == []


def test_collections_questions_and_prolongations():
    r = terms.from_sungero(rec(
        Questions={"items": [{"Question": link(7, "Перебои в водоснабжении"), "ReviewResult": "Explained"}]},
        ProlongationDeadline=[{"NewDeadline": "2026-12-20T00:00:00+03:00", "ReasonChangeDeadline": "Запрос"}]))
    assert r["questions"] == [{"question": "Перебои в водоснабжении", "code": "1154", "review_result": "Explained"}]
    assert r["prolongations"] == [{"number": 1, "new_deadline": "2026-12-20", "reason": "Запрос"}]
    assert "prolongations_unknown" not in r and "review_results_unknown" not in r


# --- og-terms-test-mcp ---

def codes(record, today=TODAY):
    return [i["code"] for i in terms.check(record, today)["requests"][0]["issues"]]


def test_terms_overdue_from_sungero():
    res = terms.check({"items": [rec()]}, TODAY)
    assert res["requests"][0]["status"] == "в работе"
    assert "overdue" in codes(rec())
    assert res["requests"][0]["metrics"]["days_overdue"] == 6


def test_terms_states():
    assert terms.check(rec(LifeCycleState="Transferred", TransferredTo=link(3, "Минстрой")), TODAY)["requests"][0]["status"] == "перенаправлено"
    assert terms.check(rec(LifeCycleState="Obsolete"), TODAY)["requests"][0]["status"] == "закрыто без ответа"
    assert terms.check(rec(LifeCycleState="Explained"), TODAY)["requests"][0]["status"] == "рассмотрено"


def test_terms_no_false_warnings_without_collections():
    r = rec(LifeCycleState="InWorkExtended", Deadline="2026-12-30T00:00:00+03:00")
    c = codes(r)
    assert "prolongation_not_recorded" not in c and "overdue" not in c
    answered = rec(LifeCycleState="Explained", ResponseDate="2026-11-20T00:00:00+03:00")
    assert "review_result_missing" not in codes(answered)


def test_terms_answered_late_by_response_date():
    c = codes(rec(LifeCycleState="Answered", ResponseDate="2026-12-05T12:00:00+03:00"))
    assert "answered_late" in c


def test_terms_pages_and_truncated_note():
    pages = [{"items": [rec(1)], "truncated": True}, {"items": [rec(2)], "truncated": True}]
    res = terms.check(pages, TODAY)
    assert res["summary"]["requests"] == 2 and res["notes"]
    assert "Внимание" in terms.to_markdown(res)
    assert "notes" not in terms.check({"items": [rec(1)]}, TODAY)


def test_terms_cli_with_sungero_file(tmp_path):
    f = tmp_path / "req.json"
    f.write_text(json.dumps({"items": [rec()]}, ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([sys.executable, str(SKILLS / "og-terms-test-mcp/scripts/check_terms.py"), str(f), "--today",
                           "2026-12-08", "--format", "md"], capture_output=True, timeout=60)
    assert proc.returncode == 0
    assert "[1-ОГ](http://rx.example/Sungero?type=g&id=1)" in proc.stdout.decode("utf-8")


# --- og-repeat-test-mcp ---

def test_repeats_from_sungero():
    data = {"items": [rec(1, LifeCycleState="Answered", AnswerLetter=link(90, "Ответ на обращение 1-ОГ"),
                          RegistrationDate="2026-06-01T00:00:00+03:00"),
                      rec(2, RegistrationDate="2026-11-02T00:00:00+03:00", QuestionsNames="1154. Перебои в водоснабжении")]}
    res = repeats.find(data, period_days=180)
    second = [r for r in res["requests"] if r["registration_number"] == "2-ОГ"][0]
    assert second["repeat_found"] and second["flag_mismatch"]
    assert second["earlier"][0]["answered"] is True


# --- og-control-test-mcp ---

def test_due_digest_from_sungero():
    data = {"items": [rec(1), rec(2, LifeCycleState="InWorkExtended", Deadline="2026-12-10T00:00:00+03:00"),
                      rec(3, LifeCycleState="Answered"), rec(4, LifeCycleState="Obsolete")], "truncated": True}
    res = digest.digest(data, TODAY)
    assert res["summary"]["in_work"] == 2 and res["summary"]["skipped_not_in_work"] == 2
    assert res["summary"]["overdue"] == 1 and res["summary"]["prolonged"] == 1
    assert res["by_assignee"][0]["assignee"] == "Смирнов А. В."
    assert any("truncated" in n for n in res["notes"])


# --- og-letters-test-mcp ---

def test_check_letter_with_get_entity_request():
    text = "ЧЕРНОВИК\nУважаемый Пётр Петрович!\nПо обращению № 1-ОГ от 02.11.2026 сообщаем: срок продлён до 20.12.2026."
    res = letter.check(text, "prolongation", rec(LifeCycleState="InWorkExtended"))
    found = [i["code"] for i in res["issues"]]
    assert "request_number_missing" not in found
    assert "already_prolonged" in found


# --- og-answer-review-test-mcp ---

def test_review_answers_from_sungero_letters():
    body = ("Уважаемый Пётр Петрович!\nПо вашему обращению о перебоях в водоснабжении сообщаем: 05.12.2026 "
            "заменён участок водопровода длиной 120 метров на ул. Садовой, подача воды восстановлена.\n"
            "С уважением,\nИ. И. Иванов")
    data = {"items": [{"entityType": "GD.CitizenRequests.OutgoingRequestLetter", "Id": 90, "hyperlink": "http://rx.example/l/90",
                       "RegistrationNumber": "90-ИСХ", "RegistrationDate": "2026-12-06T00:00:00+03:00",
                       "Result": "ActionsTaken", "PreparedBy": link(63, "Смирнов А. В."),
                       "OurSignatory": link(64, "Иванов И. И."), "Request": link(1, "Обращение 1"), "text": body}],
            "requests": {"items": [rec(1, QuestionsNames="1154. Перебои в водоснабжении",
                                       QuestionsTopics="0005.0005. Коммунальное хозяйство")]}}
    res = review.review(data, STANDARD)
    a = res["answers"][0]
    assert a["registration_number"] == "90-ИСХ" and a["prepared_by"] == "Смирнов А. В."
    assert a["requests"] == ["1-ОГ"] and a["topics"] == ["Коммунальное хозяйство"]
    assert a["criteria"]["timeliness"]["metrics"]["days_late"] == 4
    assert a["checked"] is True


def test_review_answers_letter_without_text():
    data = {"items": [{"Id": 91, "hyperlink": "x", "RegistrationNumber": "91-ИСХ", "Request": link(1, "Обращение 1")}]}
    assert review.review(data, STANDARD)["answers"][0]["verdict"] == "Нет текста"


# --- og-heatmap-test-mcp ---

def test_heatmap_aggregates_sungero_records():
    region = link(33, "Владимирская область")
    pages = [{"items": [
        rec(1, MunicipalArea=link(5, "м.р-н. Муромский"), Region=region, QuestionsTopics="Коммунальное хозяйство"),
        rec(2, MunicipalArea=link(5, "м.р-н. Муромский"), Region=region, LifeCycleState="Answered"),
        rec(3, City=link(8, "г. Владимир"), Region=region),
        rec(4, Region=region)], "truncated": False}]
    agg = heatmap.aggregate_requests(pages, TODAY)
    muromsky = [a for a in agg["areas"] if a["area"] == "м.р-н. Муромский"][0]
    assert muromsky["requests"] == 2 and muromsky["overdue"] == 1 and muromsky["questions"] == 4
    assert muromsky["top_topics"] == [{"name": "Коммунальное хозяйство", "count": 1}]
    assert [a["source"] for a in agg["areas"] if a["area"] == "г. Владимир"] == ["city"]
    assert agg["requests_without_territory"] == 1
    html = heatmap.build(pages, metric="overdue", today=TODAY)
    assert "<svg" in html or "svg" in html.lower()
