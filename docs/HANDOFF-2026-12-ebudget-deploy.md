# Handoff: деплой mcpEBudget (открытые данные «Электронного бюджета») на дев-стенд 68

Для новой агентной сессии, которая работает **на машине дев-стенда**. Читать целиком перед началом. Общение с
пользователем — по-русски. Секреты — только плейсхолдеры; ключи — только в переменных окружения или в файлах вне
репозитория. `.env` в репозитории не трогать. Действия, которые затрагивают работающий mcpOGV, — только после «да»
пользователя.

## 1. Цель

Поднять на стенде **второй, отдельный MCP-сервер mcpEBudget** (ветка `feature/mcp-ebudget`) рядом с работающим
mcpOGV и подключить его к LibreChat / Cowork. mcpOGV при этом не трогать.

mcpEBudget читает открытые данные ГИИС «Электронный бюджет» с портала `https://budget.gov.ru` (без авторизации) и
считает аналитику: субсидии, межбюджетные трансферты, финпланы и решения о бюджете МО, перечни услуг, справочники.
С Directum RX не связан, учётка RX не нужна.

| | mcpOGV (уже работает) | mcpEBudget (новый) |
|---|---|---|
| Ветка | `feature/mcp-ogv` | `feature/mcp-ebudget` (ответвлена от `feature/mcp-ogv` на `1696cca`) |
| Запуск | `python -m src.mcp_server` | `python -m src.ebudget_mcp` |
| Порт | 8010 | **8030** (8020 занят сервисом Class OG) |
| Переменные | `MCP_*`, `DIRECTUM_*` | `EB_*` |
| Внешние доступы | RX стенда | **интернет: `https://budget.gov.ru`** |

## 2. Документы

- `docs/mcp-ebudget/README.md` — тулы, наборы данных, особенности API портала, переменные, конфиг LibreChat, примеры.
- Код: `src/ebudget_mcp/` (`client.py` — API портала, `datasets.py` — каталог наборов, `server.py` — тулы).
- Тесты: `tests/unit/test_ebudget.py` (без сети).
- Для сравнения порядка работ — `docs/HANDOFF-2026-11-dev-stand-deploy.md` (деплой mcpOGV).

## 3. Тулы сервера

`eb_search_datasets`, `eb_dataset_info`, `eb_query`, `eb_aggregate`, `eb_find_organization` — все только чтение.

## 4. Порядок работ

### 4.1. Разведка (только чтение)

1. Где лежит репозиторий mcpOGV и как он запущен: `C:\Users\vm-operator\mcp-ogv-run\start-mcp.bat`, рядом `run.ps1`.
   **Содержимое `run.ps1` в чат не выводить** — там пароли.
2. В каталоге репозитория: `git status`, `git branch --show-current`, `git log --oneline -1`. Зафиксировать.
3. Есть ли выход в интернет на портал (без этого сервер бесполезен):

   ```powershell
   Invoke-WebRequest "https://budget.gov.ru/epbs/registry/7710568760-OKOGU/data?pageSize=1" -UseBasicParsing | Select-Object StatusCode
   ```

   Ожидается `200`. Если нет — остановиться и сообщить пользователю: нужен доступ к `budget.gov.ru:443`
   (или прокси — тогда `HTTPS_PROXY` в окружении сервера, httpx его учитывает).
4. Свободен ли порт 8030: `Get-NetTCPConnection -LocalPort 8030 -ErrorAction SilentlyContinue`.
5. Как LibreChat обращается к mcpOGV (адрес в `librechat.yaml`: `host.docker.internal`, IP хоста или имя
   контейнера) — mcpEBudget подключается так же, только порт 8030.

### 4.2. Код — отдельный рабочий каталог (mcpOGV не трогаем)

Чтобы не переключать ветку работающего mcpOGV, взять ветку в отдельный worktree рядом:

```powershell
cd <каталог репозитория mcpOGV>
git fetch origin
git worktree add ..\mcp-ebudget origin/feature/mcp-ebudget
cd ..\mcp-ebudget
git log --oneline -1
```

Если worktree неудобен — отдельный `git clone` той же ветки в соседний каталог. Ветку в основном каталоге mcpOGV
**не переключать**.

### 4.3. Окружение Python

Зависимости те же, что у mcpOGV (`httpx`, `mcp`, `pydantic-settings`, `uvicorn`), новых нет. Варианты:
- использовать venv mcpOGV (путь к `python.exe` — из `start-mcp.bat`), запуская его из каталога `mcp-ebudget`;
- или создать свой: `python -m venv .venv; .\.venv\Scripts\pip install -e .`

Проверка тестами (без сети):

```powershell
& <python.exe> -m pytest tests/unit/test_ebudget.py -q
```

Ожидается `12 passed`.

### 4.4. Настройки запуска (файл вне репозитория)

Создать `C:\Users\vm-operator\mcp-ogv-run\run-ebudget.ps1` (рядом с `run.ps1` mcpOGV):

```powershell
$env:EB_HOST = "0.0.0.0"                     # или 127.0.0.1, если LibreChat на этой же машине без Docker
$env:EB_PORT = "8030"
$env:EB_ALLOWED_HOSTS = "localhost:8030,127.0.0.1:8030,<имя/IP, по которому ходит LibreChat>:8030"
$env:EB_MCP_KEY = "<сгенерировать новый ключ>"  # обязателен при EB_HOST не loopback
$env:EB_MAX_ROWS = "10000"
$env:EB_TIMEOUT_SECONDS = "180"
Set-Location "<путь>\mcp-ebudget"
& "<путь к python.exe>" -m src.ebudget_mcp
```

- Ключ — новый, не ключ mcpOGV: `[Convert]::ToBase64String((1..32 | % { Get-Random -Max 256 }))`. В чат не выводить,
  пользователю сказать, где он лежит.
- `EB_ALLOWED_HOSTS` — без нужного Host сервер ответит 421/400 на запросы LibreChat.
- Порт 8030 снаружи хоста закрыть, как 8010: доступ только для LibreChat.

### 4.5. Запуск и автозапуск

1. Первый запуск — вручную в отдельном окне: `powershell -ExecutionPolicy Bypass -File run-ebudget.ps1`.
2. Если mcpOGV запускается задачей планировщика или через `start-mcp.bat` при входе — сделать так же для
   `run-ebudget.ps1` (отдельная задача «mcp-ebudget»). Способ согласовать с пользователем.

### 4.6. Проверка

1. `Invoke-RestMethod http://127.0.0.1:8030/health` → `{"status":"ok","server":"mcpEBudget"}`.
2. Без ключа `/mcp` должен отвечать 401 (если ключ задан).
3. Смоук через MCP (из каталога `mcp-ebudget`, ключ из переменной окружения, не литералом):

   ```powershell
   $env:EB_MCP_KEY = "<ключ>"
   & <python.exe> -X utf8 -c @'
   import anyio, json, os, httpx
   from mcp import Client
   async def main():
       http = httpx.AsyncClient(headers={"X-MCP-Key": os.environ["EB_MCP_KEY"]}, timeout=180)
       async with Client("http://127.0.0.1:8030/mcp", http_client=http) as c:
           print([t.name for t in (await c.list_tools()).tools])
           r = await c.call_tool("eb_aggregate", {"dataset": "subsidies_mo", "group_by": "budget.budgetname", "region": "94", "top": 3})
           d = json.loads(r.content[0].text); print(d["record_count"], d["totals"], d["groups"][0]["group"])
   anyio.run(main)
   '@
   ```

   Ожидается: 5 тулов; `record_count` около 382; первая группа — «бюджет Удмуртской Республики». Если `Client` не
   принимает `http_client` в этой версии SDK — проверить без ключа на `EB_HOST=127.0.0.1` или через
   `mcp.client.streamable_http.streamable_http_client(url, http_client=http)`.
4. Ошибка «фильтр не сработал» на `eb_query(dataset="subsidies_mo", filters={"budgetcode": "1"})` — это правильно
   (сервер не отдаёт весь набор, когда портал проигнорировал фильтр).

### 4.7. Подключение к LibreChat / Cowork

В `librechat.yaml` (сделать копию файла перед правкой; правку согласовать с пользователем):

```yaml
mcpServers:
  ebudget:
    type: streamable-http
    url: http://<тот же хост, что у mcpOGV>:8030/mcp
    headers:
      X-MCP-Key: "${EB_MCP_KEY}"
    timeout: 600000
```

`EB_MCP_KEY` — в окружение контейнера LibreChat (как ключ mcpOGV). Перезапустить LibreChat, в интерфейсе
переинициализировать MCP-сервер `ebudget` и проверить, что видны 5 тулов `eb_*`. Таймаут 600 с — портал на
наборах в миллионы строк отвечает до 2–3 минут на страницу.

### 4.8. Откат

Остановить процесс mcpEBudget и задачу автозапуска, убрать блок `ebudget` из `librechat.yaml`, удалить worktree
(`git worktree remove ..\mcp-ebudget`). mcpOGV при этом не затрагивается.

## 5. Что не делать

- Не переключать ветку в каталоге работающего mcpOGV и не перезапускать mcpOGV.
- Не выводить в чат содержимое `run.ps1`, `run-ebudget.ps1`, ключи.
- Не менять код: найденные проблемы — в отчёт.
- Не ставить `EB_MAX_ROWS` выше 20000 без согласования: строка ~4 КБ, 10 тыс. строк ≈ 40 МБ памяти на запрос.

## 6. Отчёт пользователю

- коммит ветки `feature/mcp-ebudget` на стенде (`git log --oneline -1` в `mcp-ebudget`);
- есть ли доступ к `budget.gov.ru` (статус, прокси);
- где лежит `run-ebudget.ps1` и как настроен автозапуск (без значений переменных);
- результат `/health`, проверки ключа и смоука (число тулов, `record_count`, первая группа);
- подключён ли сервер в LibreChat, видны ли тулы `eb_*`;
- что не получилось и почему.
