"""MCP-сервер mcpEBudget: чтение и аналитика открытых данных ГИИС «Электронный бюджет» (budget.gov.ru)."""

import hmac
import logging
import time
from typing import Annotated, Any, Callable

import anyio
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import Field
from starlette.responses import JSONResponse

from src.ebudget_mcp.client import EBudgetClient
from src.ebudget_mcp.config import EBudgetSettings

logger = logging.getLogger("mcp_ebudget")
SERVER_NAME = "mcpEBudget"
READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=True)

INSTRUCTIONS = """mcpEBudget — открытые данные ГИИС «Электронный бюджет» (портал budget.gov.ru), только чтение.
1. Сначала найди набор: eb_search_datasets (по словам: «субсидии», «трансферты», «финплан МО», «ОКТМО»).
2. Перед фильтрами посмотри поля: eb_dataset_info — список путей полей с примерами значений.
3. Данные — eb_query (страница до 1000 строк, fields — только нужные поля). Аналитика — eb_aggregate
   (группировка и суммы по всем строкам фильтра, до лимита строк сервера).
4. Регион: region — префикс ОКТМО бюджета (Удмуртия — 94) для бюджетных наборов или код субъекта (Удмуртия — 18)
   для реестра участников. Значения filters портал ищет как ПОДСТРОКУ («_» — любой символ): «94701000» найдёт
   этот код, «94» — все коды, где есть 94. Префикс — дополни «_» до длины кода. Если фильтр не сработал, тул
   вернёт ошибку — не выдавай весь набор за ответ.
5. Суммы — в рублях, как на портале. Если truncated=true — посчитано не по всем строкам, скажи об этом.
6. Наборы из unavailable (исполнение по нацпроектам, отчёты об исполнении расходов и доходов, госдолг, гарантии)
   через API не отдаются — так и скажи.
"""


def build_server(client: Any) -> MCPServer:
    mcp = MCPServer(SERVER_NAME, instructions=INSTRUCTIONS)

    async def run(name: str, action: Callable[[], Any]) -> Any:
        started = time.perf_counter()
        ok = False
        try:
            result = await anyio.to_thread.run_sync(action)
            ok = True
            return result
        except ToolError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.exception("tool=%s failed", name)
            raise ToolError(f"Внутренняя ошибка: {type(exc).__name__}") from None
        finally:
            logger.info("tool=%s ok=%s duration_ms=%d", name, ok, int((time.perf_counter() - started) * 1000))

    @mcp.tool(annotations=READ_ONLY)
    async def eb_search_datasets(
        query: Annotated[str | None, Field(description="Слова для поиска: «субсидии», «трансферты», «финплан МО», «ОКТМО»; пусто — все")] = None,
        include_portal: Annotated[bool, Field(description="Искать также в полном каталоге портала (357 наборов) вне проверенных")] = False,
        limit: Annotated[int, Field(description="Сколько наборов вернуть (1–50)", ge=1, le=50)] = 20,
    ) -> dict:
        """Каталог наборов открытых данных «Электронного бюджета»: код набора (dataset), назначение, фильтр по региону,
        поля для сумм и группировки, проверенные фильтры. unavailable — наборы, которые портал через API не отдаёт."""
        return await run("eb_search_datasets", lambda: client.search(query, limit, include_portal))

    @mcp.tool(annotations=READ_ONLY)
    async def eb_dataset_info(
        dataset: Annotated[str, Field(description="Код набора из eb_search_datasets (например, subsidies_mo) или id портала")],
    ) -> dict:
        """Структура набора: число записей, пути полей с примерами значений (по первой записи) — для filters, fields,
        group_by и sum_fields."""
        return await run("eb_dataset_info", lambda: client.info(dataset))

    @mcp.tool(annotations=READ_ONLY)
    async def eb_query(
        dataset: Annotated[str, Field(description="Код набора (subsidies_mo, mbt_plan, participants, oktmo…) или id портала")],
        filters: Annotated[dict[str, str] | None, Field(description="Фильтры {поле: значение}; вложенные поля через точку "
                                                           "(budget.budgetcode). Значение — подстрока, «_» — любой "
                                                           "символ (префикс кода: 94______)")] = None,
        region: Annotated[str | None, Field(description="Регион: префикс ОКТМО (Удмуртия — 94) или код субъекта для participants (18)")] = None,
        fields: Annotated[list[str] | None, Field(description="Какие поля вернуть (пути из eb_dataset_info); пусто — все непустые")] = None,
        page: Annotated[int, Field(description="Номер страницы, с 1", ge=1)] = 1,
        page_size: Annotated[int, Field(description="Строк на странице (1–1000)", ge=1, le=1000)] = 20,
    ) -> dict:
        """Строки набора по фильтрам: record_count — всего по фильтру, has_more — есть ещё страницы. Если портал
        проигнорировал фильтр (такого поля нет), тул возвращает ошибку, а не весь набор."""
        return await run("eb_query", lambda: client.query(dataset, filters, region, page, page_size, fields))

    @mcp.tool(annotations=READ_ONLY)
    async def eb_aggregate(
        dataset: Annotated[str, Field(description="Код набора")],
        group_by: Annotated[str, Field(description="Поле группировки, например budget.budgetname или kvsr.name")],
        sum_fields: Annotated[list[str] | None, Field(description="Поля сумм; пусто — суммы набора по умолчанию (sum_fields)")] = None,
        filters: Annotated[dict[str, str] | None, Field(description="Фильтры, как в eb_query")] = None,
        region: Annotated[str | None, Field(description="Регион, как в eb_query")] = None,
        max_rows: Annotated[int | None, Field(description="Сколько строк прочитать (не больше лимита сервера)", ge=1)] = None,
        top: Annotated[int, Field(description="Сколько групп вернуть (1–200)", ge=1, le=200)] = 30,
    ) -> dict:
        """Аналитика: группировка строк по полю, количество и суммы по группам (по убыванию первой суммы) и итоги.
        Читает все строки фильтра постранично до лимита; truncated=true — прочитаны не все."""
        return await run("eb_aggregate",
                         lambda: client.aggregate(dataset, group_by, sum_fields, filters, region, max_rows, top))

    @mcp.tool(annotations=READ_ONLY)
    async def eb_find_organization(
        inn: Annotated[str | None, Field(description="ИНН (10 или 12 цифр)")] = None,
        ogrn: Annotated[str | None, Field(description="ОГРН (13 или 15 цифр)")] = None,
        region: Annotated[str | None, Field(description="Код субъекта РФ для списка организаций региона (Удмуртия — 18)")] = None,
        page_size: Annotated[int, Field(description="Строк на странице (1–1000)", ge=1, le=1000)] = 20,
    ) -> dict:
        """Организация в реестре участников бюджетного процесса: полное и краткое название, ИНН, КПП, ОГРН, ОКТМО,
        тип учреждения, учредитель, ОКОГУ. По ИНН или ОГРН — карточка, по region — список организаций субъекта."""
        filters = {k: v for k, v in (("inn", inn), ("ogrn", ogrn)) if v}
        for name, value in filters.items():
            if not value.isdigit():
                raise ToolError(f"{'ИНН' if name == 'inn' else 'ОГРН'} — только цифры.")
        if not filters and not region:
            raise ToolError("Укажите ИНН, ОГРН или код региона.")
        fields = ["info.fullName", "info.shortName", "info.inn", "info.kpp", "info.ogrn", "info.oktmoCode",
                  "info.oktmoName", "info.orgTypeName", "info.okopfName", "info.okoguName", "info.ougvName",
                  "info.creatorPlaceName", "info.cityName", "info.regDate"]
        return await run("eb_find_organization",
                         lambda: client.query("participants", filters, region, 1, page_size, fields))

    @mcp.custom_route("/health", methods=["GET"])
    async def health(request):
        return JSONResponse({"status": "ok", "server": SERVER_NAME})

    return mcp


class KeyMiddleware:
    """Отклоняет запросы к /mcp без правильного X-MCP-Key (если ключ задан)."""

    def __init__(self, app: Any, key: str | None):
        self.app, self.key = app, key

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and self.key and scope["path"].startswith("/mcp"):
            provided = dict(scope.get("headers") or []).get(b"x-mcp-key", b"").decode("latin-1")
            if not hmac.compare_digest(provided, self.key):
                await JSONResponse({"error": "unauthorized"}, status_code=401)(scope, receive, send)
                return
        await self.app(scope, receive, send)


def build_asgi_app(settings: EBudgetSettings, client: Any | None = None) -> KeyMiddleware:
    client = client or EBudgetClient(settings.EB_BASE_URL, settings.EB_TIMEOUT_SECONDS, settings.EB_MAX_ROWS)
    mcp = build_server(client)
    app = mcp.streamable_http_app(stateless_http=True, json_response=True,
                                  transport_security=TransportSecuritySettings(allowed_hosts=settings.allowed_hosts))
    return KeyMiddleware(app, settings.key)
