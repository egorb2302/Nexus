# Nexus

Личный проект для автоматизации повседневных задач. [Демо N05](#n05--очередь-и-восстановление) показывает, как движок продолжает работу после сбоя воркера. Ручной режим доступен в [N04](#n04--исполнение-графа). Для короткого примера без базы есть команда N01 ниже. Собственные заметки, календарь и API-ключи не нужны.

## Запуск в Windows

В PowerShell из папки проекта с Python 3.14 выполни одну команду. Установка пакетов для самого демо не требуется.

```powershell
python -m nexus
```

По умолчанию сейчас вторник, 6 января 2026 года, 09:00 UTC. Увидишь задачу A с ожиданием 49 часов и встречу Design review в 11:00. Ссылка `notes/A@1` означает заметку A первой ревизии. Заголовки задач подставляет имитатор модели из заранее записанных ответов. Демо ничего не отправляет и не записывает в Inbox.

Можно менять время в пределах 5–11 января по UTC. После даты поставь T, затем часы и минуты, при желании добавь секунды. В конце укажи Z или смещение вида +04:00. Для сравнения результатов используй JSON.

```powershell
python -m nexus --at 2026-01-06T10:00:00Z
python -m nexus --at 2026-01-06T10:01:00Z --json
python -m nexus --at 2026-01-11T09:00:00Z
```

В 10:00 задача B ждёт ровно 48 часов, в 10:01 её уже видно. В воскресенье обе подборки пусты. Вне демо-недели команда завершится с кодом 2.

## Docker Compose

Нужны Docker с Linux-контейнерами и Compose. Первая сборка может потребовать доступа к Docker Hub за базовым образом. Повтори сборку после изменения кода.

```powershell
docker compose build demo
docker compose run --rm demo
docker compose run --rm demo --at 2026-01-06T10:01:00Z --json
```

Контейнер запускается без сети и доступа к папкам хоста, печатает сводку и завершается. Сервера и открытых портов нет.

## N02 · Проверка графа

Маршрут проверки графа возвращает возможный порядок узлов. Сама проверка ничего не сохраняет, не запускает расписание и не обращается к модели. Есть два примера — [граф из ТЗ](examples/brief.json) и [сводка с двумя источниками](examples/morning.json).

В PowerShell из папки проекта запусти сервер одним из двух способов. Для Windows с Python 3.14 и uv используй команду ниже. При первом запуске uv загрузит зависимости.

```powershell
uv run --locked uvicorn nexus.api:app --host 127.0.0.1 --port 3730 --no-access-log
```

Для Docker Compose запусти сервис `api`. Вместе с ним поднимется PostgreSQL для N03. При первой сборке нужен доступ к образам Python, PostgreSQL, uv и пакетам PyPI.

```powershell
docker compose up --build --wait api
```

Во втором окне PowerShell из той же папки проверь оба графа.

```powershell
$api = 'http://127.0.0.1:3730/api/v1'
(Invoke-RestMethod "$api/node-types").nodes.type
Invoke-RestMethod "$api/workflows/validate" -Method Post -ContentType 'application/json' -InFile examples/brief.json | ConvertTo-Json
Invoke-RestMethod "$api/workflows/validate" -Method Post -ContentType 'application/json' -InFile examples/morning.json | ConvertTo-Json
```

В первом ответе ожидай `valid: true` и порядок `start → extract → brief → save`. Во втором узел `join` должен идти после `calendar` и `waiting`. Координаты карточек в этот JSON не входят.

Если сервер не может декодировать тело запроса, он возвращает HTTP 400. При ошибке в синтаксисе JSON или структуре графа получишь HTTP 422. В ответе есть код причины, пояснение, признак возможности повтора и идентификатор запроса. Для ошибки в связи `edge_index` указывает позицию в массиве `edges`, начиная с нуля. Для ошибки узла ищи `node_id` или путь к полю в `path`. [Схема OpenAPI](http://127.0.0.1:3730/api/v1/openapi.json) доступна при работающем сервере.

Остановить локальный процесс можно через Ctrl+C. Для Compose выполни `docker compose --profile api down`.

## N03 · Черновики и версии

Для проверки сохранения из PowerShell нужны Docker Desktop с Linux-контейнерами и uv. Останови отдельный сервер N02, если он занимает порт 3730. Запусти из корня проекта.

```powershell
docker compose up --build --wait api
uv run --locked python scripts/demo_versions.py
```

Скрипт создаёт сценарий, публикует v1 с лимитом в пять задач и ставит в очередь пробный запуск на синтетических данных за вторник. Затем он меняет лимит на два и публикует v2. Ожидай `v1 limit in snapshot: 5`, `v2 limit: 2` и `Changed nodes: ['brief']`. Повтор скрипта использует прежние ключи команд и возвращает тот же запуск. Статус `queued` означает, что запрос и входы сохранены. Выполнить этот запуск можно через API N04.

Доступен один локальный деморежим без входа по паролю. Используй только искусственные данные. Порт API привязан к 127.0.0.1. PostgreSQL принимает соединения через сокет внутри Compose. API применяет миграции при старте. Обычная остановка сохраняет том базы. Запуск Uvicorn из раздела N02 без настройки подключения поддерживает проверку графа, а маршруты хранения возвращают 503.

```powershell
$api = 'http://127.0.0.1:3730/api/v1'
$flow = (Invoke-RestMethod "$api/workflows") | Where-Object name -eq 'N03 demo' | Select-Object -First 1
Invoke-RestMethod "$api/workflows/$($flow.id)/versions" | Format-Table number, draft_revision, digest
docker compose --profile api down
```

### Контракт хранения

Все пути начинаются с `/api/v1`. При записи передавай `idempotency_key` в JSON. Новая команда получает новый ключ. Повтор с изменённым содержимым вернёт 409 `key_conflict`. Публикация означает сохранение версии в локальной базе.

| Запрос | Результат |
|---|---|
| `POST /workflows` | Сценарий из `name`, `graph` и необязательного `layout`. Первая ревизия равна 1 |
| `GET /workflows` и `GET /workflows/{id}/draft` | Список сценариев с последними публикациями и текущий черновик |
| `PUT /workflows/{id}/draft` | Сохраняет `graph` при совпадении `expected_revision`. Пропущенный `layout` сохраняет позиции оставшихся узлов, пустой объект их очищает |
| `POST /workflows/{id}/validate` | Проверяет сохранённый граф без записи |
| `POST /workflows/{id}/publish` | Проверяет `expected_revision` и граф в транзакции, возвращает номер и digest новой версии |
| `GET /workflows/{id}/versions` и `GET /versions/{id}` | История и снимок версии с контрактами |
| `GET /versions/{id}/compare/{other_id}` | Изменения узлов, связей, контрактов и расположения карточек |
| `POST /versions/{id}/runs` | Принимает `mode=dry_run` и одну ссылку в `input_refs` на день демо-недели, возвращает 202 |
| `GET /runs/{id}` | Читает закреплённый граф и сохранённые входы |

После 409 `stale_revision` перечитай черновик и сравни правки. Автоматический повтор с новым номером ревизии может затереть изменения из другой вкладки.

## N04 · Исполнение графа

В PowerShell из корня проекта запусти Docker Compose и демо. Нужны Docker Desktop с Linux-контейнерами и uv.

```powershell
docker compose up --build --wait api
uv run --locked python scripts/demo_execution.py
```

Скрипт создаёт пять **новых** пробных запусков при каждом вызове. Графы и версии переиспользуются. Время в демо зафиксировано на 09:00 UTC выбранного дня. Узел `schedule` получает тестовое событие. Узел `inbox` возвращает ссылку с префиксом `dry-run/`. Отправки и записи в личный Inbox нет.

| Сценарий | Что проверить |
|---|---|
| [Утро](examples/morning.json) | `succeeded`, одна задача A и встреча Design review |
| [Выбор ветки](examples/branch.json) | `choose` выбирает `yes`, ветка `few` получает `skipped`, узел `combine` берёт результат `many` |
| Календарь недоступен | У `merge` версии 1 обязательны обе ветки. Зависимые шаги получают `blocked`, запуск завершается с `failed` |
| Разрешена неполная сводка | У `merge` версии 2 настройка `onCalendarError` равна `partial`. В результате есть задача A и предупреждение о календаре |
| Отмена после первого шага | `cancelled`, в журнале шагов только `start` |

### Управление запуском

Базовый путь — `/api/v1/runs/{id}`. ID выводится в заголовке каждого прогона. Для POST передай JSON с полем `idempotency_key`. Для новой команды выбери новый ключ.

| Запрос | Что происходит |
|---|---|
| `POST /step` | Завершает следующий шаг. Повтор с тем же ключом возвращает исходный ответ |
| `POST /execute` | Исполняет оставшиеся шаги последовательно и возвращает итоговый статус |
| `POST /cancel` | Останавливает планирование между шагами. Завершённые шаги остаются в базе |
| `GET /steps` | Возвращает статусы и выходы шагов в порядке исполнения |
| `GET /events?after=3` | Возвращает JSON событий с номерами больше 3. Для полного журнала опусти параметр |

Вызови команды ниже, подставив ID из строки `runs/…` без самого префикса.

```powershell
$id = Read-Host 'ID запуска'
$url = "http://127.0.0.1:3730/api/v1/runs/$id"
(Invoke-RestMethod "$url/events") | Format-Table sequence, kind, node_id, status, error_code
(Invoke-RestMethod "$url/steps") | Where-Object node_id -eq 'brief' | ConvertTo-Json -Depth 12
docker compose --profile api down
```

Если остановить сервер между шагами, после запуска повтори `POST /execute` для того же ID. Исполнитель прочитает сохранённые результаты. Фоновая доставка и автоматические повторы относятся к N05.

**Откат схемы к N03 поддерживается только при остановленном API и отсутствии других записывающих процессов.** Перед откатом останови весь стек соответствующей командой `down` без флага удаления томов. Для работы со схемой оставь запущенной только базу. Иначе в базу может попасть новая запись между проверкой совместимости и изменением схемы. Если уже есть история исполнения, графы с новыми узлами или снимки с искусственным сбоем источника, миграция откажется от отката.

## N05 · Очередь и восстановление

Для проверки сбоя из PowerShell нужны uv и Docker Desktop с Linux-контейнерами и Compose с поддержкой `!override`. Скрипт создаёт временный проект со своей базой, Redis и случайным портом на 127.0.0.1. При выходе удаляет контейнеры и тома этого проекта. Первой сборке нужен доступ к образам и PyPI.

```powershell
uv run --locked python scripts/restart.py
```

Ожидай 9 сохранённых шагов, 10 попыток и одну тестовую сводку. Воркер аварийно завершается перед сохранением. Скрипт перезапускает Redis, поднимает обычный воркер и сравнивает восемь ранее записанных шагов. В конце он проверяет, как быстро освобождается воркер при зависании локального шага.

### Свой запуск

Подними очередь из корня проекта. Если уже запущен API из предыдущих разделов, сначала выполни `docker compose --profile api down`. Сохранённые ручные запуски останутся ручными. Redis доступен только внутри сети очереди.

```powershell
docker compose -f compose.yaml -f compose.queue.yaml --profile queue up --build --wait worker dispatcher
$api = 'http://127.0.0.1:3730/api/v1'
function Send-NexusCommand($path, $body) {
    Invoke-RestMethod "$api/$path" -Method Post -ContentType application/json `
        -Body ($body | ConvertTo-Json -Depth 20)
}
$graph = Get-Content examples/morning.json -Raw | ConvertFrom-Json
$draft = Send-NexusCommand 'workflows' @{
    name = 'Morning'
    graph = $graph
    idempotency_key = 'n05.morning'
}
$version = Send-NexusCommand "workflows/$($draft.id)/publish" @{
    expected_revision = 1
    idempotency_key = 'v1'
}
$receipt = Send-NexusCommand "versions/$($version.id)/runs" @{
    idempotency_key = 'tuesday'
    dispatch = 'background'
    mode = 'dry_run'
    input_refs = @(@{ dataset = 'synthetic-2026-W02-v1'; day = '2026-01-06' })
}
$url = "$api/runs/$($receipt.run_id)"
$receipt
```

Повтори блок чтения через несколько секунд. В ответе на создание останется исходное состояние `queued`. Текущий статус хранится по адресу `$url`. В обычном прогоне ожидай `succeeded`, девять попыток и одну сводку. Повтор с тем же ключом и тем же телом возвращает исходный ответ. Чтобы создать другой запуск, измени ключ `tuesday`.

```powershell
(Invoke-RestMethod $url) | Select-Object run_id, dispatch, status
(Invoke-RestMethod "$url/attempts") | Format-Table ordinal, node_id, number, status
(Invoke-RestMethod "$url/inbox") | ConvertTo-Json -Depth 12
```

Остановка с сохранением данных PostgreSQL

```powershell
docker compose -f compose.yaml -f compose.queue.yaml --profile queue down
```

Без `dispatch` применяется ручной режим. При старте только API новый запрос с `dispatch = 'background'` вернёт 503 и код `queue_disabled`. Если очередь включена, а сервис временно остановлен, работа ждёт восстановления. Для такого запуска доступны `POST /cancel`, `GET /steps`, `GET /events`, `GET /attempts` и `GET /inbox` относительно `$url`. Ручное продвижение активного фонового запуска вернёт 409.

Тестовый Inbox хранит синтетические сводки в локальной базе. Личные источники и доставка наружу отключены. После первого фонового запуска откат к схеме N04 заблокирован для сохранения истории. Перед любым откатом останови все процессы записи, включая диспетчер и воркер.

## Проверки

Для разработки нужен uv. При первом запуске он загрузит инструменты из `uv.lock`. Первая команда проверяет форматирование, код, типы и тесты, включая запросы к API внутри процесса. Вторая добавляет проверки миграций и конкурирующих записей в отдельной временной PostgreSQL, сборку обоих образов и сравнение результатов демо N01 с Compose и весь сценарий N05 со сбоем. Команды для проверки API по HTTP приведены выше.

```powershell
uv run --locked python scripts/check.py
uv run --locked python scripts/check.py --compose
```

[Исходная спецификация](SPEC.md) · [Решения и прогресс](DECISIONS.md) · [Разбор N01](learning/N01/index.md) · [Разбор N02](learning/N02/index.md) · [Разбор N03](learning/N03/index.md) · [Разбор N04](learning/N04/index.md) · [Разбор N05](learning/N05/index.md)

В этой версии ещё нет визуального редактора, автоматического расписания и подключения личных данных.
