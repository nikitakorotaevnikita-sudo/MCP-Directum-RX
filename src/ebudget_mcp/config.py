from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class EBudgetSettings(BaseSettings):
    """Настройки mcpEBudget: окружение с префиксом EB_ (файл .env не читается — у сервера нет секретов, кроме ключа)."""

    model_config = SettingsConfigDict(extra="ignore")

    EB_BASE_URL: str = "https://budget.gov.ru"
    # Портал на наборах в миллионы строк отвечает до 2–3 минут
    EB_TIMEOUT_SECONDS: float = 180.0
    # Сколько строк максимум читает eb_aggregate (страницы по 1000; одна строка бюджетного набора ~4 КБ)
    EB_MAX_ROWS: int = 10000
    EB_HOST: str = "127.0.0.1"
    EB_PORT: int = 8030
    EB_ALLOWED_HOSTS: str = "localhost:8030,127.0.0.1:8030,mcp-ebudget:8030"
    # Общий секрет с LibreChat (заголовок X-MCP-Key); пусто — без ключа (только для локального запуска)
    EB_MCP_KEY: SecretStr | None = Field(default=None, repr=False)

    @property
    def allowed_hosts(self) -> list[str]:
        return [h.strip() for h in self.EB_ALLOWED_HOSTS.split(",") if h.strip()]

    @property
    def key(self) -> str | None:
        if self.EB_MCP_KEY is None:
            return None
        return self.EB_MCP_KEY.get_secret_value().strip() or None
