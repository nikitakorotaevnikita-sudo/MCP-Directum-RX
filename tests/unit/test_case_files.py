"""Номенклатура дел: сервис CaseFilesService и тул list_case_files."""

from types import SimpleNamespace

import pytest

from src.mcp_server.app import build_server
from src.services.case_files import CaseFilesService
from tests.unit.mcp_fakes import FakeProvider, call_tool, error_text, payload


def row(id_, index, title, year=2024, long_term=False, **extra):
    return {"Id": id_, "Index": index, "Title": title, "Name": f"{index}. {title}",
            "StartDate": None if long_term else f"{year}-01-01T00:00:00+04:00",
            "EndDate": None if long_term else f"{year}-12-31T00:00:00+04:00", "LongTerm": long_term,
            "Status": "Active", "Location": None, "Note": None,
            "BusinessUnit": {"Id": 68, "Name": "Министерство сельского хозяйства УР"},
            "Department": None, "RegistrationGroup": {"Name": "Приемная"},
            "RetentionPeriod": {"Name": "5 лет", "RetentionPeriod": 5}, **extra}


class Client:
    def __init__(self, rows, years_rows=None):
        self.rows = rows
        self.years_rows = years_rows if years_rows is not None else rows
        self.calls = []

    def query(self, entity_set, **kw):
        self.calls.append((entity_set, kw))
        if kw.get("select") == "StartDate,LongTerm":
            return self.years_rows
        return self.rows[: kw.get("top") or len(self.rows)]


def test_filters_built_from_arguments():
    client = Client([row(1, "01-01", "Приказы")])
    CaseFilesService(client).list(text="акты 'выставленные'", index="02", year=2026, business_unit="сельск",
                                  department="Отдел кадров", limit=10)
    entity_set, kw = client.calls[0]
    f = kw["filter_"]
    assert entity_set == "ICaseFiles"
    assert "Status eq 'Active'" in f
    assert "contains(tolower(Title),'акты') or contains(tolower(Index),'акты')" in f
    assert "contains(tolower(Title),'''выставленные''')" in f  # кавычки экранированы
    assert "startswith(Index,'02')" in f
    assert "LongTerm eq true or (StartDate le 2026-12-31T23:59:59Z" in f
    assert "contains(tolower(BusinessUnit/Name),'сельск')" in f
    assert "contains(tolower(Department/Name),'отдел кадров')" in f
    assert kw["top"] == 11 and kw["orderby"] == "Index"


def test_include_closed_drops_status_filter():
    client = Client([])
    CaseFilesService(client).list(include_closed=True)
    assert "Status" not in (client.calls[0][1]["filter_"] or "")


def test_items_shape():
    client = Client([row(14, "02-06", "Акты выполненных работ выставленные"),
                     row(20, "05-01", "Обращения граждан", long_term=True,
                         Department={"Id": 3, "Name": "Отдел обращений"})])
    res = CaseFilesService(client).list()
    first, second = res["items"]
    assert first == {"id": 14, "index": "02-06", "title": "Акты выполненных работ выставленные",
                     "name": "02-06. Акты выполненных работ выставленные", "start_date": "2024-01-01",
                     "end_date": "2024-12-31", "long_term": False,
                     "business_unit": {"id": 68, "name": "Министерство сельского хозяйства УР"},
                     "department": None, "registration_group": "Приемная", "retention": "5 лет",
                     "retention_years": 5, "location": None, "note": None, "status": "Active"}
    assert second["long_term"] is True and second["start_date"] is None
    assert second["department"] == {"id": 3, "name": "Отдел обращений"}
    assert res["total"] == 2 and not res["truncated"]


def test_empty_year_reports_available_years():
    client = Client([], years_rows=[{"StartDate": "2024-01-01T00:00:00+04:00", "LongTerm": False},
                                    {"StartDate": "2025-01-01T00:00:00+04:00", "LongTerm": False},
                                    {"StartDate": None, "LongTerm": True}])
    res = CaseFilesService(client).list(year=2026)
    assert res["items"] == []
    assert res["available_years"] == [2024, 2025]
    assert "2026" in res["message"] and "2024, 2025" in res["message"]


def test_bad_year_rejected():
    with pytest.raises(ValueError):
        CaseFilesService(Client([])).list(year=1800)


def test_tool_passes_arguments_and_limits():
    seen = {}

    def list_(**kw):
        seen.update(kw)
        return {"items": [], "total": 0, "returned": 0, "truncated": False}

    server = build_server(FakeProvider(SimpleNamespace(case_files=SimpleNamespace(list=list_))))
    result = call_tool(server, "list_case_files", {"text": "обращения", "year": 2026, "limit": 500})
    assert payload(result)["total"] == 0
    assert seen["text"] == "обращения" and seen["year"] == 2026 and seen["limit"] == 200


def test_tool_value_error_is_tool_error():
    def list_(**kw):
        raise ValueError("год вне диапазона")

    server = build_server(FakeProvider(SimpleNamespace(case_files=SimpleNamespace(list=list_))))
    result = call_tool(server, "list_case_files", {"year": 2026})
    assert "год вне диапазона" in error_text(result)
