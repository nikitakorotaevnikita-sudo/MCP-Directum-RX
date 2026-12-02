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
1. Найди набор: eb_search_datasets («субсидии», «ведомственная структура», «нацпроект», «финплан МО», «ОКТМО»).
2. Перед фильтрами посмотри поля: eb_dataset_info — пути полей с примерами.
3. Считай на сервере, а не в коде: eb_aggregate (группировка до 3 полей, суммы, итоги). Не выгружай сотни строк
   через eb_query, чтобы считать их сам, и не вставляй JSON-ответы в код — для сводок есть eb_aggregate.
4. Регион: region — префикс кода бюджета (Удмуртия — 94; бюджет самой республики — filters
   {"budget.budgetcode": "94000000"}) или код субъекта (Удмуртия — 18) для организаций. Значения filters —
   ПОДСТРОКА без учёта регистра («ЦИФРОВ» найдёт «МИНИСТЕРСТВО ЦИФРОВОГО РАЗВИТИЯ…»), «_» — любой символ.
5. Версии: в наборах лежат все бюджетные циклы и все редакции законов. Если eb_aggregate вернул warning и versions —
   суммы задвоены: выбери одну версию (обычно последнюю) фильтром или добавь её в group_by.
6. Единицы: суммы — как на портале. Метка единиц законов о бюджете (units) ненадёжна: «ТЫС РУБ» бывает при
   суммах в рублях — сверяй порядок величин между редакциями и называй единицы с оговоркой.
7. Поля-списки (цели, задачи, показатели, финансирование нацпроектов) запрашивай в fields — придут целиком.
8. Цифры — только из ответов тулов. Не дополняй их из интернета и по памяти; чего нет в данных — так и скажи.
9. Факта исполнения (кассовых расходов) в открытом API нет: есть планы — законы о бюджете, финпланы, субсидии.
   Наборы из unavailable (исполнение по нацпроектам, отчёты об исполнении, госдолг) через API не отдаются.
10. Организацию по названию ищи eb_find_organization(name=…, region=18) — портал сам по названию не ищет.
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
        group_by: Annotated[list[str], Field(description="Поля группировки (1–3), например [\"kvsr.name\"] или "
                                                       "[\"budget.budgetname\", \"informationset.budgetcycle\"]")],
        sum_fields: Annotated[list[str] | None, Field(description="Поля сумм; пусто — суммы набора по умолчанию (sum_fields)")] = None,
        filters: Annotated[dict[str, str] | None, Field(description="Фильтры, как в eb_query")] = None,
        region: Annotated[str | None, Field(description="Регион, как в eb_query")] = None,
        max_rows: Annotated[int | None, Field(description="Сколько строк прочитать (не больше лимита сервера)", ge=1)] = None,
        top: Annotated[int, Field(description="Сколько групп вернуть (1–200)", ge=1, le=200)] = 30,
    ) -> dict:
        """Аналитика на сервере: группировка по 1–3 полям, количество и суммы по группам, итоги.
        Читает все строки фильтра постранично; truncated=true — прочитаны не все. warning + versions — в выборке
        несколько бюджетных циклов или редакций закона, суммы задвоены: отфильтруй одну версию."""
        return await run("eb_aggregate",
                         lambda: client.aggregate(dataset, group_by, sum_fields, filters, region, max_rows, top))

    @mcp.tool(annotations=READ_ONLY)
    async def eb_find_organization(
        name: Annotated[str | None, Field(description="Часть названия, например «цифрового развития» (нужен region)")] = None,
        inn: Annotated[str | None, Field(description="ИНН (10 или 12 цифр)")] = None,
        ogrn: Annotated[str | None, Field(description="ОГРН (13 или 15 цифр)")] = None,
        region: Annotated[str | None, Field(description="Код субъекта РФ (Удмуртия — 18): для поиска по названию и списка организаций")] = None,
        page_size: Annotated[int, Field(description="Сколько организаций вернуть (1–200)", ge=1, le=200)] = 20,
    ) -> dict:
        """Организация в реестре участников бюджетного процесса: названия, ИНН, КПП, ОГРН, ОКТМО, тип, учредитель,
        ОКОГУ. По ИНН или ОГРН — карточка; по названию в регионе — поиск (сервер просматривает организации региона,
        до 30 с); только region — список."""
        for label, value in (("ИНН", inn), ("ОГРН", ogrn)):
            if value and not value.isdigit():
                raise ToolError(f"{label} — только цифры.")
        if not (inn or ogrn or region):
            raise ToolError("Укажите ИНН, ОГРН или регион (для поиска по названию — region=18).")
        return await run("eb_find_organization", lambda: client.find_organization(name, inn, ogrn, region, page_size))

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
