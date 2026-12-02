"""Тул чтения публичных дашбордов Yandex DataLens. Только чтение, без учётки RX.

Регистрируется, только если задан MCP_DATALENS_URL (серверу нужен выход в интернет).
"""

from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field

from src.mcp_server.runner import READ_ONLY, ToolRunner


def register(mcp: MCPServer, runner: ToolRunner, datalens: Any) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def get_datalens_dashboard(
        url: Annotated[str, Field(description="Ссылка на публичный дашборд DataLens, например https://datalens.yandex/z40vdkqhyf04m, или его id")],
        ctx: Context,
        filters: Annotated[
            dict[str, str | list[str]] | None,
            Field(description="Значения фильтров (селекторов) по их названию, например {\"Период\": \"Август 2026\"}; "
                              "пусто — значения по умолчанию"),
        ] = None,
        tab: Annotated[str | None, Field(description="Название вкладки; пусто — первая")] = None,
        max_rows: Annotated[int, Field(description="Сколько строк таблицы вернуть (1–500)", ge=1, le=500)] = 100,
    ) -> dict:
        """Данные публичного дашборда Yandex DataLens: вкладки, фильтры (текущее значение и допустимые values),
        виджеты — таблицы (columns, rows) и графики (series: name, points category/value), тексты и легенды.
        Чтобы взять другой период или срез — передай filters с значением из values. Цифры бери только отсюда."""
        return await runner.run_plain(
            ctx, "get_datalens_dashboard", lambda: datalens.dashboard(url, filters=filters, tab=tab, max_rows=max_rows)
        )
