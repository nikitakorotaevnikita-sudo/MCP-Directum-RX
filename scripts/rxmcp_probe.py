"""Разведка нативного MCP Directum RX: initialize → tools/list (+ resources/list, prompts/list), каталог в JSON и MD.

Креды — только из окружения или локального файла (не из аргументов, чтобы не попадали в историю команд):
  RXMCP_URL   — адрес MCP, например http://<стенд>/Mcp/mcp
  RXMCP_LOGIN / RXMCP_PASSWORD — учётка стенда (Basic), или RXMCP_TOKEN — готовый заголовок Authorization
Файл с переменными (KEY=VALUE построчно) можно передать --env-file; по умолчанию tmp/rxmcp.env (tmp/ в .gitignore).

Запуск:  python scripts/rxmcp_probe.py [--env-file tmp/rxmcp.env] [--out tmp/rxmcp]
Только чтение: тулы не вызываются.
"""

import argparse
import base64
import json
import os
import sys
from pathlib import Path

import httpx

PROTOCOL = "2025-06-18"


def load_env(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


def auth_header() -> str:
    token = os.environ.get("RXMCP_TOKEN")
    if token:
        return token
    login, password = os.environ.get("RXMCP_LOGIN"), os.environ.get("RXMCP_PASSWORD")
    if not login or not password:
        sys.exit("Нет кредов: задайте RXMCP_LOGIN и RXMCP_PASSWORD (или RXMCP_TOKEN) в окружении или в --env-file")
    return "Basic " + base64.b64encode(f"{login}:{password}".encode()).decode()


class Session:
    def __init__(self, url: str, auth: str):
        self.url = url
        self.headers = {"Authorization": auth, "Accept": "application/json, text/event-stream",
                        "Content-Type": "application/json", "MCP-Protocol-Version": PROTOCOL}
        self.client = httpx.Client(timeout=60, verify=False)
        self.next_id = 1

    def _parse(self, response: httpx.Response):
        if response.status_code >= 400:
            raise RuntimeError(f"HTTP {response.status_code}: {response.text[:300]}")
        ctype = response.headers.get("content-type", "")
        if "text/event-stream" in ctype:
            for line in response.text.splitlines():
                if line.startswith("data:"):
                    msg = json.loads(line[5:].strip())
                    if "result" in msg or "error" in msg:
                        return msg
            return None
        return response.json() if response.text.strip() else None

    def request(self, method: str, params: dict | None = None):
        body = {"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params or {}}
        self.next_id += 1
        msg = self._parse(self.client.post(self.url, json=body, headers=self.headers))
        if msg and "error" in msg:
            raise RuntimeError(f"{method}: {msg['error']}")
        return (msg or {}).get("result")

    def notify(self, method: str):
        self.client.post(self.url, json={"jsonrpc": "2.0", "method": method}, headers=self.headers)

    def initialize(self):
        response = self.client.post(self.url, headers=self.headers, json={
            "jsonrpc": "2.0", "id": 0, "method": "initialize",
            "params": {"protocolVersion": PROTOCOL, "capabilities": {},
                       "clientInfo": {"name": "rxmcp-probe", "version": "0.1"}}})
        sid = response.headers.get("mcp-session-id")
        if sid:
            self.headers["Mcp-Session-Id"] = sid
        result = (self._parse(response) or {}).get("result")
        self.notify("notifications/initialized")
        return result

    def list_all(self, method: str, key: str):
        items, cursor = [], None
        while True:
            result = self.request(method, {"cursor": cursor} if cursor else {}) or {}
            items += result.get(key, [])
            cursor = result.get("nextCursor")
            if not cursor:
                return items


def to_markdown(info, tools, resources, prompts) -> str:
    server = (info or {}).get("serverInfo", {})
    lines = [f"# Нативный MCP Directum RX — {server.get('name', '?')} {server.get('version', '')}", "",
             f"Протокол: {(info or {}).get('protocolVersion')}. Тулов: {len(tools)}, ресурсов: {len(resources)}, "
             f"промптов: {len(prompts)}.", ""]
    if (info or {}).get("instructions"):
        lines += ["## Инструкции сервера", "", info["instructions"], ""]
    lines += ["## Тулы", "", "| Тул | Чтение/запись | Описание | Параметры (обязательные — *) |", "|---|---|---|---|"]
    for t in sorted(tools, key=lambda t: t["name"]):
        ann = t.get("annotations") or {}
        rw = "чтение" if ann.get("readOnlyHint") else ("запись" if ann else "?")
        schema = t.get("inputSchema") or {}
        req = set(schema.get("required") or [])
        params = ", ".join(f"{p}{'*' if p in req else ''}" for p in (schema.get("properties") or {}))
        desc = " ".join((t.get("description") or "").split())[:300].replace("|", "/")
        lines.append(f"| `{t['name']}` | {rw} | {desc} | {params} |")
    for title, items in (("Ресурсы", resources), ("Промпты", prompts)):
        if items:
            lines += ["", f"## {title}", ""] + [f"- `{i.get('uri') or i.get('name')}` — {i.get('description', '')}"
                                               for i in items]
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Каталог тулов нативного MCP Directum RX")
    parser.add_argument("--env-file", default="tmp/rxmcp.env")
    parser.add_argument("--out", default="tmp/rxmcp")
    args = parser.parse_args()
    load_env(Path(args.env_file))
    url = os.environ.get("RXMCP_URL")
    if not url:
        sys.exit("Нет RXMCP_URL — адрес MCP, например http://<стенд>/Mcp/mcp")
    s = Session(url, auth_header())
    info = s.initialize()
    caps = (info or {}).get("capabilities", {})
    tools = s.list_all("tools/list", "tools") if "tools" in caps or not caps else []
    resources = s.list_all("resources/list", "resources") if "resources" in caps else []
    prompts = s.list_all("prompts/list", "prompts") if "prompts" in caps else []
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "catalog.json").write_text(json.dumps({"initialize": info, "tools": tools, "resources": resources,
                                                  "prompts": prompts}, ensure_ascii=False, indent=1),
                                      encoding="utf-8")
    (out / "catalog.md").write_text(to_markdown(info, tools, resources, prompts), encoding="utf-8")
    print(f"Сервер: {(info or {}).get('serverInfo')}; тулов {len(tools)}, ресурсов {len(resources)}, "
          f"промптов {len(prompts)} → {out / 'catalog.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
