"""Презентация «Цифровая зрелость ОИВ» по шаблону ВКС из данных дашборда DataLens «Рейтинг ИОГВ».

Данные — ответы тула mcpOGV get_datalens_dashboard, сохранённые как есть в папку: <папка>/<ГГГГ-ММ>.json
(например, «2026-09.json» для сентября 2026; имя «Сентябрь 2026.json» тоже принимается). Скрипт работает в два прохода:
1. Не хватает файлов — печатает {"status": "need_data", "periods": [...], "save_as": [...], "calls": [...]} и выходит
   с кодом 0: запроси эти периоды тулом и сохрани ответы.
2. Все файлы есть — собирает .pptx и печатает {"status": "ok", "out": ..., "slides": [...], "checks": [...]}.

Слайды (только ОИВ): МСЗУ (1.1.1), услуги в срок (1.1.2), платёжный сервис (1.5), отечественное ПО (1.10),
госпаблики (1.4), ПОС / ИМ (1.3), сводный рейтинг. База для динамики — декабрь предыдущего года (как в ВКС).
Пороги баллов — assets/methodology.json (копия из навыка czo-methodology). Балл берётся с дашборда; если его нет —
считается по методике; если балл дашборда расходится с методикой — в таблицу добавляется колонка «Балл по методике».
Если за отчётный месяц виджет пуст, берётся ближайший предыдущий месяц квартала (до двух), это подписано на слайде.

Запуск:  python build_deck.py --quarter 3 --year 2026 --data ./data --out "/mnt/data/ОИВ III кв 2026.pptx"
         python build_deck.py --period "Август 2026" --data ./data --out out.pptx
Коды выхода: 0 — успех или need_data, 2 — ошибка входных данных, 1 — непредвиденная ошибка.
"""

import argparse
import datetime as dt
import json
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from render_template import SpecError, build as render  # noqa: E402

TEMPLATE = HERE.parent / "assets" / "template.pptx"
METHODOLOGY = HERE.parent / "assets" / "methodology.json"
DASH_URL = "datalens.yandex/z40vdkqhyf04m"
MONTHS = ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь",
          "Декабрь"]
QUARTER_MONTH = {1: 3, 2: 6, 3: 9, 4: 12}
ROMAN = {1: "I", 2: "II", 3: "III", 4: "IV"}

W_RATING = "Сводный рейтинг"
W_MSZU = "Муниц услуги ИОГВ — Таблица"
W_PAY = "Платежи ИОГВ — Таблица2"
W_IMP = "Импортозамещение ИОГВ — Таблица"
W_GOSP = "Рейтинг работы в Госпабликах"
W_POS = "Рейтинг работы на Платформе обратной связи, ИМ"


class InputError(ValueError):
    pass


def load_methodology(path=METHODOLOGY):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return data["edition"], {i["id"]: i for i in data["indicators"]}


EDITION, METHOD = load_methodology()


def scale_text(key):
    scale = METHOD[key]["scale"]
    parts = []
    for i, (low, score) in enumerate(scale):
        f = lambda x: f"{x:g}".replace(".", ",")  # noqa: E731
        if i == 0:
            parts.append(f"≥{f(low)} % → {f(score)}")
        elif low == 0:
            parts.append(f"<{f(scale[i - 1][0])} → {f(score)}")
        else:
            parts.append(f"{f(low)}–{f(round(scale[i - 1][0] - 0.1, 1))} → {f(score)}")
    return f"Методика ЦЗО (ред. {EDITION}), {key}: " + "; ".join(parts)


def thresholds(key):
    scale = METHOD[key]["scale"]
    top, bottom = scale[0][1], scale[-1][1]
    return [[top, "good"], [min(s for _, s in scale if s > bottom) if len(scale) > 2 else top, "mid"], [bottom, "bad"]]


def method_score(key, pct):
    if pct is None:
        return None
    for low, score in METHOD[key]["scale"]:
        if round(pct, 6) >= low:
            return score
    return METHOD[key]["scale"][-1][1]


def target(key):
    if "максимума" in METHOD[key]["unit"]:  # 1.3, 1.4: целевого значения нет, только порог максимального балла
        return f"Макс. балл при ≥ {METHOD[key]['scale'][0][0]:g} %"
    return f"Целевой показатель {METHOD[key]['target']:g} %"


# ---------- периоды ----------

def parse_period(text):
    parts = str(text or "").split()
    if len(parts) != 2 or parts[0].capitalize() not in MONTHS or not parts[1].isdigit():
        raise InputError(f"период «{text}»: нужен вид «Сентябрь 2026»")
    return MONTHS.index(parts[0].capitalize()) + 1, int(parts[1])


def period_name(month, year):
    return f"{MONTHS[month - 1]} {year}"


def previous(month, year, n):
    out = []
    for _ in range(n):
        month, year = (12, year - 1) if month == 1 else (month - 1, year)
        out.append(period_name(month, year))
    return out


def genitive(period):
    m, y = period.split()
    return f"{m.lower()} {y}"


def file_name(period):
    month, year = parse_period(period)
    return f"{year}-{month:02d}.json"


# ---------- данные ----------

def load(data_dir, period):
    path = Path(data_dir) / file_name(period)
    if not path.is_file():
        path = Path(data_dir) / f"{period}.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise InputError(f"{path.name}: не JSON ({exc})") from None
    if isinstance(data, dict) and "structuredContent" in data:  # ответ MCP целиком
        data = data["structuredContent"]
    if not isinstance(data, dict) or not isinstance(data.get("widgets"), list):
        raise InputError(f"{path.name}: это не ответ get_datalens_dashboard (нет widgets)")
    applied = [f.get("value") for f in data.get("filters") or [] if f.get("title") == "Период"]
    if applied and period not in (applied[0] if isinstance(applied[0], list) else [applied[0]]):
        raise InputError(f"{path.name}: в ответе период {applied[0]}, а не {period} — запроси с filters {{\"Период\": \"{period}\"}}")
    return data


def widget(data, title):
    for w in data.get("widgets", []):
        if w.get("title") == title:
            if "error" in w:
                return []
            cols = w.get("columns") or []
            return [dict(zip(cols, r)) for r in (w.get("rows") or [])]
    return []


def mszu(data):
    out = {}
    for r in widget(data, W_MSZU):
        total, epgu = r.get("Всего поступило"), r.get("Поступило с ЕПГУ")
        if total is None or epgu is None:
            continue
        out[r["ИОГВ"]] = {"total": total, "pct": (epgu / total * 100) if total else None, "score": r.get("Балл")}
    return out


def ontime(data):
    """1.1.2: «Требовалось выполнить» и «Выполнено в срок» виджета МСЗУ; балл дашборда — колонка K1."""
    out = {}
    for r in widget(data, W_MSZU):
        req, done = r.get("Требовалось выполнить"), r.get("Выполнено в срок")
        if req is None or done is None:
            continue
        out[r["ИОГВ"]] = {"req": req, "done": done, "pct": (done / req * 100) if req else None, "score": r.get("K1")}
    return out


def payments(data):
    out = {}
    for r in widget(data, W_PAY):
        if r.get("Процент") is None:
            continue
        out[r["ИОГВ"]] = {"conn": r.get("Число подключенных учреждений"), "sent": r.get("Число передающих реестры"),
                          "pct": r["Процент"] * 100, "score": r.get("Балл")}
    return out


def imports(data):
    return {r["ИОГВ"]: {"arm": r.get("Кол-во АРМ"), "pct": r["Переведено"] * 100, "score": r.get("Балл")}
            for r in widget(data, W_IMP) if r.get("Переведено") is not None}


def pct_score(data, title):
    return {r["ИОГВ"]: {"pct": r["Процент"] * 100, "score": r.get("Балл")}
            for r in widget(data, title) if r.get("Процент") is not None}


def diff(cur, base):
    return None if cur is None or base is None else round(round(cur, 1) - round(base, 1), 1)


# ---------- сборка ----------

def required(period):
    month, year = parse_period(period)
    return period, period_name(12, year - 1), previous(month, year, 2)


def plan(data_dir, period):
    """Каких файлов не хватает для сборки."""
    period, base, fallback = required(period)
    need = [p for p in (period, base) if load(data_dir, p) is None]
    if need:
        return need
    if not payments(load(data_dir, period)):
        for alt in fallback:
            data = load(data_dir, alt)
            if data is None:
                return [alt]
            if payments(data):
                break
    return []


def scored_table(key, slide, items, make_row, checks):
    """Строки с баллом: балл дашборда, а если его нет — по методике. Расхождения → колонка «Балл по методике».

    items: {орган: {"pct": ..., "score": ...}}; make_row(орган, v, балл) → строка без колонки методики.
    Возвращает (rows, mismatch, computed): mismatch — есть расхождения, computed — были баллы по методике.
    """
    rows, mismatch, computed = [], False, False
    for name, v in items.items():
        expected = method_score(key, v["pct"])
        shown = v["score"]
        if shown is None and expected is not None:
            shown, computed = expected, True
        elif shown is not None and expected is not None and abs(float(shown) - expected) > 1e-9:
            mismatch = True
            checks.append({"слайд": slide, "ИОГВ": name, "значение, %": round(v["pct"], 1), "балл дашборда": shown,
                           "балл по методике": expected})
        rows.append((make_row(name, v, shown), expected))
    if mismatch:
        return [r + [e] for r, e in rows], True, computed
    return [r for r, _ in rows], False, computed


def score_note(key, mismatch, computed):
    parts = [scale_text(key) + "."]
    if computed:
        parts.append("Где на дашборде балла нет, он рассчитан по методике.")
    if mismatch:
        parts.append("Балл дашборда не совпадает с методикой — см. колонку «Балл по методике».")
    return " ".join(parts) + " "


def build_spec(data_dir, period, subtitle):
    period, base_name, fallback = required(period)
    cur, base = load(data_dir, period), load(data_dir, base_name)
    src = f"Источник: дашборд DataLens «Рейтинг ИОГВ» ({DASH_URL}), выгрузка {dt.date.today():%d.%m.%Y}"
    slides, status, checks = [], [], []

    def add(slide, state):
        slides.append(slide)
        status.append({"слайд": slide.get("block") or slide.get("title"), "показатель": slide.get("indicator"),
                       "статус": state})

    def table(key, block, title, columns, rows, decimals, change_col, score_col, mismatch, computed, note):
        if mismatch:
            columns, decimals = columns + ["Балл по методике"], decimals + [decimals[score_col]]
        add({"type": "table", "indicator": key, "block": block, "title": title, "target": target(key),
             "columns": columns, "rows": rows, "decimals": decimals, "change_col": change_col, "score_col": score_col,
             "thresholds": thresholds(key), "note": note + score_note(key, mismatch, computed) + src},
            "данные" + (", расхождение с методикой" if mismatch else "") + (", балл по методике" if computed else ""))

    add({"type": "section", "title": "Рейтинг исполнительных органов Удмуртской Республики"}, "раздел")

    # 1.1.1 МСЗУ
    m_cur, m_base = mszu(cur), mszu(base)
    title = "Доля обращений за предоставлением МСЗУ в эл. виде"
    items = {n: v for n, v in m_cur.items() if v["total"]}
    if items:
        rows, mismatch, computed = scored_table(
            "1.1.1", "МСЗУ", items,
            lambda n, v, s: [n, m_base.get(n, {}).get("pct"), v["pct"], diff(v["pct"], m_base.get(n, {}).get("pct")), s],
            checks)
        rows.sort(key=lambda r: -r[2])
        table("1.1.1", "МСЗУ", title, ["Исполнительный орган", f"{base_name}, %", f"{period}, %", "Изменение, п.п.", "Балл"],
              rows, [None, 1, 1, 1, 2], 3, 4, mismatch, computed,
              "Доля = обращения через ЕПГУ / все обращения × 100, нарастающим итогом с начала года. ")
    else:
        add({"type": "nodata", "indicator": "1.1.1", "block": "МСЗУ", "title": title, "target": target("1.1.1"),
             "note": f"На дашборде нет данных МСЗУ за {genitive(period)}"}, "нет данных")

    # 1.1.2 Услуги без нарушения срока
    o_cur = {n: v for n, v in ontime(cur).items() if v["req"]}
    title = "Доля услуг, предоставленных без нарушения регламентного срока"
    if o_cur:
        rows, mismatch, computed = scored_table(
            "1.1.2", "Услуги в срок", o_cur, lambda n, v, s: [n, v["req"], v["done"], v["pct"], s], checks)
        rows.sort(key=lambda r: -r[3])
        table("1.1.2", "МСЗУ", title, ["Исполнительный орган", "Требовалось исполнить", "Исполнено в срок",
                                       f"{period}, %", "Балл"],
              rows, [None, 0, 0, 1, 2], None, 4, mismatch, computed,
              "Доля = исполнено в срок / требовалось исполнить × 100, нарастающим итогом с начала года. ")
    else:
        add({"type": "nodata", "indicator": "1.1.2", "block": "МСЗУ", "title": title, "target": target("1.1.2"),
             "note": f"Показатель 1.1.2: на дашборде нет данных за {genitive(period)} (колонки «Требовалось выполнить» "
                     f"и «Выполнено в срок» пусты)"}, "нет данных")

    # 1.5 Платёжный сервис
    pay_period, p_cur = period, payments(cur)
    for alt in fallback:
        if p_cur:
            break
        data = load(data_dir, alt)
        pay_period, p_cur = alt, payments(data) if data else {}
    p_base = payments(base)
    title = "Доля учреждений, осуществляющих выгрузку начислений в платёжном сервисе"
    if p_cur:
        rows, mismatch, computed = scored_table(
            "1.5", "Платёжный сервис", p_cur,
            lambda n, v, s: [n, v["conn"], v["sent"], p_base.get(n, {}).get("pct"), v["pct"],
                             diff(v["pct"], p_base.get(n, {}).get("pct")), s], checks)
        rows.sort(key=lambda r: (-r[4], r[0]))
        subst = pay_period != period
        table("1.5", "ПЛАТЁЖНЫЙ СЕРВИС", f"{title} ({pay_period})",
              ["Исполнительный орган", "Всего подключенных", "Приславших начисления", f"{base_name}, %",
               f"{pay_period}, %", "Изменение, п.п.", "Балл"],
              rows, [None, 0, 0, 1, 1, 1, 1], 5, 6, mismatch, computed,
              (f"За {genitive(period)} данных нет, показан {genitive(pay_period)}. " if subst else ""))
        if subst:
            status[-1]["статус"] = status[-1]["статус"].replace("данные", f"подстановка месяца ({pay_period})", 1)
    else:
        add({"type": "nodata", "indicator": "1.5", "block": "ПЛАТЁЖНЫЙ СЕРВИС", "title": title, "target": target("1.5"),
             "note": f"На дашборде нет данных платёжного сервиса за {genitive(period)} и два предыдущих месяца"},
            "нет данных")

    # 1.10 Отечественное ПО
    i_cur, i_base = imports(cur), imports(base)
    rows, mismatch, computed = scored_table(
        "1.10", "Отечественное ПО", i_cur,
        lambda n, v, s: [n, v["arm"], v["pct"], diff(v["pct"], i_base.get(n, {}).get("pct")), s], checks)
    rows.sort(key=lambda r: (-r[2], r[0]))
    table("1.10", "ОТЕЧЕСТВЕННОЕ ПО", "Переход на отечественное ПО",
          ["Исполнительный орган", "Всего АРМ", f"% перевода, {period}", f"Изменение к {genitive(base_name)}, п.п.", "Балл"],
          rows, [None, 0, 1, 1, 1], 3, 4, mismatch, computed,
          "% перевода — скорректированная доля АРМ (числа переведённых АРМ на дашборде нет); методика 1.10 измеряет "
          "долю расходов на отечественное ПО. ")

    # 1.4 Госпаблики, 1.3 ПОС / ИМ
    for wname, block, title, key in [(W_GOSP, "ГОСПАБЛИКИ", "Рейтинг работы в госпабликах", "1.4"),
                                     (W_POS, "ПОС / ИМ", "Рейтинг работы на Платформе обратной связи", "1.3")]:
        g_cur, g_base = pct_score(cur, wname), pct_score(base, wname)
        rows, mismatch, computed = scored_table(
            key, block, g_cur,
            lambda n, v, s, gb=g_base: [n, gb.get(n, {}).get("pct"), v["pct"], diff(v["pct"], gb.get(n, {}).get("pct")), s],
            checks)
        rows.sort(key=lambda r: (-r[2], r[0]))
        table(key, block, title, ["Исполнительный орган", f"{base_name}, %", f"{period}, %", "Изменение, п.п.", "Балл"],
              rows, [None, 1, 1, 1, 1], 3, 4, mismatch, computed, "Значение — % от максимума баллов ЦУР. ")

    # Сводный рейтинг
    base_rank = {r.get("Наименование ведомства"): r.get("Ранг") for r in widget(base, W_RATING)}
    rows = [[r.get("Наименование ведомства"), r.get("Число показателей"), r.get("Итоговый рейтинг"), r.get("Ранг"),
             base_rank.get(r.get("Наименование ведомства"))] for r in widget(cur, W_RATING)]
    rows.sort(key=lambda r: (-(r[2] or 0), r[0] or ""))
    add({"type": "table", "block": "СВОДНЫЙ РЕЙТИНГ", "title": f"Сводный рейтинг ИОГВ ({period})", "target": None,
         "columns": ["Исполнительный орган", "Число показателей", "Итоговый рейтинг", "Ранг", f"Ранг, {genitive(base_name)}"],
         "rows": rows, "decimals": [None, 0, 2, 0, 0],
         "note": "Итоговый рейтинг и ранг — как рассчитаны на дашборде (ранг 1 — лучший). " + src},
        "данные" if rows else "нет данных")

    spec = {"title": "О цифровой трансформации в органах власти Удмуртской Республики",
            "subtitle": subtitle, "source_note": src, "slides": slides}
    return spec, status, checks


def _write(stream, text):
    stream.buffer.write(text.encode("utf-8"))
    stream.flush()


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise InputError(message)


def main(argv=None):
    parser = _Parser(description="Презентация «Цифровая зрелость ОИВ» по шаблону ВКС.")
    parser.add_argument("--quarter", type=int, choices=[1, 2, 3, 4])
    parser.add_argument("--year", type=int)
    parser.add_argument("--period", help="месяц отчёта вместо квартала, например «Август 2026»")
    parser.add_argument("--data", required=True, help="папка с ответами get_datalens_dashboard: <ГГГГ-ММ>.json")
    parser.add_argument("--out", help="путь к .pptx")
    parser.add_argument("--template", default=str(TEMPLATE))
    parser.add_argument("--debug", action="store_true")
    try:
        args = parser.parse_args(argv)
        if args.period:
            period = period_name(*parse_period(args.period))
            subtitle = f"Данные на {genitive(period)}"
        elif args.quarter and args.year:
            period = period_name(QUARTER_MONTH[args.quarter], args.year)
            subtitle = f"{ROMAN[args.quarter]} квартал {args.year} (данные на {genitive(period)})"
        else:
            raise InputError("укажите --quarter и --year или --period")
        need = plan(args.data, period)
        if need:
            calls = [f'get_datalens_dashboard(url="https://{DASH_URL}", filters={{"Период": "{p}"}}, max_rows=500)'
                     for p in need]
            _write(sys.stdout, json.dumps({"status": "need_data", "periods": need, "save_as": [file_name(p) for p in need],
                                           "calls": calls}, ensure_ascii=False, indent=2) + "\n")
            return 0
        if not args.out:
            raise InputError("укажите --out — путь к .pptx")
        spec, status, checks = build_spec(args.data, period, subtitle)
        render(spec, args.out, Path(args.template))
        Path(args.out).with_suffix(".json").write_text(json.dumps(spec, ensure_ascii=False, indent=1), encoding="utf-8")
        _write(sys.stdout, json.dumps({"status": "ok", "out": args.out, "period": period, "methodology": EDITION,
                                       "slides": status, "checks": checks}, ensure_ascii=False, indent=2) + "\n")
        return 0
    except (InputError, SpecError) as exc:
        _write(sys.stderr, f"Ошибка входных данных: {exc}\n")
        return 2
    except Exception as exc:  # noqa: BLE001
        if "--debug" in (argv or sys.argv):
            traceback.print_exc()
        _write(sys.stderr, f"Непредвиденная ошибка: {exc}\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
