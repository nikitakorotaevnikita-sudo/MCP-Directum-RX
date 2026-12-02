"""Клиент открытого API budget.gov.ru (ГИИС «Электронный бюджет»). Только чтение, без авторизации.

API реестров: GET /epbs/registry/<набор>/data?pageNum=&pageSize=&filter<поле>=<значение>
- pageSize — не больше 1000; recordCount — всего записей по фильтру;
- фильтр по вложенному полю — через точку (filterbudget.budgetcode). Значение сравнивается как SQL LIKE '%значение%':
  это поиск ПОДСТРОКИ, «_» — любой один символ. Префикс кода бюджета (8 цифр) — дополнить «_» до длины кода:
  «94______» — все бюджеты Удмуртии (а «94%» нашёл бы и 01632494);
- неизвестное поле верхнего уровня API МОЛЧА игнорирует (отдаёт весь набор), неизвестное вложенное — 400.
Поэтому каждый запрос с фильтром сверяется с числом записей без фильтра: совпало — фильтр не сработал, это ошибка.
"""

import re
import threading
import time
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import quote

import httpx
from mcp.server.mcpserver.exceptions import ToolError

from src.ebudget_mcp.datasets import DATASETS, UNAVAILABLE, Dataset, resolve

MAX_PAGE = 1000
BUDGET_CODE_LEN = 8
FIELD = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)*$")
UNAVAILABLE_MSG = "Портал budget.gov.ru недоступен (нет связи или истёк таймаут). Повторите позже."
CATALOG_TTL = 24 * 3600
COUNT_TTL = 6 * 3600


class EBudgetClient:
    def __init__(self, base_url: str = "https://budget.gov.ru", timeout: float = 60.0, max_rows: int = 10000,
                 transport: httpx.BaseTransport | None = None):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_rows = max_rows
        self.transport = transport
        self._lock = threading.Lock()
        self._catalog: tuple[float, list[dict[str, Any]]] | None = None
        self._totals: dict[str, tuple[float, int | None]] = {}

    # ---------- HTTP ----------

    def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            with httpx.Client(timeout=self.timeout, transport=self.transport,
                              headers={"User-Agent": "mcp-ebudget/1.0"}) as http:
                response = http.get(self.base_url + path, params=params)
        except httpx.TransportError:
            raise ToolError(UNAVAILABLE_MSG) from None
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
        if not filters or count is None:
            return
        total = self._total(dataset_id)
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

    def query(self, name: str, filters: dict[str, Any] | None = None, region: str | None = None, page: int = 1,
              page_size: int = 20, fields: list[str] | None = None) -> dict[str, Any]:
        dataset_id, d = self._dataset_id(name)
        f = self._filters(d, filters, region)
        size = max(1, min(MAX_PAGE, int(page_size)))
        data = self._page(dataset_id, f, max(1, int(page)), size)
        count = data.get("recordCount")
        self._check_applied(dataset_id, f, count)
        rows = [_project(r, fields) for r in data.get("data") or []]
        return {"dataset": d.alias if d else dataset_id, "filters": f, "record_count": count, "page": int(page),
                "page_size": size, "returned": len(rows),
                "has_more": count is not None and int(page) * size < count, "items": rows}

    def aggregate(self, name: str, group_by: str, sum_fields: list[str] | None = None, filters: dict[str, Any] | None = None,
                  region: str | None = None, max_rows: int | None = None, top: int = 30) -> dict[str, Any]:
        dataset_id, d = self._dataset_id(name)
        if not FIELD.match(group_by or ""):
            raise ToolError("group_by — путь к полю, например budget.budgetname.")
        sums = list(sum_fields) if sum_fields else list(d.sum_fields if d else ())
        for s in sums:
            if not FIELD.match(s):
                raise ToolError(f"Недопустимое поле суммы «{s}».")
        f = self._filters(d, filters, region)
        limit = max(1, min(self.max_rows, int(max_rows or self.max_rows)))
        groups: dict[str, dict[str, Any]] = defaultdict(lambda: {"count": 0, **{s: Decimal(0) for s in sums}})
        seen, page, count, skipped = 0, 1, None, 0
        size = min(MAX_PAGE, limit)  # pageNum — смещение в страницах, поэтому размер страницы постоянный
        while seen < limit:
            data = self._page(dataset_id, f, page, size)
            if count is None:
                count = data.get("recordCount")
                self._check_applied(dataset_id, f, count)
            page_rows = data.get("data") or []
            rows = page_rows[: limit - seen]
            for row in rows:
                flat = _flatten(row)
                key = flat.get(group_by)
                g = groups[str(key) if key not in (None, "") else "—"]
                g["count"] += 1
                for s in sums:
                    value = _number(flat.get(s))
                    if value is None:
                        skipped += 1 if flat.get(s) not in (None, "") else 0
                    else:
                        g[s] += value
            seen += len(rows)
            if len(page_rows) < size or (count is not None and seen >= count):
                break
            page += 1
        order = sums[0] if sums else "count"
        ranked = sorted(groups.items(), key=lambda kv: kv[1][order], reverse=True)
        totals = {s: float(sum(g[s] for g in groups.values())) for s in sums}
        return {"dataset": d.alias if d else dataset_id, "filters": f, "group_by": group_by, "sum_fields": sums,
                "record_count": count, "rows_read": min(seen, count or seen),
                "truncated": count is not None and seen < count, "groups_total": len(groups),
                "totals": {"count": sum(g["count"] for g in groups.values()), **totals},
                "groups": [{"group": k, "count": v["count"], **{s: float(v[s]) for s in sums}} for k, v in ranked[:top]],
                **({"non_numeric_values": skipped} if skipped else {})}


# ---------- преобразования ----------

def _flatten(obj: Any, prefix: str = "", out: dict[str, Any] | None = None, depth: int = 0) -> dict[str, Any]:
    out = {} if out is None else out
    if isinstance(obj, dict) and depth < 4:
        for k, v in obj.items():
            _flatten(v, f"{prefix}.{k}" if prefix else str(k), out, depth + 1)
    elif isinstance(obj, list):
        out[prefix] = f"[список: {len(obj)}]" if obj and isinstance(obj[0], (dict, list)) else obj[:20]
    else:
        out[prefix] = obj
    return out


def _project(row: dict[str, Any], fields: list[str] | None) -> dict[str, Any]:
    flat = _flatten(row)
    if fields:
        missing = [f for f in fields if f not in flat]
        result = {f: flat.get(f) for f in fields if f in flat}
        if missing and not result:
            raise ToolError(f"Нет полей {', '.join(missing)}. Есть, например: {', '.join(list(flat)[:15])}")
        return result
    return {k: _short(v, 300) for k, v in flat.items() if v not in (None, "", [])}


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
