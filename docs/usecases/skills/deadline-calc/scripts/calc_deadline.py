"""Срок исполнения входящего документа: разбор формулировки срока, основание, дата и статус.

Рабочие дни, выходные и праздники считает Directum RX (тул mcpOGV add_working_days по производственному календарю).
Скрипт работает в два прохода:
1. Без --rx-due / --rx-soon: если для ответа нужен календарь RX, возвращает status=need_rx и список вызовов rx_calls.
2. Агент выполняет вызовы и передаёт результаты (result_date) в --rx-due и --rx-soon — скрипт выдаёт итог.
--offline — посчитать без RX (только выходные, без праздников), итог помечается «предварительный».

Правила:
- отсчёт — от даты поступления (регистрации); нет её — от сегодня, с допущением;
- «до 15.12.2026» — конкретная дата; «N рабочих дней» — рабочие; «N дней», «N-дневный срок» — календарные, срок на
  выходной или праздник переносится на следующий рабочий день;
- срок из документа приоритетнее типового; «срочно», «незамедлительно» без срока — 3 рабочих дня;
- обращение гражданина — 30 календарных дней по 59-ФЗ; точный срок — из карточки обращения в RX;
- статус: просрочено (дата в прошлом), срочно (до срока меньше 3 рабочих дней), в срок.

Запуск:  python calc_deadline.py [--received ГГГГ-ММ-ДД] [--today ГГГГ-ММ-ДД] [--term ТЕКСТ | --text ФАЙЛ]
                                 [--type ТИП] [--card-deadline ГГГГ-ММ-ДД] [--rx-due ДАТА] [--rx-soon ДАТА]
                                 [--offline] [--format json|md]
Коды выхода: 0 — успех (в т.ч. need_rx), 2 — ошибка входных данных, 1 — непредвиденная ошибка.
"""

import argparse
import json
import re
import sys
import traceback
from datetime import date, timedelta
from pathlib import Path

URGENT_DAYS = 3
SOON_WORKING_DAYS = 3
SAFE_CALENDAR_GAP = 14  # за 14+ календарных дней до срока точно больше 3 рабочих дней

# Типовые сроки по типу документа (коды — из навыка incoming-classify).
TYPICAL = {
    "citizen_request": ("calendar", 30, "закон", "30 дней по ч. 1 ст. 12 59-ФЗ"),
    "government_request": ("working", 10, "типовой", "срок из запроса, иначе 10 рабочих дней"),
    "contract": ("working", 5, "типовой", "5 рабочих дней"),
    "claim": ("working", 10, "типовой", "10 рабочих дней"),
    "memo": ("working", 3, "типовой", "3 рабочих дня"),
    "info_letter": ("working", 3, "типовой", "3 рабочих дня, часто «к сведению»"),
    "financial": ("working", 3, "типовой", "3 рабочих дня"),
    "court": ("working", 1, "типовой", "срок из документа; без него — срочно, 1 рабочий день"),
    "commercial_offer": ("working", 5, "типовой", "5 рабочих дней"),
}

NUM_WORDS = {
    "одного": 1, "двух": 2, "трех": 3, "трёх": 3, "четырех": 4, "четырёх": 4, "пяти": 5,
    "шести": 6, "семи": 7, "восьми": 8, "девяти": 9, "десяти": 10, "пятнадцати": 15, "двадцати": 20,
    "тридцати": 30, "сорока": 40, "шестидесяти": 60,
}
ADJ_NUM = {"одно": 1, "двух": 2, "трех": 3, "трёх": 3, "пяти": 5, "семи": 7, "десяти": 10, "пятнадцати": 15,
           "двадцати": 20, "тридцати": 30}
MONTHS = {"января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5, "июня": 6, "июля": 7, "августа": 8,
          "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12}
WEEKDAYS = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]

NUM = r"(\d{1,3}|" + "|".join(sorted(NUM_WORDS, key=len, reverse=True)) + r")"
RE_DAYS = re.compile(r"(?:в течение|в|не позднее|за|через)\s+" + NUM + r"\s*(?:\(\w+\)\s*)?(?:календарн\w*\s+)?(рабоч\w*\s+)?(дн\w*|сут\w*)",
                     re.IGNORECASE)
RE_ADJ = re.compile(r"\b(\d{1,3}|" + "|".join(ADJ_NUM) + r")[- ]?(?:ти)?\s*-?\s*(?:дневн\w*)\s+срок", re.IGNORECASE)
RE_DATE_NUM = re.compile(r"(?:до|не позднее|по)\s+(\d{1,2})\.(\d{1,2})\.(\d{4})", re.IGNORECASE)
RE_DATE_WORD = re.compile(r"(?:до|не позднее|по)\s+(\d{1,2})\s+(" + "|".join(MONTHS) + r")\s+(\d{4})", re.IGNORECASE)
RE_URGENT = re.compile(r"незамедлительно|немедленно|\bсрочно\b|в кратчайш\w+ срок|в оперативном порядке", re.IGNORECASE)


class InputError(ValueError):
    """Ошибка входных данных."""


def _num(token):
    token = token.lower()
    if token.isdigit():
        return int(token)
    for word, value in {**NUM_WORDS, **ADJ_NUM}.items():
        if token.startswith(word):
            return value
    return None


def parse_term(text):
    """Формулировка срока из текста: date | working | calendar; urgent — пометка срочности."""
    text = text or ""
    urgent = RE_URGENT.search(text)
    result = None
    m = RE_DATE_NUM.search(text) or None
    if m:
        try:
            result = {"mode": "date", "date": date(int(m[3]), int(m[2]), int(m[1])).isoformat(), "quote": m[0]}
        except ValueError:
            result = None
    if result is None:
        m = RE_DATE_WORD.search(text)
        if m:
            result = {"mode": "date", "date": date(int(m[3]), MONTHS[m[2].lower()], int(m[1])).isoformat(),
                      "quote": m[0]}
    if result is None:
        m = RE_DAYS.search(text)
        if m and _num(m[1]):
            result = {"mode": "working" if m[2] else "calendar", "days": _num(m[1]), "quote": m[0]}
    if result is None:
        m = RE_ADJ.search(text)
        if m and _num(m[1]):
            result = {"mode": "calendar", "days": _num(m[1]), "quote": m[0]}
    if result is None and urgent:
        result = {"mode": "working", "days": URGENT_DAYS, "quote": urgent[0]}
    if result is None:
        return None
    result["urgent"] = bool(urgent)
    return result


def _day(value, name):
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        raise InputError(f"{name}: ожидалась дата ГГГГ-ММ-ДД, получено «{value}»") from None


def _offline_add_working(start, days):
    d, added = start, 0
    while added < days:
        d += timedelta(days=1)
        if d.weekday() < 5:
            added += 1
    return d


def _offline_next_working(d):
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def _fmt(d):
    return d.strftime("%d.%m.%Y")


def calculate(received=None, today=None, term=None, doc_type=None, card_deadline=None, rx_due=None, rx_soon=None,
              offline=False):
    today_d = _day(today, "--today") or date.today()
    received_d = _day(received, "--received")
    card_d = _day(card_deadline, "--card-deadline")
    rx_due_d = _day(rx_due, "--rx-due")
    rx_soon_d = _day(rx_soon, "--rx-soon")
    if doc_type and doc_type not in TYPICAL and doc_type != "unknown":
        raise InputError(f"--type: один из {', '.join(TYPICAL)}, получено «{doc_type}»")

    assumptions, notes, rx_calls = [], [], []
    start = received_d
    if start is None:
        start = today_d
        assumptions.append("дата поступления не указана — отсчёт от сегодня")

    parsed = parse_term(term) if term else None
    urgent = bool(parsed and parsed.get("urgent")) or doc_type == "court"
    if parsed:
        basis, rule = "документ", f"«{parsed['quote']}»"
        mode, days = parsed["mode"], parsed.get("days")
    elif doc_type in TYPICAL:
        mode, days, basis, rule = TYPICAL[doc_type]
        if doc_type == "court":
            notes.append("В судебном документе не найден срок — проверьте текст; до уточнения срок 1 рабочий день.")
    else:
        raise InputError("нет срока: передайте --term/--text с формулировкой срока или --type для типового срока")

    preliminary = False
    due = None
    if mode == "date":
        due = date.fromisoformat(parsed["date"])
    elif doc_type == "citizen_request" and not parsed:
        due = start + timedelta(days=days)
        notes.append("Срок обращения считает RX при регистрации — сверьте с deadline из get_citizen_request_status "
                     "(навык og-terms).")
    elif mode == "working":
        call = f'add_working_days({days}, date="{start.isoformat()}")'
        if rx_due_d:
            due = rx_due_d
        elif offline:
            due, preliminary = _offline_add_working(start, days), True
        else:
            rx_calls.append(call)
    else:  # calendar: первый рабочий день, начиная с даты start + days
        raw = start + timedelta(days=days)
        call = f'add_working_days(1, date="{(raw - timedelta(days=1)).isoformat()}")'
        if rx_due_d:
            due = rx_due_d
        elif offline:
            due, preliminary = _offline_next_working(raw), True
        else:
            rx_calls.append(call)

    soon_call = f'add_working_days({SOON_WORKING_DAYS}, date="{today_d.isoformat()}")'
    if rx_calls and not rx_soon_d:
        rx_calls.append(soon_call)  # граница «срочно» — сразу, чтобы хватило одного обращения к RX

    status, overdue_days = None, None
    if due is not None:
        if due < today_d:
            status, overdue_days = "overdue", (today_d - due).days
        elif (due - today_d).days >= SAFE_CALENDAR_GAP:
            status = "in_time"
        elif rx_soon_d:
            status = "urgent" if due < rx_soon_d else "in_time"
        elif offline:
            status = "urgent" if due < _offline_add_working(today_d, SOON_WORKING_DAYS) else "in_time"
            preliminary = True
        else:
            rx_calls.append(soon_call)

    if card_d and due and card_d != due:
        notes.append(f"В карточке RX стоит срок {_fmt(card_d)}, расчёт даёт {_fmt(due)} — сверьте основание.")
    if preliminary:
        notes.append("Расчёт предварительный: без календаря RX праздники не учтены — проверьте через add_working_days.")

    need = bool(rx_calls)
    return {
        "status": "need_rx" if need else status,
        "rx_calls": rx_calls,
        "basis": basis,
        "rule": rule,
        "mode": mode,
        "days": days,
        "start": start.isoformat(),
        "due": due.isoformat() if due else None,
        "due_weekday": WEEKDAYS[due.weekday()] if due else None,
        "overdue_days": overdue_days,
        "urgent_mark": urgent,
        "preliminary": preliminary,
        "assumptions": assumptions,
        "notes": notes,
    }


STATUS_TEXT = {"in_time": "в срок", "urgent": "🔴 срочно", "overdue": "🔴 просрочено на {n} дн.",
               "need_rx": "нужен расчёт RX"}


def to_markdown(r):
    if r["status"] == "need_rx":
        return ("Нужен производственный календарь RX. Выполните и передайте result_date:\n"
                + "\n".join(f"- {c}" for c in r["rx_calls"]) + "\n")
    mode = {"date": "дата из документа", "working": f"{r['days']} рабочих дней",
            "calendar": f"{r['days']} календарных дней"}[r["mode"]]
    status = STATUS_TEXT[r["status"]].format(n=r["overdue_days"])
    if r["urgent_mark"] and r["status"] == "in_time":
        status = "🔴 срочно (пометка в документе)"
    lines = ["Срок исполнения",
             f"Основание:      {r['basis']} — {r['rule']}",
             f"Начало отсчёта: {_fmt(date.fromisoformat(r['start']))}",
             f"Срок:           {mode}",
             f"Исполнение до:  {_fmt(date.fromisoformat(r['due']))}, {r['due_weekday']}"
             + (" (предварительно)" if r["preliminary"] else ""),
             f"Статус:         {status}",
             "Допущения:      " + ("; ".join(r["assumptions"]) or "нет")]
    lines += [f"Замечание:      {n}" for n in r["notes"]]
    return "\n".join(lines) + "\n"


def _write(stream, text):
    stream.buffer.write(text.encode("utf-8"))
    stream.flush()


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise InputError(message)


def main(argv=None):
    parser = _Parser(description="Срок исполнения входящего документа.")
    parser.add_argument("--received", help="дата поступления (регистрации), ГГГГ-ММ-ДД")
    parser.add_argument("--today", help="дата расчёта, ГГГГ-ММ-ДД (по умолчанию — сегодня)")
    parser.add_argument("--term", help="формулировка срока из документа")
    parser.add_argument("--text", help="файл с текстом документа — срок ищется в нём")
    parser.add_argument("--type", dest="doc_type", help="тип документа (incoming-classify) для типового срока")
    parser.add_argument("--card-deadline", help="срок из карточки RX (DeadlineGD), для сверки")
    parser.add_argument("--rx-due", help="result_date из add_working_days для срока")
    parser.add_argument("--rx-soon", help="result_date из add_working_days(3, date=сегодня)")
    parser.add_argument("--offline", action="store_true", help="без календаря RX (предварительно)")
    parser.add_argument("--format", choices=["json", "md"], default="json")
    parser.add_argument("--debug", action="store_true")
    try:
        args = parser.parse_args(argv)
        term = args.term
        if args.text:
            path = Path(args.text)
            if not path.is_file():
                raise InputError(f"--text: файл не найден: {args.text}")
            term = path.read_text(encoding="utf-8-sig")
        result = calculate(received=args.received, today=args.today, term=term, doc_type=args.doc_type,
                           card_deadline=args.card_deadline, rx_due=args.rx_due, rx_soon=args.rx_soon,
                           offline=args.offline)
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


if __name__ == "__main__":
    sys.exit(main())
