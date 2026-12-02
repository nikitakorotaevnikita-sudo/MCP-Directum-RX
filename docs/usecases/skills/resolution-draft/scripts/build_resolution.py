"""Проект резолюции по входящему документу: формула «Кому — что сделать — срок — кому доложить» и проверка.

Вход — JSON-объект:
  doc_type      — тип (коды навыка incoming-classify); по нему подставляется действие и «кому доложить»;
  executor      — ответственный исполнитель (ФИО или подразделение); один;
  co_executors  — соисполнители (список), по желанию;
  action        — что сделать (если не задано — по шаблону типа);
  deadline      — срок, ГГГГ-ММ-ДД (навык deadline-calc);
  doc_deadline  — срок из самого документа: срок резолюции не может быть позже;
  report_to     — кому доложить (если не задано — по шаблону типа);
  urgent        — срочно (true/false).
Режим --lint ТЕКСТ — проверить готовую резолюцию: четыре элемента и запрещённые формулировки.
Выход — текст резолюции, замечания (issues), заготовки для create_action_items (action_items) и для
send_document_for_review (review_text).

Запуск:  python build_resolution.py ФАЙЛ|- [--format json|md]   |   python build_resolution.py --lint "ТЕКСТ"
Коды выхода: 0 — успех, 2 — ошибка входных данных, 1 — непредвиденная ошибка.
"""

import argparse
import json
import re
import sys
import traceback
from datetime import date
from pathlib import Path

TEMPLATES = {
    "citizen_request": ("рассмотреть обращение, подготовить ответ заявителю", "руководителю"),
    "government_request": ("подготовить и направить ответ на запрос", "руководителю"),
    "contract": ("проверить проект договора, согласовать правки с контрагентом", "финансовому директору"),
    "claim": ("оценить обоснованность претензии, подготовить позицию и ответ", "руководителю"),
    "memo": ("рассмотреть записку и принять решение", "руководителю"),
    "info_letter": ("принять к сведению, при необходимости представить предложения", None),
    "financial": ("проверить и оплатить согласно договору", "финансовому директору"),
    "court": ("подготовить позицию, обеспечить явку представителя", "руководителю немедленно"),
    "commercial_offer": ("рассмотреть предложение, сравнить с действующими условиями", "руководителю"),
}
VAGUE = [
    (r"принять меры", "«Подготовить ответ и направить заявителю»"),
    (r"рассмотреть вопрос", "«Оценить обоснованность, подготовить заключение»"),
    (r"проработать", "«Согласовать с <подразделение> и представить правки»"),
    (r"усилить контроль", "«Провести проверку <чего>, отчёт к <дата>»"),
    (r"разобраться", "конкретное действие с результатом"),
    (r"отработать", "конкретное действие с результатом"),
    (r"взять на заметку", "«Принять к сведению» или конкретное действие"),
]
HEAD = re.compile(r"губернатор|глав[аеуы] (администрации|района|города|округа|муниципальн)|"
                  r"руководител\w+ (органа|организации)|генеральн\w+ директор|\bминистр\b|\bмэр\b", re.IGNORECASE)
REPORT = re.compile(r"доложить|доклад|проинформировать", re.IGNORECASE)
DATE_IN_TEXT = re.compile(r"\b\d{1,2}\.\d{1,2}\.\d{4}\b|\bдо \d{1,2} \w+")


class InputError(ValueError):
    """Ошибка входных данных."""


def _day(value, name):
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        raise InputError(f"{name}: ожидалась дата ГГГГ-ММ-ДД, получено «{value}»") from None


def _issue(code, message, level="warning"):
    return {"code": code, "level": level, "message": message}


def lint(text):
    """Замечания к готовому тексту резолюции."""
    issues = []
    for pattern, better in VAGUE:
        if re.search(pattern, text, re.IGNORECASE):
            issues.append(_issue("vague_wording", f"«{pattern}» непроверяемо — лучше {better}"))
    if not DATE_IN_TEXT.search(text):
        issues.append(_issue("missing_deadline", "нет срока — резолюция без срока не контролируется", "violation"))
    if not REPORT.search(text):
        issues.append(_issue("missing_report", "не сказано, кому доложить"))
    return issues


def build(data):
    if not isinstance(data, dict):
        raise InputError("ожидался JSON-объект")
    doc_type = data.get("doc_type")
    if doc_type and doc_type not in TEMPLATES:
        raise InputError(f"doc_type: один из {', '.join(TEMPLATES)}, получено «{doc_type}»")
    template_action, template_report = TEMPLATES.get(doc_type, (None, None))
    executor = (data.get("executor") or "").strip()
    co_executors = [c.strip() for c in data.get("co_executors") or [] if str(c).strip()]
    action = (data.get("action") or template_action or "").strip()
    report_to = (data.get("report_to") or template_report or "").strip()
    deadline = _day(data.get("deadline"), "deadline")
    doc_deadline = _day(data.get("doc_deadline"), "doc_deadline")
    urgent = bool(data.get("urgent"))

    issues = []
    if not executor:
        issues.append(_issue("missing_executor", "не указан исполнитель", "violation"))
    if not action:
        issues.append(_issue("missing_action", "не указано, что сделать", "violation"))
    if not deadline:
        issues.append(_issue("missing_deadline", "нет срока — посчитайте навыком deadline-calc", "violation"))
    if not report_to and doc_type != "info_letter":
        issues.append(_issue("missing_report", "не указано, кому доложить"))
    if deadline and doc_deadline and deadline > doc_deadline:
        issues.append(_issue("deadline_after_document",
                             f"срок резолюции {deadline:%d.%m.%Y} позже срока документа {doc_deadline:%d.%m.%Y}",
                             "violation"))
    if executor and HEAD.search(executor):
        issues.append(_issue("head_as_executor", "исполнитель — руководитель органа; поручите подразделению"))
    if len(co_executors) > 2:
        issues.append(_issue("too_many_co_executors", "больше двух соисполнителей — разделите работы явно"))
    for pattern, better in VAGUE:
        if re.search(pattern, action, re.IGNORECASE):
            issues.append(_issue("vague_wording", f"«{pattern}» непроверяемо — лучше {better}"))

    who = executor or "<исполнитель>"
    if co_executors:
        who += " (отв.), " + ", ".join(co_executors)
    parts = [who, action or "<что сделать>", f"до {deadline:%d.%m.%Y}" if deadline else "<срок>"]
    if report_to:
        parts.append(f"доложить {report_to}")
    resolution = " — ".join(parts)
    if urgent:
        resolution = "СРОЧНО. " + resolution

    blocking = any(i["level"] == "violation" for i in issues)
    item_text = action[:1].upper() + action[1:] if action else ""
    if report_to and item_text:
        item_text += f". Доложить {report_to}."
    action_items = [] if blocking else [{"assignee": executor, "deadline": deadline.isoformat(), "text": item_text}]
    if action_items and co_executors:
        action_items[0]["co_assignee"] = co_executors[0]
    return {
        "resolution": resolution,
        "issues": issues,
        "ready": not blocking,
        "action_items": action_items,
        "review_text": f"Проект резолюции: {resolution}",
    }


def to_markdown(r):
    lines = ["Проект резолюции", f"Резолюция:         {r['resolution']}"]
    lines.append("Требует уточнения: " + ("нет" if not r["issues"] else "; ".join(i["message"] for i in r["issues"])))
    return "\n".join(lines) + "\n"


def _write(stream, text):
    stream.buffer.write(text.encode("utf-8"))
    stream.flush()


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise InputError(message)


def main(argv=None):
    parser = _Parser(description="Проект резолюции по входящему документу.")
    parser.add_argument("input", nargs="?", help="JSON-файл или «-» (stdin)")
    parser.add_argument("--lint", help="проверить готовый текст резолюции")
    parser.add_argument("--format", choices=["json", "md"], default="json")
    parser.add_argument("--debug", action="store_true")
    try:
        args = parser.parse_args(argv)
        if args.lint is not None:
            result = {"issues": lint(args.lint)}
            _write(sys.stdout, json.dumps(result, ensure_ascii=False, indent=2) + "\n")
            return 0
        if not args.input:
            raise InputError("укажите JSON-файл, «-» или --lint")
        raw = sys.stdin.buffer.read() if args.input == "-" else _read(args.input)
        try:
            data = json.loads(raw.decode("utf-8-sig"))
        except json.JSONDecodeError as exc:
            raise InputError(f"не JSON: {exc}") from None
        result = build(data)
        _write(sys.stdout, to_markdown(result) if args.format == "md"
               else json.dumps(result, ensure_ascii=False, indent=2) + "\n")
        return 0
    except InputError as exc:
        _write(sys.stderr, f"Ошибка входных данных: {exc}\n")
        return 2
    except Exception as exc:  # noqa: BLE001
        if "--debug" in (argv or sys.argv):
            traceback.print_exc()
        _write(sys.stderr, f"Непредвиденная ошибка: {exc}\n")
        return 1


def _read(path):
    p = Path(path)
    if not p.is_file():
        raise InputError(f"файл не найден: {path}")
    return p.read_bytes()


if __name__ == "__main__":
    sys.exit(main())
