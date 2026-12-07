"""Номенклатура дел (справочник «Дела», Sungero.Docflow.CaseFile, OData-набор ICaseFiles).

Дело: индекс, заголовок, период (StartDate–EndDate; у переходящих — LongTerm=true и периода нет), НОР, подразделение,
группа регистрации, срок хранения. Связей «вид документа → дело» в базовом RX нет — подбор дела делает агент
(правила заказчика + заголовки дел). Только чтение.
"""

import builtins
from typing import Any

MAX_LIMIT = 200
SELECT = "Id,Index,Title,Name,StartDate,EndDate,LongTerm,Status,Location,Note"
EXPAND = ("BusinessUnit($select=Id,Name),Department($select=Id,Name),RegistrationGroup($select=Name),"
          "RetentionPeriod($select=Name,RetentionPeriod)")


def _q(value: str) -> str:
    return value.replace("'", "''")


def _date(value: Any) -> str | None:
    return value[:10] if isinstance(value, str) and value else None


def _ref(value: Any) -> dict[str, Any] | None:
    if isinstance(value, dict) and value.get("Id") is not None:
        return {"id": value["Id"], "name": value.get("Name")}
    return None


class CaseFilesService:
    def __init__(self, client: Any):
        self.client = client

    def list(
        self,
        text: str | None = None,
        index: str | None = None,
        year: int | None = None,
        business_unit: str | None = None,
        department: str | None = None,
        include_closed: bool = False,
        limit: int = 100,
    ) -> dict[str, Any]:
        if year is not None and not 1990 <= int(year) <= 2100:
            raise ValueError("year — год в формате ГГГГ (1990–2100)")
        limit = max(1, min(int(limit), MAX_LIMIT))
        parts = []
        if not include_closed:
            parts.append("Status eq 'Active'")
        for word in (text or "").lower().split():
            w = _q(word)
            parts.append(f"(contains(tolower(Title),'{w}') or contains(tolower(Index),'{w}'))")
        if (index or "").strip():
            parts.append(f"startswith(Index,'{_q(index.strip())}')")
        if year is not None:
            parts.append(f"(LongTerm eq true or (StartDate le {year}-12-31T23:59:59Z and "
                         f"(EndDate eq null or EndDate ge {year}-01-01T00:00:00Z)))")
        if (business_unit or "").strip():
            parts.append(f"contains(tolower(BusinessUnit/Name),'{_q(business_unit.strip().lower())}')")
        if (department or "").strip():
            parts.append(f"contains(tolower(Department/Name),'{_q(department.strip().lower())}')")
        rows = self.client.query("ICaseFiles", filter_=" and ".join(parts) or None, select=SELECT, expand=EXPAND,
                                 orderby="Index", top=limit + 1)
        items = [self._item(r) for r in rows[:limit]]
        result: dict[str, Any] = {"items": items, "total": None if len(rows) > limit else len(items),
                                  "returned": len(items), "truncated": len(rows) > limit,
                                  "filters": {k: v for k, v in {"text": text, "index": index, "year": year,
                                                                "business_unit": business_unit,
                                                                "department": department}.items() if v}}
        if not items and year is not None:
            years = self.available_years()
            result["available_years"] = years
            result["message"] = (f"Дел за {year} год нет. Номенклатура есть за: {', '.join(map(str, years))}."
                                 if years else f"Дел за {year} год нет, номенклатура не заполнена.")
        return result

    def available_years(self) -> builtins.list[int]:
        rows = self.client.query("ICaseFiles", select="StartDate,LongTerm", filter_="Status eq 'Active'", top=5000)
        return sorted({int(r["StartDate"][:4]) for r in rows if isinstance(r.get("StartDate"), str) and r["StartDate"]})

    @staticmethod
    def _item(r: dict[str, Any]) -> dict[str, Any]:
        retention = r.get("RetentionPeriod") or {}
        group = r.get("RegistrationGroup") or {}
        return {
            "id": r.get("Id"), "index": r.get("Index"), "title": r.get("Title"), "name": r.get("Name"),
            "start_date": _date(r.get("StartDate")), "end_date": _date(r.get("EndDate")),
            "long_term": bool(r.get("LongTerm")),
            "business_unit": _ref(r.get("BusinessUnit")), "department": _ref(r.get("Department")),
            "registration_group": group.get("Name"),
            "retention": retention.get("Name"), "retention_years": retention.get("RetentionPeriod"),
            "location": r.get("Location"), "note": r.get("Note"), "status": r.get("Status"),
        }
