import logging

import uvicorn

from src.ebudget_mcp.config import EBudgetSettings
from src.ebudget_mcp.server import build_asgi_app


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = EBudgetSettings()
    if settings.key is None and settings.EB_HOST not in ("127.0.0.1", "localhost", "::1"):
        raise RuntimeError("EB_MCP_KEY обязателен, если сервер слушает не loopback (EB_HOST)")
    uvicorn.run(build_asgi_app(settings), host=settings.EB_HOST, port=settings.EB_PORT, log_level="info")


if __name__ == "__main__":
    main()
