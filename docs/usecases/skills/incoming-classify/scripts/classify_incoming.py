"""Классификация входящего документа по типу, уверенности и необходимости действия.

Вход — JSON-объект или текстовый файл (.txt — весь файл считается текстом документа):
  text               — текст документа (get_document_text / get_doc_body_md), обязателен, если нет title;
  title              — название или тема из карточки (get_document);
  correspondent      — корреспондент из карточки (odata_get IIncomingLetters, expand=Correspondent → Name);
  correspondent_kind — person | company | government | court | internal (если известно точно).
Выход — тип, уверенность, признаки (цитаты), альтернатива, требуется ли действие, замечания.
Правила приоритета: суд и госорган — отдельные типы; требование важнее уведомления; физлицо с жалобой — обращение
гражданина; договор со счётом — договор; жалоба юрлица без требования — информационное письмо.

Запуск:  python classify_incoming.py ФАЙЛ|- [--format json|md] [--debug]
Коды выхода: 0 — успех, 2 — ошибка входных данных, 1 — непредвиденная ошибка.
"""

import argparse
import json
import re
import sys
import traceback
from pathlib import Path

MAX_BYTES = 5_000_000

LABELS = {
    "citizen_request": "Обращение гражданина",
    "government_request": "Запрос госоргана",
    "contract": "Договор / допсоглашение",
    "claim": "Претензия / рекламация",
    "memo": "Служебная / докладная записка",
    "info_letter": "Информационное письмо",
    "financial": "Счёт / акт / УПД",
    "court": "Судебный документ",
    "commercial_offer": "Коммерческое предложение",
    "unknown": "Тип не определён",
}

MARKERS = {
    "citizen_request": [r"\bпрошу\b", r"жалу[юе]", r"\bжалоб", r"обращаюсь", r"помогите", r"\bзаявлени[ея]\b",
                        r"мой (дом|адрес|ребен|ребён)", r"я,? \w+ \w+ \w+(ич|на)\b"],
    "government_request": [r"на основании (ст\.|стать|част|пункт|федеральн)", r"в соответствии со? (ст\.|стать|федеральн)",
                           r"предостав(ить|ьте|ления) (сведени|информаци|копи|документ|данн)",
                           r"направ(ить|ьте) (сведени|информаци|копи|данн)", r"\bзапрос\b", r"федеральн\w* закон"],
    "contract": [r"предмет договора", r"стороны договорились", r"настоящ\w+ договор", r"дополнительн\w+ соглашени",
                 r"проект\w* договора", r"\bдоговор\w* поставки"],
    "claim": [r"\bтребуем\b", r"\bтребую\b", r"претензи", r"в случае неисполнения", r"неустойк", r"\bштраф",
              r"нарушени\w* (обязательств|условий договора|срок)", r"возмест", r"убытк"],
    "memo": [r"довожу до (вашего )?сведения", r"служебн\w+ записк", r"докладн\w+ записк", r"прошу разрешить"],
    "info_letter": [r"уведомляем", r"информируем", r"\bсообщаем\b", r"приглаша", r"для сведения", r"к сведению",
                    r"рассылк", r"вебинар"],
    "financial": [r"сч[её]т на оплату", r"сч[её]т[- ]фактур", r"\bоплатить\b", r"акт\w* (выполненных|сдачи|оказанных)",
                  r"\bупд\b", r"универсальн\w+ передаточн", r"итого к оплате", r"\bбик\b", r"р/с"],
    "court": [r"определени\w* (суда|о )", r"судебн\w+ заседани", r"повестк", r"исков\w+ заявлени",
              r"(арбитражн|районн|областн|мировой) \w*\s*суд", r"постановлени\w* суда", r"\bистец\b", r"\bответчик\b"],
    "commercial_offer": [r"коммерческ\w+ предложени", r"предлагаем (поставк|услуг|вам|приобрести)", r"прайс",
                         r"\bскидк", r"стоимость поставки"],
}
# Требование действия: без него письмо госоргана или жалоба юрлица — информационные.
DEMAND = [r"\bпрошу\b", r"\bпросим\b", r"\bтребуем\b", r"\bтребую\b", r"предостав(ить|ьте)", r"направ(ить|ьте)",
          r"представ(ить|ьте)", r"сообщ(ить|ите)", r"\bоплатить\b", r"возмест", r"обеспечить явку"]
MONEY_DEMAND = [r"\bтребуем\b", r"\bтребую\b", r"возмест", r"неустойк", r"\bштраф", r"оплатить", r"вернуть"]
CONFIRM = [r"подтвердить получение", r"просим подтвердить", r"просим (сообщить|ответить|направить)",
           r"просим принять участие"]
LAW_REF = [r"на основании (ст\.|стать|част|пункт|федеральн)", r"в соответствии со? (ст\.|стать|федеральн)",
           r"федеральн\w* закон", r"\b\d{1,3}-фз\b"]
ADS = [r"рассылк", r"реклам", r"\bакци[яи]\b", r"вебинар", r"отписаться"]

GOV_NAME = re.compile(r"министерств|департамент|управлени|прокуратур|администраци|комитет|служб|инспекци|"
                      r"\bфнс\b|\bмвд\b|\bмчс\b|правительств|казначейств|фонд пенсионного|\bсфр\b|дума|собрани",
                      re.IGNORECASE)
COURT_NAME = re.compile(r"\bсуд\b|суд\s|судебн", re.IGNORECASE)
COMPANY_NAME = re.compile(r"\b(ооо|оао|зао|пао|ао|ип|нко|ано|фгуп|муп|гуп)\b", re.IGNORECASE)
KINDS = {"person", "company", "government", "court", "internal"}


class InputError(ValueError):
    """Ошибка входных данных."""


def _hits(patterns, text):
    found = []
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            # цитата — найденный маркер и по 3 слова вокруг, без обрезки слов
            start, end = match.start(), match.end()
            while start > 0 and text[start - 1].isalnum():
                start -= 1
            while end < len(text) and text[end].isalnum():
                end += 1
            words = text[:start].split()[-3:] + [text[start:end]] + text[end:].split()[:3]
            found.append(" ".join(words).strip(" ,.;:"))
    return found


def _any(patterns, text):
    return any(re.search(p, text, re.IGNORECASE) for p in patterns)


def sender_kind(data):
    kind = (data.get("correspondent_kind") or "").strip().lower()
    if kind:
        if kind not in KINDS:
            raise InputError(f"correspondent_kind: одно из {', '.join(sorted(KINDS))}, получено «{kind}»")
        return kind
    name = data.get("correspondent") or ""
    if COURT_NAME.search(name):
        return "court"
    if GOV_NAME.search(name):
        return "government"
    if COMPANY_NAME.search(name):
        return "company"
    return None


def classify(data):
    if not isinstance(data, dict):
        raise InputError("ожидался JSON-объект с полем text")
    text = " ".join(str(data.get(k) or "") for k in ("title", "text")).strip()
    if not text:
        raise InputError("нет текста: заполните text (или title)")
    kind = sender_kind(data)

    signs = {t: _hits(p, text) for t, p in MARKERS.items()}
    scores = {t: float(len(h)) for t, h in signs.items()}
    demand = _any(DEMAND, text)
    notes = []

    if kind == "court":
        scores["court"] += 3
    if kind == "government":
        scores["government_request"] += 2 if demand else 0
    if kind == "person":
        scores["citizen_request"] += 2
    if kind == "internal":
        scores["memo"] += 2

    # Суд — всегда отдельный тип.
    if scores["court"] >= 2:
        scores["court"] += 5
    # Физлицо с жалобой или требованием — обращение гражданина, а не претензия.
    if kind == "person" and (scores["claim"] or scores["citizen_request"]):
        scores["citizen_request"] += scores["claim"] + 1
        scores["claim"] = 0
    # Госорган без ссылки на закон и без требования — информационное письмо.
    if kind == "government" and not demand and not _any(LAW_REF, text):
        scores["info_letter"] += scores["government_request"] + 1
        scores["government_request"] = 0
        notes.append("Письмо госоргана без ссылки на закон и без требования — информационное.")
    # Договор со счётом — договор.
    if scores["contract"] and scores["financial"]:
        scores["contract"] += scores["financial"]
        notes.append("Счёт в договорном пакете — приложение к договору.")
    # Жалоба юрлица без денежного или иного требования — не претензия.
    if scores["claim"] and not _any(MONEY_DEMAND, text):
        scores["info_letter"] += scores["claim"]
        scores["claim"] = 0
        notes.append("Нет требования — не претензия.")
    # Требование важнее уведомления.
    if demand and scores["info_letter"] and max(v for t, v in scores.items() if t != "info_letter") > 0:
        scores["info_letter"] = max(0.0, scores["info_letter"] - 1)
    # «Прошу» в письме организации — не обращение гражданина.
    if kind in ("company", "government", "court", "internal"):
        scores["citizen_request"] = 0

    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], list(LABELS).index(kv[0])))
    top, top_score = ranked[0]
    second, second_score = ranked[1]
    if top_score <= 0:
        return {"type": "unknown", "label": LABELS["unknown"], "confidence": "низкая", "signs": [],
                "alternative": None, "requires_action": None, "sender_kind": kind,
                "candidates": [], "notes": ["Признаков нет: спросите пользователя, что это за документ."]}

    margin = top_score - second_score
    confidence = "высокая" if top_score >= 3 and margin >= 2 else "средняя" if top_score >= 2 and margin >= 1 else "низкая"
    alternative = second if second_score > 0 and second_score >= top_score / 2 else None

    requires_action = top != "info_letter" or _any(CONFIRM, text)
    if top == "info_letter" and _any(ADS, text) and not _any(CONFIRM, text):
        notes.append("Рассылка или реклама — «к сведению», исполнителя не загружать.")
    if top == "info_letter" and requires_action:
        notes.append("Просят подтвердить или ответить — нужно действие, не «к сведению».")

    return {
        "type": top,
        "label": LABELS[top],
        "confidence": confidence,
        "signs": signs[top][:3],
        "alternative": alternative,
        "alternative_label": LABELS[alternative] if alternative else None,
        "requires_action": requires_action,
        "sender_kind": kind,
        "candidates": [{"type": t, "score": s} for t, s in ranked if s > 0][:3],
        "notes": notes,
    }


def to_markdown(r):
    lines = ["Классификация",
             f"Тип:              {r['label']}",
             f"Уверенность:      {r['confidence']}",
             "Признаки:         " + ("; ".join(f"«{s}»" for s in r["signs"]) or "нет"),
             f"Альтернатива:     {r.get('alternative_label') or 'нет'}"]
    if r["requires_action"] is None:
        lines.append("Требует действия: не определено")
    else:
        lines.append("Требует действия: " + ("да" if r["requires_action"] else "нет (к сведению)"))
    lines += [f"Замечание:        {n}" for n in r["notes"]]
    return "\n".join(lines) + "\n"


def read_input(path):
    raw = sys.stdin.buffer.read() if path == "-" else _read_file(path)
    if len(raw) > MAX_BYTES:
        raise InputError("файл больше 5 МБ")
    text = raw.decode("utf-8-sig")
    if path != "-" and Path(path).suffix.lower() == ".txt":
        return {"text": text}
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise InputError(f"не JSON: {exc}") from None


def _read_file(path):
    p = Path(path)
    if not p.is_file():
        raise InputError(f"файл не найден: {path}")
    return p.read_bytes()


def _write(stream, text):
    stream.buffer.write(text.encode("utf-8"))
    stream.flush()


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise InputError(message)


def main(argv=None):
    parser = _Parser(description="Классификация входящего документа.")
    parser.add_argument("input", help="JSON или .txt, «-» — stdin")
    parser.add_argument("--format", choices=["json", "md"], default="json")
    parser.add_argument("--debug", action="store_true")
    try:
        args = parser.parse_args(argv)
        result = classify(read_input(args.input))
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
