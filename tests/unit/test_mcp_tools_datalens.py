from contextlib import contextmanager

from mcp.server.mcpserver.exceptions import ToolError

from src.mcp_server.app import build_server
from src.mcp_server.config import McpSettings
from tests.unit.mcp_fakes import call_tool, error_text, list_tools, payload


class NoRxProvider:
    @contextmanager
    def open(self, headers):
        raise ToolError("Укажите логин и пароль Directum")
        yield  # pragma: no cover


class FakeDataLens:
    def __init__(self):
        self.calls = []

    def dashboard(self, url, filters=None, tab=None, max_rows=100):
        self.calls.append((url, filters, tab, max_rows))
        if url == "плохо":
            raise ToolError("Это не ссылка на DataLens")
        return {"title": "Рейтинг ИОГВ", "widgets": []}


def test_tool_absent_without_datalens():
    assert "get_datalens_dashboard" not in {t.name for t in list_tools(build_server(NoRxProvider()))}


def test_tool_present_read_only_and_works_without_rx():
    fake = FakeDataLens()
    server = build_server(NoRxProvider(), datalens=fake)
    tool = {t.name: t for t in list_tools(server)}["get_datalens_dashboard"]
    assert tool.annotations.read_only_hint

    result = payload(call_tool(server, "get_datalens_dashboard",
                               {"url": "https://datalens.yandex/z40vdkqhyf04m", "filters": {"Период": "Август 2026"}}))

    assert result["title"] == "Рейтинг ИОГВ"
    assert fake.calls == [("https://datalens.yandex/z40vdkqhyf04m", {"Период": "Август 2026"}, None, 100)]
    assert "не ссылка" in error_text(call_tool(server, "get_datalens_dashboard", {"url": "плохо"}))


def test_settings_default_off():
    settings = McpSettings(DIRECTUM_BASE_URL="https://rx/odata", _env_file=None)
    assert settings.MCP_DATALENS_URL is None and settings.MCP_DATALENS_TIMEOUT_SECONDS == 30.0
