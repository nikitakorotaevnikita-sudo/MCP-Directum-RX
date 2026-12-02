"""mcpEBudget: клиент открытого API budget.gov.ru и MCP-тулы — на поддельном портале, без сети."""

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from src.ebudget_mcp.client import EBudgetClient
from src.ebudget_mcp.config import EBudgetSettings
from src.ebudget_mcp.server import build_server
from tests.unit.mcp_fakes import call_tool, error_text, list_tools, payload

SUBS = "7710168360-SUBSULFLIPBSMO"
NP = "7710168360-NPPASSPORT"
VSR = "7710568760-PRBUDLAWSUBMOVSR"
NP_ROWS = [{"codeproject": c, "name": n, "tasks": [{"taskname": f"Задача {i}", "taskcode": str(i), "empty": ""} for i in range(5)],
            "finsupports": [{"fo2025": "150.5", "finsrcname": "Федеральный бюджет"}]}
           for c, n in (("A", "Культура"), ("D", "Цифровая экономика"), ("Ц", "Экономика данных"))]


def vsr(law, date, unit, total, kcsr):
    return {"budget": {"budgetcode": "94000000", "budgetname": "бюджет УР"}, "kvsr": {"name": "МИНЦИФРЫ"},
            "kcsr": {"name": kcsr}, "pzsubbudgetlaw": {"budlawnumber": law, "datelawproject": date, "okeiname": unit},
            "sumnextyear": total, "sumfirstyearplper": "0", "sumsecondyearplper": "0"}


VSR_ROWS = [vsr("66-РЗ", "2026-09-29", "РУБ", "2000", "ИТ"), vsr("66-РЗ", "2026-09-29", "РУБ", "96", "Связь"),
            vsr("43-РЗ", "2026-06-23", "ТЫС РУБ", "1900", "ИТ")]


def row(code, name, kvsr, s1, s2="0", cycle="2026"):
    return {"budget": {"budgetcode": code, "budgetname": name}, "kvsr": {"code": "1", "name": kvsr},
            "informationset": {"budgetcycle": cycle},
            "sumnextyear": s1, "sumfirstyearplper": s2, "sumsecondyearplper": "", "subsidies": "x"}


ROWS = [row("94701000", "Бюджет г. Ижевска", "Минфин", "100.50"), row("94701000", "Бюджет г. Ижевска", "Минфин", "200"),
        row("94730000", "Бюджет Глазова", "Управление", "50"), row("57728000", "Осинский округ", "Управление", "999")]
PARTICIPANTS = [{"id": "1", "info": {"fullName": "МИНИСТЕРСТВО ЦИФРОВОГО РАЗВИТИЯ УР", "inn": "1831090630", "ogrn": "1", "regioncode": "18"}},
                {"id": "2", "info": {"fullName": "ПЕРМЬ", "inn": "5900000000", "ogrn": "2", "regioncode": "59"}}]


class Portal:
    def __init__(self):
        self.calls = []

    def __call__(self, request: httpx.Request):
        p = dict(request.url.params)
        self.calls.append((request.url.path, p))
        if request.url.path == "/opendata/list.json":
            return httpx.Response(200, json={"meta": [{"identifier": SUBS, "title": "Субсидии МО"},
                                                      {"identifier": "7710568760-OKER", "title": "Классификатор экономических регионов"}]})
        dataset = request.url.path.split("/")[3]
        if dataset == "bad":
            return httpx.Response(400)
        rows = {SUBS: ROWS, "ubpandnubp": PARTICIPANTS, "7710568760-OKER": [{"code": "1"}],
                NP: NP_ROWS, VSR: VSR_ROWS}.get(dataset)
        if rows is None:
            return httpx.Response(400)
        for key, value in p.items():
            if not key.startswith("filter"):
                continue
            path = key[len("filter"):]
            if path in ("budget.budgetcode",):
                rows = [r for r in rows if _match(r["budget"]["budgetcode"], value)]
            elif path == "informationset.budgetcycle":
                rows = [r for r in rows if r["informationset"]["budgetcycle"] == value]
            elif path == "codeproject":
                rows = [r for r in rows if r["codeproject"] == value]
            elif path in ("inn", "regioncode", "ogrn"):
                rows = [r for r in rows if r["info"][path] == value]
            elif "." in path:
                return httpx.Response(400)
            # неизвестное поле верхнего уровня — портал молча игнорирует
        size, page = int(p.get("pageSize", 10)), int(p.get("pageNum", 1))
        if dataset == NP:
            size = min(size, 2)  # как портал с паспортами нацпроектов: урезает страницу
        return httpx.Response(200, json={"recordCount": len(rows), "pageNum": page, "pageSize": size,
                                         "data": rows[(page - 1) * size: page * size]})


def _match(value, pattern):
    # как портал: SQL LIKE '%pattern%' — подстрока, «_» — любой символ
    import re
    return re.search(re.escape(pattern).replace("_", "."), value) is not None


@pytest.fixture
def portal():
    return Portal()


@pytest.fixture
def client(portal):
    return EBudgetClient("https://budget.gov.ru", transport=httpx.MockTransport(portal), max_rows=10000)


def test_query_by_region_uses_oktmo_prefix(client, portal):
    result = client.query("subsidies_mo", region="94", fields=["budget.budgetname", "sumnextyear"])
    assert result["record_count"] == 3 and result["filters"] == {"budget.budgetcode": "94______"}
    assert result["items"][0] == {"budget.budgetname": "Бюджет г. Ижевска", "sumnextyear": "100.50"}
    assert ("filterbudget.budgetcode", "94______") in portal.calls[0][1].items()


def test_region_prefix_does_not_match_inside_code(client):
    # «94%» на портале — подстрока: нашёл бы 01632494. Клиент шлёт «94______» — только префикс
    ROWS.append(row("01632494", "Сельсовет Алтайского края", "Управление", "7"))
    client._totals.clear()
    client._cache.clear()
    try:
        result = client.query("subsidies_mo", region="94")
        assert result["record_count"] == 3
    finally:
        ROWS.pop()
    with pytest.raises(ToolError, match="8 цифр"):
        client.query("subsidies_mo", region="947010001")


def test_ignored_filter_is_an_error(client):
    with pytest.raises(ToolError, match="не сработал"):
        client.query("subsidies_mo", filters={"budgetcode": "94701000"})


def test_bad_nested_field_400(client):
    with pytest.raises(ToolError, match="400"):
        client.query("subsidies_mo", filters={"lawbudget.code": "1"})


def test_invalid_filter_name_and_region(client):
    with pytest.raises(ToolError, match="Недопустимое"):
        client.query("subsidies_mo", filters={"a b": "1"})
    with pytest.raises(ToolError, match="нет фильтра по региону"):
        client.query("agreements", region="94")
    with pytest.raises(ToolError, match="цифровой код"):
        client.query("subsidies_mo", region="Удмуртия")


def test_aggregate_pages_and_sums(client, portal):
    result = client.aggregate("subsidies_mo", "budget.budgetname", region="94", max_rows=2)
    # лимит 2 строки: прочитана одна страница из 2 строк, truncated
    assert result["rows_read"] == 2 and result["truncated"] is True
    assert result["groups"][0] == {"budget.budgetname": "Бюджет г. Ижевска", "count": 2, "sumnextyear": 300.5,
                                   "sumfirstyearplper": 0.0, "sumsecondyearplper": 0.0}

    full = client.aggregate("subsidies_mo", "kvsr.name", ["sumnextyear"], region="94")
    assert full["truncated"] is False and full["totals"] == {"count": 3, "sumnextyear": 350.5}
    assert [g["kvsr.name"] for g in full["groups"]] == ["Минфин", "Управление"]


def test_aggregate_pages_constant_size(portal):
    c = EBudgetClient(transport=httpx.MockTransport(portal), max_rows=10000)
    import src.ebudget_mcp.client as mod
    old = mod.MAX_PAGE
    mod.MAX_PAGE = 2
    try:
        result = c.aggregate("subsidies_mo", "budget.budgetcode", ["sumnextyear"])
    finally:
        mod.MAX_PAGE = old
    assert result["rows_read"] == 4 and result["totals"]["sumnextyear"] == 1349.5
    pages = [(p["pageNum"], p["pageSize"]) for path, p in portal.calls if path.endswith("/data") and p.get("pageSize") == "2"]
    assert pages == [("1", "2"), ("2", "2")]


def test_search_and_unavailable(client):
    found = client.search("субсидии")
    assert {d["dataset"] for d in found["datasets"]} >= {"subsidies_mo", "subsidies_fb", "agreements"}
    np = client.search("национальным проектам")
    assert np["unavailable"] and "OUTLAYNP" in np["unavailable"][0]["id"]
    portal = client.search("экономических", include_portal=True)
    assert portal["portal_other"] == [{"id": "7710568760-OKER", "title": "Классификатор экономических регионов"}]
    with pytest.raises(ToolError, match="через API не отдаётся"):
        client.query("7710568760-OUTLAYNP")
    with pytest.raises(ToolError, match="Нет набора"):
        client.query("nonexistent")


def test_info_lists_field_paths(client):
    info = client.info("subsidies_mo")
    paths = [f["path"] for f in info["fields"]]
    assert "budget.budgetcode" in paths and info["record_count"] == 4 and info["dataset"] == "subsidies_mo"


def test_network_error():
    def boom(request):
        raise httpx.ConnectError("x")
    with pytest.raises(ToolError, match="недоступен"):
        EBudgetClient(transport=httpx.MockTransport(boom)).query("subsidies_mo")


def test_tools(client):
    server = build_server(client)
    tools = {t.name: t for t in list_tools(server)}
    assert set(tools) == {"eb_search_datasets", "eb_dataset_info", "eb_query", "eb_aggregate", "eb_find_organization"}
    assert all(t.annotations.read_only_hint for t in tools.values())

    found = payload(call_tool(server, "eb_find_organization", {"name": "цифрового развития", "region": "18"}))
    assert found["returned"] == 1 and found["items"][0]["info.inn"] == "1831090630" and found["scanned"] == 1
    org = payload(call_tool(server, "eb_find_organization", {"inn": "1831090630"}))
    assert org["record_count"] == 1 and org["items"][0]["info.fullName"] == "МИНИСТЕРСТВО ЦИФРОВОГО РАЗВИТИЯ УР"
    assert "ИНН" in error_text(call_tool(server, "eb_find_organization", {"inn": "18-31"}))
    assert "Укажите" in error_text(call_tool(server, "eb_find_organization", {}))

    agg = payload(call_tool(server, "eb_aggregate", {"dataset": "subsidies_mo", "group_by": ["budget.budgetname"], "region": "94"}))
    assert agg["groups_total"] == 2


def test_settings_defaults():
    s = EBudgetSettings()
    assert s.EB_PORT == 8030 and s.EB_MAX_ROWS == 10000 and s.key is None


def test_capped_page_has_more_and_aggregate_reads_all(client):
    page1 = client.query("np_passports", fields=["codeproject", "name"], page_size=20)
    assert page1["returned"] == 2 and page1["page_size"] == 2 and page1["has_more"] is True and "note" in page1
    agg = client.aggregate("np_passports", ["name"])
    assert agg["rows_read"] == 3 and agg["truncated"] is False


def test_nested_lists_are_returned(client):
    r = client.query("np_passports", filters={"codeproject": "Ц"}, fields=["name", "tasks", "finsupports"])
    item = r["items"][0]
    assert item["tasks"][0] == {"taskname": "Задача 0", "taskcode": "0"}  # пустые поля убраны
    assert item["finsupports"] == [{"fo2025": "150.5", "finsrcname": "Федеральный бюджет"}]
    default = client.query("np_passports", filters={"codeproject": "D"})["items"][0]
    assert len(default["tasks"]) == 4 and "запросите поле tasks" in default["tasks"][-1]


def test_versions_warning_and_two_field_grouping(client):
    mixed = client.aggregate("subsidies_mo", ["budget.budgetname"], region="94")
    assert "warning" not in mixed  # в фикстуре один цикл
    ROWS.append(row("94000000", "бюджет УР", "Минфин", "10", cycle="2025"))
    client._totals.clear()
    client._cache.clear()
    try:
        mixed = client.aggregate("subsidies_mo", ["budget.budgetname"], region="94")
        assert "warning" in mixed and {v["informationset.budgetcycle"] for v in mixed["versions"]} == {"2025", "2026"}
        one = client.aggregate("subsidies_mo", ["budget.budgetname"], region="94",
                               filters={"informationset.budgetcycle": "2026"})
        assert "warning" not in one
        two = client.aggregate("subsidies_mo", ["budget.budgetname", "informationset.budgetcycle"], region="94")
        assert "warning" not in two and {"budget.budgetname", "informationset.budgetcycle"} <= set(two["groups"][0])
    finally:
        ROWS.pop()
    with pytest.raises(ToolError, match="до 3 полей"):
        client.aggregate("subsidies_mo", ["a", "b", "c", "d"])


def test_law_units_reported_not_converted(client):
    r = client.aggregate("region_law_vsr", ["pzsubbudgetlaw.budlawnumber"], ["sumnextyear"])
    assert {g["pzsubbudgetlaw.budlawnumber"]: g["sumnextyear"] for g in r["groups"]} == {"66-РЗ": 2096.0, "43-РЗ": 1900.0}
    assert r["units"]["labels"] == {"РУБ": 2, "ТЫС РУБ": 1} and "ненадёжна" in r["units"]["note"]


def test_find_organization_by_name_needs_region(client):
    with pytest.raises(ToolError, match="регион"):
        client.find_organization(name="цифрового")
    none = client.find_organization(name="несуществующее", region="18")
    assert none["returned"] == 0 and "note" in none


def test_timeout_is_reported_without_retry():
    calls = []

    def slow(request):
        calls.append(1)
        raise httpx.ReadTimeout("timed out")
    with pytest.raises(ToolError, match="не ответил"):
        EBudgetClient(transport=httpx.MockTransport(slow)).query("subsidies_mo")
    assert len(calls) == 1


def test_responses_are_cached(client, portal):
    client.query("subsidies_mo", region="94")
    before = len(portal.calls)
    client.query("subsidies_mo", region="94")
    assert len(portal.calls) == before
