"""Чтение публичного дашборда Yandex DataLens без браузера: структура, фильтры и данные виджетов.

Те же HTTP-запросы, что делает страница дашборда:
- POST /gateway/root/us/getPublicEntry {"entryId"} — вкладки, виджеты (chartId), селекторы, алиасы параметров;
- POST /charts/api/run {"config", "controlData", "params"} — значения селектора;
- POST /charts/api/run {"id": chartId, "params"} — данные виджета (таблица — head/rows, график — series).
Работает только с публичными дашбордами (доступны без входа). Ходит только на базовый адрес из настроек —
из ссылки пользователя берётся лишь id записи, хост проверяется по списку разрешённых.
"""

import re
from typing import Any
from urllib.parse import urlparse

import httpx
from mcp.server.mcpserver.exceptions import ToolError

UNAVAILABLE = "DataLens недоступен (нет связи с datalens.yandex или истёк таймаут). Повторите позже."
ENTRY_ID = re.compile(r"^[a-z0-9]{13}$")
MAX_ROWS = 500
MAX_TEXT = 2000
MAX_VALUES = 100


def parse_entry_id(value: str, allowed_hosts: set[str]) -> str:
    """Id записи DataLens из ссылки или сам id. Ссылки на другие сайты не принимаются."""
    text = (value or "").strip()
    if ENTRY_ID.match(text):
        return text
    url = urlparse(text if "://" in text else "https://" + text)
    host = (url.hostname or "").lower()
    if host not in allowed_hosts:
        raise ToolError(f"Это не ссылка на DataLens: разрешены {', '.join(sorted(allowed_hosts))}.")
    first = url.path.strip("/").split("/")[0] if url.path.strip("/") else ""
    candidate = first.split("-")[0]
    if not ENTRY_ID.match(candidate):
        raise ToolError("В ссылке нет id дашборда: нужна ссылка вида https://datalens.yandex/<id>.")
    return candidate


class DataLensClient:
    def __init__(self, base_url: str = "https://datalens.yandex", timeout: float = 30.0,
                 transport: httpx.BaseTransport | None = None, allowed_hosts: set[str] | None = None):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.transport = transport
        self.allowed_hosts = allowed_hosts or {urlparse(self.base_url).hostname or "datalens.yandex"}

    # ---------- публичный метод ----------

    def dashboard(self, url: str, filters: dict[str, Any] | None = None, tab: str | None = None,
                  max_rows: int = 100) -> dict[str, Any]:
        entry_id = parse_entry_id(url, self.allowed_hosts)
        max_rows = max(1, min(MAX_ROWS, int(max_rows)))
        with httpx.Client(timeout=self.timeout, transport=self.transport) as http:
            entry = self._entry(http, entry_id)
            tabs = (entry.get("data") or {}).get("tabs") or []
            if not tabs:
                raise ToolError("В дашборде нет вкладок.")
            current = _pick_tab(tabs, tab)
            controls = self._controls(http, current)
            params = _apply_filters(controls, filters or {})
            params = _with_aliases(params, current.get("aliases") or {})
            widgets, texts = [], []
            for item in current.get("items") or []:
                kind, data = item.get("type"), item.get("data") or {}
                if kind == "widget":
                    for widget in data.get("tabs") or []:
                        widgets.append(self._widget(http, widget, params, max_rows))
                elif kind in ("title", "text") and (data.get("text") or "").strip():
                    texts.append(data["text"].strip()[:MAX_TEXT])
        return {
            "entry_id": entry_id,
            "title": (entry.get("key") or "").rsplit("/", 1)[-1] or entry_id,
            "url": f"{self.base_url}/{entry_id}",
            "updated_at": entry.get("updatedAt"),
            "tab": current.get("title"),
            "tabs": [t.get("title") for t in tabs],
            "filters": [{"title": c["title"], "value": c["value"], "values": c["values"][:MAX_VALUES]}
                        for c in controls],
            "widgets": widgets,
            "texts": texts,
        }

    # ---------- запросы ----------

    def _post(self, http: httpx.Client, path: str, body: dict[str, Any]) -> httpx.Response:
        try:
            return http.post(self.base_url + path, json=body)
        except httpx.TransportError:
            raise ToolError(UNAVAILABLE) from None

    def _entry(self, http: httpx.Client, entry_id: str) -> dict[str, Any]:
        response = self._post(http, "/gateway/root/us/getPublicEntry", {"entryId": entry_id})
        if response.status_code in (403, 404):
            raise ToolError(f"Дашборд {entry_id} не найден или не опубликован (DataLens читает только публичные).")
        if response.status_code != 200:
            raise ToolError(f"DataLens вернул ошибку {response.status_code}.")
        entry = _json(response)
        if entry.get("scope") != "dash":
            raise ToolError(f"Запись {entry_id} — не дашборд ({entry.get('scope') or 'неизвестный тип'}).")
        return entry

    def _controls(self, http: httpx.Client, tab: dict[str, Any]) -> list[dict[str, Any]]:
        controls = []
        for item in tab.get("items") or []:
            if item.get("type") == "group_control":
                group = (item.get("data") or {}).get("group") or []
            elif item.get("type") == "control":
                group = [item.get("data") or {}]
            else:
                continue
            for control in group:
                source = control.get("source") or {}
                field = source.get("datasetFieldId") or source.get("fieldName") or source.get("param")
                if not field:
                    continue
                default = (control.get("defaults") or {}).get(field)
                controls.append({
                    "title": control.get("title") or field,
                    "field": field,
                    "operation": (source.get("operation") or "EQ").lower(),
                    "multi": bool(source.get("multiselectable")),
                    "value": _strip_ops(default if default is not None else source.get("defaultValue")),
                    "values": self._control_values(http, item, control, tab) if source.get("elementType") == "select" else [],
                })
        return controls

    def _control_values(self, http, item, control, tab) -> list[str]:
        body = {"config": {"data": {"shared": control}, "meta": {"stype": "control_dash"}},
                "controlData": {"id": control.get("id"), "widgetId": item.get("id"), "tabId": tab.get("id")},
                "params": {}}
        response = self._post(http, "/charts/api/run", body)
        if response.status_code != 200:
            return []
        values = []
        for scheme in _json(response).get("uiScheme") or []:
            for option in scheme.get("content") or []:
                value = option.get("value") if isinstance(option, dict) else option
                if value is not None and str(value) not in values:
                    values.append(str(value))
        return values

    def _widget(self, http, widget: dict[str, Any], params: dict[str, Any], max_rows: int) -> dict[str, Any]:
        title = widget.get("title") or widget.get("chartId")
        response = self._post(http, "/charts/api/run", {"id": widget.get("chartId"), "params": params})
        if response.status_code != 200:
            message = ((_safe_json(response).get("error") or {}).get("message") or f"ошибка {response.status_code}")
            return {"title": title, "error": f"Виджет не загрузился: {str(message)[:200]}"}
        result = _json(response)
        return {"title": title, **_normalize(result.get("type") or "", result.get("data"), max_rows)}


# ---------- разбор ----------

def _json(response: httpx.Response) -> dict[str, Any]:
    data = _safe_json(response)
    if not data:
        raise ToolError("DataLens вернул некорректный ответ.")
    return data


def _safe_json(response: httpx.Response) -> dict[str, Any]:
    try:
        data = response.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _pick_tab(tabs: list[dict[str, Any]], name: str | None) -> dict[str, Any]:
    if not name:
        return tabs[0]
    wanted = name.strip().lower()
    for tab in tabs:
        if wanted in ((tab.get("title") or "").lower(), (tab.get("id") or "").lower()):
            return tab
    raise ToolError(f"Нет вкладки «{name}». Вкладки: {', '.join(t.get('title') or '' for t in tabs)}.")


def _strip_ops(value: Any) -> list[str]:
    values = value if isinstance(value, list) else [] if value in (None, "") else [value]
    return [re.sub(r"^__[a-z]+_", "", str(v)) for v in values]


def _apply_filters(controls: list[dict[str, Any]], filters: dict[str, Any]) -> dict[str, list[str]]:
    by_title = {c["title"].strip().lower(): c for c in controls}
    for name, value in filters.items():
        control = by_title.get(str(name).strip().lower())
        if control is None:
            known = ", ".join(c["title"] for c in controls) or "фильтров нет"
            raise ToolError(f"Нет фильтра «{name}». Фильтры дашборда: {known}.")
        wanted = [str(v) for v in value] if isinstance(value, list) else [str(value)]
        if control["values"]:
            lookup = {v.lower(): v for v in control["values"]}
            missing = [v for v in wanted if v.strip().lower() not in lookup]
            if missing:
                raise ToolError(f"Фильтр «{control['title']}»: нет значения «{missing[0]}». Доступны: "
                                f"{', '.join(control['values'][:40])}.")
            wanted = [lookup[v.strip().lower()] for v in wanted]
        if len(wanted) > 1 and not control["multi"]:
            raise ToolError(f"Фильтр «{control['title']}» принимает одно значение.")
        control["value"] = wanted
    return {c["field"]: [f"__{c['operation']}_{v}" for v in c["value"]] for c in controls if c["value"]}


def _with_aliases(params: dict[str, list[str]], aliases: dict[str, Any]) -> dict[str, list[str]]:
    result = dict(params)
    for groups in aliases.values():
        for group in groups or []:
            value = next((params[name] for name in group if name in params), None)
            if value is not None:
                for name in group:
                    result.setdefault(name, value)
    return result


def _normalize(kind: str, data: Any, max_rows: int) -> dict[str, Any]:
    if not data:
        return {"kind": "empty", "note": "Нет данных при выбранных фильтрах."}
    if isinstance(data, dict) and "head" in data and "rows" in data:
        columns = [h.get("name") or h.get("id") for h in data.get("head") or []]
        rows = [[_cell(c) for c in (row.get("cells") or [])] for row in data.get("rows") or []]
        return {"kind": "table", "columns": columns, "rows": rows[:max_rows], "rows_total": len(rows),
                "truncated": len(rows) > max_rows}
    if isinstance(data, dict) and isinstance(data.get("series"), dict):
        return {"kind": "chart", "series": _d3_series(data)[:20]}
    if isinstance(data, dict) and isinstance(data.get("graphs"), list):
        return {"kind": "chart", "series": _hc_series(data)[:20]}
    return {"kind": "other", "type": kind, "note": "Формат виджета не разобран (не таблица и не график)."}


def _cell(cell: dict[str, Any]) -> Any:
    value = cell.get("value")
    if isinstance(value, (dict, list)):
        return cell.get("formattedValue") or str(value)[:200]
    return value


def _categories(axis: Any) -> list[Any] | None:
    axes = axis if isinstance(axis, list) else [axis] if isinstance(axis, dict) else []
    for a in axes:
        if isinstance(a, dict) and a.get("categories"):
            return a["categories"]
    return None


def _d3_series(data: dict[str, Any]) -> list[dict[str, Any]]:
    x_cats, y_cats = _categories(data.get("xAxis")), _categories(data.get("yAxis"))
    series = []
    for s in (data.get("series") or {}).get("data") or []:
        points = []
        for p in s.get("data") or []:
            if not isinstance(p, dict):
                continue
            if y_cats is not None and isinstance(p.get("y"), int) and 0 <= p["y"] < len(y_cats):
                points.append({"category": y_cats[p["y"]], "value": p.get("x")})
            elif x_cats is not None and isinstance(p.get("x"), int) and 0 <= p["x"] < len(x_cats):
                points.append({"category": x_cats[p["x"]], "value": p.get("y")})
            else:
                points.append({"category": p.get("label") if "x" not in p else p.get("x"), "value": p.get("y")})
        series.append({"name": s.get("title") or s.get("name") or s.get("id"), "points": points[:MAX_ROWS]})
    return series


def _hc_series(data: dict[str, Any]) -> list[dict[str, Any]]:
    cats = data.get("categories") or []
    series = []
    for g in data.get("graphs") or []:
        points = []
        for i, p in enumerate(g.get("data") or []):
            value = p.get("y") if isinstance(p, dict) else p
            category = cats[i] if i < len(cats) else (p.get("x") if isinstance(p, dict) else i)
            points.append({"category": category, "value": value})
        series.append({"name": g.get("title") or g.get("name"), "points": points[:MAX_ROWS]})
    return series
