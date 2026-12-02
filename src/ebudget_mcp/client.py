"""Клиент открытого API budget.gov.ru (ГИИС «Электронный бюджет»). Только чтение, без авторизации.

API реестров: GET /epbs/registry/<набор>/data?pageNum=&pageSize=&filter<поле>=<значение>
- pageSize — не больше 1000; recordCount — всего записей по фильтру;
- фильтр по вложенному полю — через точку (filterbudget.budgetcode). Значение сравнивается как SQL LIKE '%значение%':
  это поиск ПОДСТРОКИ, «_» — любой один символ. Префикс кода бюджета (8 цифр) — дополнить «_» до длины кода:
  «94______» — все бюджеты Удмуртии (а «94%» нашёл бы и 01632494);
- неизвестное поле верхнего уровня API МОЛЧА игнорирует (отдаёт весь набор), неизвестное вложенное — 400.
Поэтому каждый запрос с фильтром сверяется с числом записей без фильтра: совпало — фильтр не сработал, это ошибка.
"""

import logging
import re
import threading
import time
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import quote

import httpx
from mcp.server.mcpserver.exceptions import ToolError

from src.ebudget_mcp.datasets import BY_ID, DATASETS, UNAVAILABLE, Dataset, resolve

logger = logging.getLogger("mcp_ebudget")

MAX_PAGE = 1000
BUDGET_CODE_LEN = 8
FIELD = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)*$")
UNAVAILABLE_MSG = "Портал budget.gov.ru недоступен (нет связи или истёк таймаут). Повторите позже."
CATALOG_TTL = 24 * 3600
RETRIES = 1
RETRY_PAUSE = 2.0
COUNT_TTL = 6 * 3600
# Кеш ответов портала: данные меняются не чаще раза в день, а агент повторяет одни и те же запросы
CACHE_TTL = 3600
CACHE_MAX_ENTRIES = 60
CACHE_MAX_BYTES = 5_000_000
TIMEOUT_MSG = ("Портал budget.gov.ru не ответил за отведённое время: запрос по большому набору выполняется долго. "
               "Сузьте фильтр (регион, ведомство, редакция закона) или повторите позже.")


class EBudgetClient:
    def __init__(self, base_url: str = "https://budget.gov.ru", timeout: float = 180.0, max_rows: int = 10000,
                 transport: httpx.BaseTransport | None = None):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_rows = max_rows
        self.transport = transport
        self._lock = threading.Lock()
        self._catalog: tuple[float, list[dict[str, Any]]] | None = None
        self._totals: dict[str, tuple[float, int | None]] = {}
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}

    # ---------- HTTP ----------

    def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        key = path + "?" + "&".join(f"{k}={v}" for k, v in sorted((params or {}).items()))
        now = time.monotonic()
        with self._lock:
            hit = self._cache.get(key)
            if hit and now - hit[0] < CACHE_TTL:
                return hit[1]
        response = None
        for attempt in range(RETRIES + 1):
            try:
                with httpx.Client(timeout=self.timeout, transport=self.transport,
                                  headers={"User-Agent": "mcp-ebudget/1.0"}) as http:
                    response = http.get(self.base_url + path, params=params)
                break
            except httpx.TimeoutException:
                # портал не успел ответить: тяжёлый запрос по набору в миллионы строк — повтор только удвоит ожидание
                raise ToolError(TIMEOUT_MSG) from None
            except httpx.TransportError:  # обрыв соединения — один повтор
                if attempt == RETRIES:
                    raise ToolError(UNAVAILABLE_MSG) from None
                time.sleep(RETRY_PAUSE)
        if response.status_code == 400:
            raise ToolError("Портал отклонил запрос (400): у набора нет такого поля фильтра или набор не отдаётся "
                            "через API. Проверьте поле в eb_dataset_info.")
        if response.status_code != 200:
            raise ToolError(f"Портал вернул ошибку {response.status_code}.")
        try:
            data = response.json()
        except ValueError:
            raise ToolError("Портал вернул некорректный ответ.") from None
        if not isinstance(data, dict):
            raise ToolError("Портал вернул некорректный ответ.")
        if len(response.content) <= CACHE_MAX_BYTES:
            with self._lock:
                if len(self._cache) >= CACHE_MAX_ENTRIES:
                    self._cache.pop(min(self._cache, key=lambda k: self._cache[k][0]))
                self._cache[key] = (now, data)
        return data

    def _page(self, dataset_id: str, filters: dict[str, str], page: int, size: int) -> dict[str, Any]:
        params: dict[str, Any] = {"pageNum": page, "pageSize": size}
        params.update({f"filter{k}": v for k, v in filters.items()})
        return self._get(f"/epbs/registry/{quote(dataset_id)}/data", params)

    def _total(self, dataset_id: str) -> int | None:
        now = time.monotonic()
        with self._lock:
            cached = self._totals.get(dataset_id)
        if cached and now - cached[0] < COUNT_TTL:
            return cached[1]
        total = self._page(dataset_id, {}, 1, 1).get("recordCount")
        with self._lock:
            self._totals[dataset_id] = (now, total)
        return total

    # ---------- каталог ----------

    def catalog(self) -> list[dict[str, Any]]:
        now = time.monotonic()
        with self._lock:
            if self._catalog and now - self._catalog[0] < CATALOG_TTL:
                return self._catalog[1]
        meta = self._get("/opendata/list.json").get("meta") or []
        items = [{"id": m.get("identifier"), "title": m.get("title")} for m in meta if m.get("identifier")]
        with self._lock:
            self._catalog = (now, items)
        return items

    def search(self, query: str | None, limit: int = 20, include_portal: bool = False) -> dict[str, Any]:
        words = [w for w in re.split(r"\s+", (query or "").lower()) if w]

        def hit(text: str) -> bool:
            return all(w in text.lower() for w in words)

        curated = [self._describe(d) for d in DATASETS
                   if not words or hit(" ".join((d.alias, d.title, d.group, d.note) + d.keywords))]
        result: dict[str, Any] = {"datasets": curated[:limit]}
        unavailable = [{"id": k, "title": v} for k, v in UNAVAILABLE.items() if words and hit(v)]
        if unavailable:
            result["unavailable"] = unavailable
            result["unavailable_note"] = "Эти наборы есть на портале, но через API не отдаются (ответ 400)."
        if include_portal:
            known = {d.id.lower() for d in DATASETS} | {k.lower() for k in UNAVAILABLE}
            portal = [c for c in self.catalog() if c["id"].lower() not in known and (not words or hit(c["title"] or ""))]
            result["portal_other"] = portal[:limit]
            result["portal_note"] = ("Наборы каталога портала вне проверенного списка: передавайте id в eb_query; "
                                     "поля фильтров неизвестны, часть наборов отвечает 400.")
        return result

    @staticmethod
    def _describe(d: Dataset) -> dict[str, Any]:
        return {"dataset": d.alias, "id": d.id, "title": d.title, "group": d.group,
                "region_filter": {"oktmo": "префикс ОКТМО бюджета, Удмуртия — 94",
                                  "subject": "код субъекта РФ, Удмуртия — 18",
                                  "oktmo2": "2 цифры ОКТМО, Удмуртия — 94"}.get(d.region_kind or "") ,
                "sum_fields": list(d.sum_fields), "group_fields": list(d.group_fields), "filters": list(d.filters),
                "note": d.note}

    def _dataset_id(self, name: str) -> tuple[str, Dataset | None]:
        d = resolve(name)
        if d is not None:
            return d.id, d
        key = (name or "").strip()
        if key.upper() in {k.upper() for k in UNAVAILABLE}:
            raise ToolError(f"Набор {key} есть на портале, но через API не отдаётся (ответ 400).")
        if key and any(c["id"].lower() == key.lower() for c in self.catalog()):
            return key, None
        raise ToolError(f"Нет набора «{name}». Найдите код через eb_search_datasets.")

    # ---------- фильтры ----------

    def _filters(self, d: Dataset | None, filters: dict[str, Any] | None, region: str | None) -> dict[str, str]:
        out: dict[str, str] = {}
        for k, v in (filters or {}).items():
            key = str(k).strip()
            if key.startswith("filter"):
                key = key[len("filter"):]
            if not FIELD.match(key):
                raise ToolError(f"Недопустимое имя поля фильтра «{k}»: латиница, цифры, точки.")
            value = str(v).strip()
            if not value:
                raise ToolError(f"Пустое значение фильтра «{k}».")
            out[key] = value
        if region:
            code = str(region).strip()
            if not code.isdigit():
                raise ToolError("region — цифровой код: префикс ОКТМО бюджета (Удмуртия — 94) или код субъекта (18).")
            if d is None or not d.region_filter:
                raise ToolError("У этого набора нет фильтра по региону — используйте filters.")
            if d.region_kind == "oktmo":
                if len(code) > BUDGET_CODE_LEN:
                    raise ToolError("Префикс ОКТМО бюджета — не длиннее 8 цифр.")
                code = code.ljust(BUDGET_CODE_LEN, "_")  # подстрока длины кода = префикс
            out[d.region_filter] = code
        return out

    def _check_applied(self, dataset_id: str, filters: dict[str, str], count: int | None) -> None:
        """Портал молча игнорирует неизвестные поля фильтра. Проверенные поля из каталога не перепроверяем;
        для остальных сравниваем с числом записей без фильтра. Если портал не ответил на запрос без фильтра
        (на наборах в миллионы строк он бывает дольше таймаута) — проверку пропускаем, а не роняем запрос."""
        if not filters or count is None:
            return
        d = BY_ID.get(dataset_id.lower())
        known = set(d.filters) | ({d.region_filter} if d and d.region_filter else set()) | set(d.version_fields) if d else set()
        if all(k in known for k in filters):
            return
        try:
            total = self._total(dataset_id)
        except ToolError:
            logger.warning("filter check skipped: total of %s unavailable", dataset_id)
            return
        if total is not None and count == total and total > 1:
            raise ToolError(f"Фильтр {', '.join(filters)} не сработал: портал вернул весь набор ({total} записей). "
                            "Такого поля у набора нет — посмотрите поля в eb_dataset_info.")

    # ---------- чтение ----------

    def info(self, name: str) -> dict[str, Any]:
        dataset_id, d = self._dataset_id(name)
        page = self._page(dataset_id, {}, 1, 1)
        sample = (page.get("data") or [{}])[0]
        fields = _flatten(sample)
        result = {"id": dataset_id, "record_count": page.get("recordCount"),
                  "fields": [{"path": p, "example": _short(v)} for p, v in list(fields.items())[:80]],
                  "fields_total": len(fields)}
        if d:
            result.update(self._describe(d))
        else:
            meta = next((c for c in self.catalog() if c["id"].lower() == dataset_id.lower()), {})
            result["title"] = meta.get("title")
        return result

    def _read(self, dataset_id: str, f: dict[str, str], limit: int, state: dict[str, Any]):
        """Строки фильтра постранично до limit. Портал может отдавать меньше строк, чем запрошено
        (паспорта нацпроектов — по 10): размер страницы берётся по факту первой страницы."""
        size = min(MAX_PAGE, limit)
        page, seen, count = 1, 0, None
        state.update(count=None, seen=0)
        while seen < limit:
            data = self._page(dataset_id, f, page, size)
            if count is None:
                count = data.get("recordCount")
                self._check_applied(dataset_id, f, count)
                state["count"] = count
            rows = data.get("data") or []
            if not rows:
                break
            if page == 1 and len(rows) < size and count is not None and len(rows) < count:
                size = len(rows)  # портал урезал страницу — дальше листаем его размером
            take = rows[: limit - seen]
            seen += len(take)
            state["seen"] = seen
            for row in take:
                yield row
            if count is not None and seen >= count:
                break
            page += 1

    def query(self, name: str, filters: dict[str, Any] | None = None, region: str | None = None, page: int = 1,
              page_size: int = 20, fields: list[str] | None = None) -> dict[str, Any]:
        dataset_id, d = self._dataset_id(name)
        f = self._filters(d, filters, region)
        size = max(1, min(MAX_PAGE, int(page_size)))
        page = max(1, int(page))
        data = self._page(dataset_id, f, page, size)
        count = data.get("recordCount")
        self._check_applied(dataset_id, f, count)
        raw = data.get("data") or []
        rows = [_project(r, fields) for r in raw]
        effective = size
        if count is not None and raw and len(raw) < size and (page - 1) * size + len(raw) < count:
            effective = len(raw)  # портал отдаёт меньше строк на страницу, чем запрошено
        result = {"dataset": d.alias if d else dataset_id, "filters": f, "record_count": count, "page": page,
                  "page_size": effective, "returned": len(rows),
                  "has_more": count is not None and (page - 1) * effective + len(rows) < count, "items": rows}
        if effective != size:
            result["note"] = (f"Портал отдаёт по {effective} строк на страницу этого набора: листайте page "
                              f"с page_size={effective}.")
        if d and d.unit_field:
            units = sorted({str(_flatten(r).get(d.unit_field) or "") for r in raw} - {""})
            if units:
                result["units"] = units
        return result

    def aggregate(self, name: str, group_by: str | list[str], sum_fields: list[str] | None = None,
                  filters: dict[str, Any] | None = None, region: str | None = None, max_rows: int | None = None,
                  top: int = 30) -> dict[str, Any]:
        dataset_id, d = self._dataset_id(name)
        keys = [group_by] if isinstance(group_by, str) else list(group_by or [])
        if not keys or len(keys) > 3 or not all(FIELD.match(k or "") for k in keys):
            raise ToolError("group_by — путь к полю или список до 3 полей, например "
                            "[\"budget.budgetname\", \"informationset.budgetcycle\"].")
        sums = list(sum_fields) if sum_fields else list(d.sum_fields if d else ())
        for s in sums:
            if not FIELD.match(s):
                raise ToolError(f"Недопустимое поле суммы «{s}».")
        f = self._filters(d, filters, region)
        limit = max(1, min(self.max_rows, int(max_rows or self.max_rows)))
        unit_field = d.unit_field if d else None
        version_fields = list(d.version_fields) if d else []
        groups: dict[tuple, dict[str, Any]] = defaultdict(lambda: {"count": 0, **{s: Decimal(0) for s in sums}})
        versions: dict[tuple, int] = defaultdict(int)
        units: dict[str, int] = defaultdict(int)
        skipped, state = 0, {}
        for row in self._read(dataset_id, f, limit, state):
            flat = _flatten(row)
            key = tuple(str(flat.get(k)) if flat.get(k) not in (None, "") else "—" for k in keys)
            g = groups[key]
            g["count"] += 1
            if unit_field:
                units[str(flat.get(unit_field) or "").strip().upper() or "—"] += 1
            if version_fields:
                versions[tuple(str(flat.get(v) or "") for v in version_fields)] += 1
            for s in sums:
                value = _number(flat.get(s))
                if value is None:
                    skipped += 1 if flat.get(s) not in (None, "") else 0
                else:
                    g[s] += value
        count, seen = state["count"], state["seen"]
        order = sums[0] if sums else "count"
        ranked = sorted(groups.items(), key=lambda kv: kv[1][order], reverse=True)
        totals = {s: float(sum(g[s] for g in groups.values())) for s in sums}
        result = {"dataset": d.alias if d else dataset_id, "filters": f, "group_by": keys, "sum_fields": sums,
                  "record_count": count, "rows_read": seen, "truncated": count is not None and seen < count,
                  "groups_total": len(groups),
                  "totals": {"count": sum(g["count"] for g in groups.values()), **totals},
                  "groups": [{**dict(zip(keys, key)), "count": val["count"], **{s: float(val[s]) for s in sums}}
                             for key, val in ranked[:top]]}
        if unit_field and units:
            result["units"] = {"labels": dict(units), "note": UNIT_NOTE}
        filtered = any(v in f for v in version_fields)
        grouped = bool(version_fields) and set(version_fields) & set(keys)
        if len(versions) > 1 and not filtered and not grouped:
            listed = sorted(versions.items(), key=lambda kv: kv[0], reverse=True)
            result["versions"] = [{**dict(zip(version_fields, k)), "rows": n} for k, n in listed[:20]]
            result["warning"] = (f"Суммы сложены по {len(versions)} версиям ({', '.join(version_fields)}): бюджетные "
                                 "циклы или редакции закона повторяют одни и те же расходы. Отфильтруйте нужную "
                                 "версию (filters) или добавьте её в group_by.")
        if skipped:
            result["non_numeric_values"] = skipped
        return result

    def find_organization(self, name: str | None = None, inn: str | None = None, ogrn: str | None = None,
                          region: str | None = None, page_size: int = 20) -> dict[str, Any]:
        if inn or ogrn:
            filters = {k: v for k, v in (("inn", inn), ("ogrn", ogrn)) if v}
            return self.query("participants", filters, region, 1, page_size, ORG_FIELDS)
        if not region:
            raise ToolError("Укажите ИНН, ОГРН или регион (код субъекта, Удмуртия — 18).")
        if not name:
            return self.query("participants", None, region, 1, page_size, ORG_FIELDS)
        # Портал не ищет по названию — просматриваем организации региона на нашей стороне
        words = [w for w in re.split(r"\s+", name.lower().replace("ё", "е")) if w]
        found, state = [], {}
        for row in self._read("ubpandnubp", self._filters(resolve("participants"), None, region), self.max_rows, state):
            info = row.get("info") or {}
            text = (str(info.get("fullName") or "") + " " + str(info.get("shortName") or "")).lower().replace("ё", "е")
            if all(w in text for w in words):
                found.append(_project(row, ORG_FIELDS))
                if len(found) >= page_size:
                    break
        result = {"dataset": "participants", "filters": {"regioncode": region, "name": name}, "returned": len(found),
                  "scanned": state["seen"], "region_total": state["count"], "items": found}
        if not found:
            result["note"] = "Ничего не найдено: проверьте написание (часть слова, без кавычек) или ищите по ИНН."
        return result


# ---------- преобразования ----------

# Метка единиц (okeiname) в законах о бюджете ненадёжна: редакции с меткой «ТЫС РУБ» фактически в рублях
# (Минцифры УР, 83-РЗ и 43-РЗ: ×1000 дало бы 1,5–1,9 трлн руб.). Суммы не пересчитываются.
UNIT_NOTE = ("Суммы — как на портале, не пересчитаны. Метка единиц в редакциях закона ненадёжна (бывает «ТЫС РУБ» "
             "при суммах в рублях) — сверяйте порядок величин между редакциями.")
ORG_FIELDS = ["info.fullName", "info.shortName", "info.inn", "info.kpp", "info.ogrn", "info.oktmoCode",
              "info.oktmoName", "info.orgTypeName", "info.okopfName", "info.okoguName", "info.ougvName",
              "info.creatorPlaceName", "info.cityName", "info.regDate"]
LIST_LIMIT = 50


def _flatten(obj: Any, prefix: str = "", out: dict[str, Any] | None = None, depth: int = 0) -> dict[str, Any]:
    """Плоский словарь путей. Списки объектов (цели, задачи, финансирование) остаются списками — до 50 элементов."""
    out = {} if out is None else out
    if isinstance(obj, dict) and depth < 4:
        for k, v in obj.items():
            _flatten(v, f"{prefix}.{k}" if prefix else str(k), out, depth + 1)
    elif isinstance(obj, list):
        items = [_compact(x) for x in obj[:LIST_LIMIT]]
        if len(obj) > LIST_LIMIT:
            items.append(f"… ещё {len(obj) - LIST_LIMIT}")
        out[prefix] = items
    else:
        out[prefix] = obj
    return out


def _compact(value: Any, depth: int = 0) -> Any:
    """Вложенный объект без пустых полей и с укороченными строками — чтобы список целей или задач помещался в ответ."""
    if isinstance(value, dict):
        return {k: _compact(v, depth + 1) for k, v in value.items() if v not in (None, "", [], {}) and depth < 4}
    if isinstance(value, list):
        return [_compact(v, depth + 1) for v in value[:LIST_LIMIT]]
    return _short(value, 300)


def _project(row: dict[str, Any], fields: list[str] | None) -> dict[str, Any]:
    flat = _flatten(row)
    if fields:
        result = {}
        for f in fields:
            if f in flat:
                result[f] = flat[f]
            else:  # префикс: «pzsubbudgetlaw» — все вложенные поля
                result.update({k: v for k, v in flat.items() if k.startswith(f + ".")})
        if not result:
            raise ToolError(f"Нет полей {', '.join(fields)}. Есть, например: {', '.join(list(flat)[:15])}")
        return result
    out = {}
    for k, v in flat.items():
        if v in (None, "", []):
            continue
        if isinstance(v, list) and v and isinstance(v[0], dict):
            out[k] = v[:3] + ([f"… всего {len(v)}: запросите поле {k} в fields"] if len(v) > 3 else [])
        else:
            out[k] = _short(v, 300)
    return out


def _short(value: Any, limit: int = 120) -> Any:
    if isinstance(value, str) and len(value) > limit:
        return value[:limit] + "…"
    return value


def _number(value: Any) -> Decimal | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        return Decimal(str(value).replace(" ", "").replace(",", "."))
    except InvalidOperation:
        return None
