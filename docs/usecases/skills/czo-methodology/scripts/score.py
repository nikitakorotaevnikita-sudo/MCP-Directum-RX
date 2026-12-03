"""Методика цифровой зрелости (ЦЗО) УР: балл по значению показателя, проверка таблицы баллов, справка.

Источник порогов — methodology.json рядом с папкой scripts (единственный источник; навык презентации держит копию).

Запуск:
  python score.py 1.1.1 72.1                  # балл по значению: {"score": 0.75, ...}
  python score.py 1.9 450 --best 1225         # ГИСОГД пропорционально лидеру (вариант из расчётной части)
  python score.py --check таблица.json        # [{"indicator","name","value","score"}] → расхождения с методикой
  python score.py --list                      # показатели: id, название, для кого, пороги
  python score.py --markdown                  # справка по методике (references/methodology.md)
Коды выхода: 0 — успех, 2 — ошибка входных данных, 1 — непредвиденная ошибка.
"""

import argparse
import json
import sys
import traceback
from pathlib import Path

METHODOLOGY = Path(__file__).resolve().parent.parent / "methodology.json"


class InputError(ValueError):
    pass


def load(path=METHODOLOGY):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    index = {}
    for ind in data["indicators"]:
        index[ind["id"]] = ind
        for part in ind.get("parts") or []:
            if "scale" in part:
                index[part["id"]] = {**part, "unit": ind["unit"], "applies_to": ind["applies_to"],
                                     "max_score": ind["max_score"], "target": ind["target"]}
    return data, index


def fmt(x):
    return f"{x:g}".replace(".", ",")


def scale_text(scale):
    parts = []
    for i, (low, score) in enumerate(scale):
        upper = scale[i - 1][0] if i else None
        if upper is None:
            parts.append(f"≥{fmt(low)} → {fmt(score)}")
        elif low == 0:
            parts.append(f"<{fmt(upper)} → {fmt(score)}")
        else:
            parts.append(f"{fmt(low)}–{fmt(round(upper - 0.1, 1))} → {fmt(score)}")
    return "; ".join(parts)


def score(index, indicator, value, best=None):
    ind = index.get(str(indicator))
    if ind is None:
        raise InputError(f"нет показателя «{indicator}». Есть: {', '.join(sorted(index))}")
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise InputError(f"{indicator}: значение должно быть числом, получено «{value}»")
    if best is not None:
        if indicator != "1.9":
            raise InputError("--best применяется только к 1.9 (ГИСОГД, пропорционально лидеру)")
        if best <= 0:
            raise InputError("--best должен быть больше нуля")
        result = round(min(value / best, 1) * ind["max_score"], 2)
        return {"indicator": indicator, "value": value, "score": result, "max_score": ind["max_score"],
                "rule": "пропорционально лидеру: значение / лучшее × 1,5"}
    scale = ind["scale"]
    result = scale[-1][1]
    for low, points in scale:
        if round(value, 6) >= low:
            result = points
            break
    tier = "max" if result == scale[0][1] else "min" if result == scale[-1][1] else "mid"
    return {"indicator": indicator, "name": ind["name"], "value": value, "score": result,
            "max_score": ind["max_score"], "tier": tier, "target": ind.get("target"), "scale": scale_text(scale)}


def check(index, rows):
    if not isinstance(rows, list):
        raise InputError("ожидался список строк [{indicator, name, value, score}]")
    mismatches, checked = [], 0
    for i, row in enumerate(rows):
        if not isinstance(row, dict) or row.get("value") is None or row.get("score") is None:
            continue
        expected = score(index, str(row.get("indicator")), row["value"])["score"]
        checked += 1
        if abs(float(row["score"]) - expected) > 1e-9:
            mismatches.append({"row": i, "indicator": row.get("indicator"), "name": row.get("name"),
                               "value": row["value"], "score": row["score"], "expected": expected})
    return {"checked": checked, "mismatches": mismatches}


def markdown(data):
    lines = [f"# {data['title']}", "", f"Редакция: {data['edition']}. {data['deadline']}.", "",
             "Сгенерировано из `methodology.json` (`python scripts/score.py --markdown`), не править вручную.", "",
             "## Пороги баллов", "", "| № | Показатель | Для кого | Ед. | Цель | Шкала баллов (значение → балл) | Макс. |",
             "|---|---|---|---|---|---|---|"]
    for ind in data["indicators"]:
        lines.append(f"| {ind['id']} | {ind['name']} | {', '.join(ind['applies_to'])} | {ind['unit']} | "
                     f"{fmt(ind['target'])} | {scale_text(ind['scale'])} | {fmt(ind['max_score'])} |")
    lines += ["", "## Как считается", ""]
    for ind in data["indicators"]:
        lines += [f"### {ind['id']}. {ind['name']}", "", f"- **Формула:** {ind['formula']}.",
                  f"- **Источники:** {ind['sources']}."]
        for part in ind.get("parts") or []:
            rule = part.get("rule") or f"шкала: {scale_text(part['scale'])}"
            mx = f" (макс. {fmt(part['max'])}" + (f", для ОМСУ {fmt(part['max_omsu'])}" if part.get("max_omsu") else "") + ")" if part.get("max") else ""
            lines.append(f"- **{part['id']} {part['name']}{mx}:** {rule}.")
        if ind.get("note"):
            lines.append(f"- **Важно:** {ind['note']}.")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _write(stream, text):
    stream.buffer.write(text.encode("utf-8"))
    stream.flush()


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise InputError(message)


def main(argv=None):
    parser = _Parser(description="Методика ЦЗО: баллы и справка.")
    parser.add_argument("indicator", nargs="?")
    parser.add_argument("value", nargs="?", type=float)
    parser.add_argument("--best", type=float, help="лучшее значение среди МО (только 1.9)")
    parser.add_argument("--check", help="JSON-файл со строками для проверки баллов, «-» — stdin")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--markdown", action="store_true")
    parser.add_argument("--methodology", default=str(METHODOLOGY))
    parser.add_argument("--debug", action="store_true")
    try:
        args = parser.parse_args(argv)
        data, index = load(args.methodology)
        if args.markdown:
            _write(sys.stdout, markdown(data))
            return 0
        if args.list:
            out = [{"id": i["id"], "name": i["name"], "applies_to": i["applies_to"], "scale": scale_text(i["scale"])}
                   for i in data["indicators"]]
        elif args.check:
            raw = sys.stdin.buffer.read() if args.check == "-" else Path(args.check).read_bytes()
            try:
                rows = json.loads(raw.decode("utf-8-sig"))
            except json.JSONDecodeError as exc:
                raise InputError(f"не JSON: {exc}") from None
            out = check(index, rows)
        elif args.indicator and args.value is not None:
            out = score(index, args.indicator, args.value, args.best)
        else:
            raise InputError("укажите показатель и значение, --check, --list или --markdown")
        _write(sys.stdout, json.dumps(out, ensure_ascii=False, indent=2) + "\n")
        return 0
    except InputError as exc:
        _write(sys.stderr, f"Ошибка входных данных: {exc}\n")
        return 2
    except FileNotFoundError as exc:
        _write(sys.stderr, f"Ошибка входных данных: нет файла {exc.filename}\n")
        return 2
    except Exception as exc:  # noqa: BLE001
        if "--debug" in (argv or sys.argv):
            traceback.print_exc()
        _write(sys.stderr, f"Непредвиденная ошибка: {exc}\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
