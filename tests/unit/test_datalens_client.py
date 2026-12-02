import json

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from src.services.datalens_client import DataLensClient, parse_entry_id

ENTRY = {
    "entryId": "z40vdkqhyf04m", "scope": "dash", "key": "Users/x/ИОГВ/Рейтинг ИОГВ",
    "updatedAt": "2026-11-14T11:41:40.614Z",
    "data": {"tabs": [
        {"id": "Y7", "title": "Вкладка 1",
         "aliases": {"default": [["period_jxse", "period_gff5"]]},
         "items": [
             {"id": "OV", "type": "group_control", "data": {"group": [
                 {"id": "9N", "title": "Период",
                  "source": {"elementType": "select", "operation": "EQ", "multiselectable": False,
                             "datasetFieldId": "period_gff5", "defaultValue": ["Сентябрь 2026"]},
                  "defaults": {"period_gff5": ["__eq_Сентябрь 2026"]}}]}},
             {"id": "w1", "type": "widget", "data": {"tabs": [{"chartId": "tab1chart", "title": "Сводный рейтинг"}]}},
             {"id": "w2", "type": "widget", "data": {"tabs": [{"chartId": "bar1chart", "title": "МСЗУ"}]}},
             {"id": "t1", "type": "title", "data": {"text": "Сводный рейтинг"}},
             {"id": "x1", "type": "text", "data": {"text": "#|\n|| **Критерий** | **Балл** ||\n|#"}},
             {"id": "x2", "type": "text", "data": {"text": ""}},
         ]},
        {"id": "Z1", "title": "Вкладка 2", "aliases": {}, "items": []},
    ]},
}
CONTROL = {"uiScheme": [{"label": "Период", "content": [
    {"title": "Август 2026", "value": "Август 2026"}, {"title": "Сентябрь 2026", "value": "Сентябрь 2026"}]}]}
TABLE = {"type": "table_wizard_node", "data": {
    "head": [{"id": "name", "name": "Наименование ведомства", "type": "text"},
             {"id": "score", "name": "Итоговый рейтинг", "type": "number"}],
    "rows": [{"cells": [{"value": "Министерство культуры", "fieldId": "name"},
                        {"value": 4.25, "formattedValue": "4,3", "fieldId": "score"}]},
             {"cells": [{"value": "Минтранс", "fieldId": "name"}, {"value": 5, "fieldId": "score"}]}]}}
BARS = {"type": "d3_wizard_node", "data": {
    "series": {"data": [{"id": "K1", "title": "K1", "data": [{"x": 1.2, "y": 0}, {"x": 0.9, "y": 1}]}]},
    "xAxis": {"type": "linear"}, "yAxis": [{"type": "category", "categories": ["Минкультуры", "Минтранс"]}]}}


def make_client(calls, entry=ENTRY, chart_error=None):
    def handler(request: httpx.Request):
        body = json.loads(request.content or b"{}")
        calls.append((request.url.path, body))
        if request.url.path.endswith("/getPublicEntry"):
            if body.get("entryId") != "z40vdkqhyf04m":
                return httpx.Response(404, json={"message": "Not found"})
            return httpx.Response(200, json=entry)
        if request.url.path.endswith("/charts/api/run"):
            if "controlData" in body:
                return httpx.Response(200, json=CONTROL)
            if body["id"] == chart_error:
                return httpx.Response(500, json={"error": {"message": "boom"}})
            return httpx.Response(200, json=TABLE if body["id"] == "tab1chart" else BARS)
        return httpx.Response(404)

    return DataLensClient("https://datalens.yandex", transport=httpx.MockTransport(handler))


@pytest.mark.parametrize("value", [
    "https://datalens.yandex/z40vdkqhyf04m",
    "https://datalens.yandex/z40vdkqhyf04m?state=9f88be4e144&tab=Y7",
    "datalens.yandex/z40vdkqhyf04m-reyting",
    "z40vdkqhyf04m",
])
def test_parse_entry_id(value):
    assert parse_entry_id(value, {"datalens.yandex"}) == "z40vdkqhyf04m"


@pytest.mark.parametrize("value", ["https://evil.example/z40vdkqhyf04m", "https://datalens.yandex/", "что-то"])
def test_parse_entry_id_rejects(value):
    with pytest.raises(ToolError):
        parse_entry_id(value, {"datalens.yandex"})


def test_dashboard_defaults_tables_and_series():
    calls = []
    result = make_client(calls).dashboard("https://datalens.yandex/z40vdkqhyf04m")

    assert result["title"] == "Рейтинг ИОГВ"
    assert result["tab"] == "Вкладка 1" and result["tabs"] == ["Вкладка 1", "Вкладка 2"]
    assert result["filters"] == [{"title": "Период", "value": ["Сентябрь 2026"],
                                  "values": ["Август 2026", "Сентябрь 2026"]}]
    table, bars = result["widgets"]
    assert table["title"] == "Сводный рейтинг" and table["kind"] == "table"
    assert table["columns"] == ["Наименование ведомства", "Итоговый рейтинг"]
    assert table["rows"][0] == ["Министерство культуры", 4.25]
    assert bars["kind"] == "chart"
    assert bars["series"] == [{"name": "K1", "points": [{"category": "Минкультуры", "value": 1.2},
                                                         {"category": "Минтранс", "value": 0.9}]}]
    assert result["texts"] == ["Сводный рейтинг", "#|\n|| **Критерий** | **Балл** ||\n|#"]
    run = [b for p, b in calls if p.endswith("/run") and "id" in b]
    # фильтр передан с алиасами — графики других датасетов тоже отфильтрованы
    assert run[0]["params"] == {"period_gff5": ["__eq_Сентябрь 2026"], "period_jxse": ["__eq_Сентябрь 2026"]}


def test_dashboard_filter_by_title():
    calls = []
    make_client(calls).dashboard("z40vdkqhyf04m", filters={"период": "Август 2026"})
    run = [b for p, b in calls if p.endswith("/run") and "id" in b]
    assert run[0]["params"]["period_gff5"] == ["__eq_Август 2026"]


def test_dashboard_unknown_filter_value_lists_values():
    with pytest.raises(ToolError, match="Август 2026"):
        make_client([]).dashboard("z40vdkqhyf04m", filters={"Период": "Март 1999"})


def test_dashboard_unknown_filter_name():
    with pytest.raises(ToolError, match="Период"):
        make_client([]).dashboard("z40vdkqhyf04m", filters={"Регион": "x"})


def test_dashboard_tab_and_rows_limit():
    result = make_client([]).dashboard("z40vdkqhyf04m", max_rows=1)
    assert result["widgets"][0]["rows_total"] == 2 and len(result["widgets"][0]["rows"]) == 1
    assert result["widgets"][0]["truncated"] is True
    other = make_client([]).dashboard("z40vdkqhyf04m", tab="вкладка 2")
    assert other["tab"] == "Вкладка 2" and other["widgets"] == []
    with pytest.raises(ToolError, match="Вкладка 1"):
        make_client([]).dashboard("z40vdkqhyf04m", tab="нет такой")


def test_widget_error_does_not_break_dashboard():
    result = make_client([], chart_error="bar1chart").dashboard("z40vdkqhyf04m")
    assert result["widgets"][0]["kind"] == "table"
    assert "error" in result["widgets"][1]


def test_normalize_empty_and_highcharts():
    from src.services.datalens_client import _normalize

    assert _normalize("d3_wizard_node", {}, 10)["kind"] == "empty"
    hc = _normalize("graph_wizard_node", {"categories": ["Янв", "Фев"], "graphs": [{"title": "Обращения",
                                                                                   "data": [5, {"y": 7}]}]}, 10)
    assert hc["series"] == [{"name": "Обращения", "points": [{"category": "Янв", "value": 5},
                                                             {"category": "Фев", "value": 7}]}]


def test_entry_not_found_and_not_dashboard():
    with pytest.raises(ToolError, match="не найден"):
        make_client([]).dashboard("aaaaaaaaaaaaa")
    with pytest.raises(ToolError, match="дашборд"):
        make_client([], entry={**ENTRY, "scope": "dataset"}).dashboard("z40vdkqhyf04m")


def test_network_error():
    def boom(request):
        raise httpx.ConnectError("no route")

    client = DataLensClient("https://datalens.yandex", transport=httpx.MockTransport(boom))
    with pytest.raises(ToolError, match="недоступен"):
        client.dashboard("z40vdkqhyf04m")
