# MedAssist backend

FastAPI-модуль загрузки и разбора текстовых PDF с общим анализом крови. Для разработки и проверки используются синтетические данные. Контракт описан в [docs/api.md](docs/api.md).

## Docker Compose

Скопируйте `.env.example` в `.env`. Задайте локальные значения `POSTGRES_PASSWORD`, `MINIO_ROOT_USER` и `MINIO_ROOT_PASSWORD`. Пароль MinIO должен содержать минимум 8 символов. Затем запустите:

```sh
docker compose up --build --wait
docker compose ps
```

Для остановки окружения выполните `docker compose down`.

FastAPI доступен на `http://127.0.0.1:8000/docs`. Порт меняется через `BACKEND_PORT`. PostgreSQL 16 и MinIO доступны внутри сети Compose. Расширение pgvector включается при инициализации новой БД. Compose собирает MinIO из [зафиксированного релиза исходного кода](https://github.com/minio/minio/releases/tag/RELEASE.2025-10-15T17-29-55Z).

## Локальный запуск и проверки

Нужен Python 3.12. Команды ниже используют PowerShell. На Linux/macOS вместо `.venv\Scripts\python` используйте `.venv/bin/python`.

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m uvicorn medassist.main:app
```

Из другого терминала:

```powershell
.venv\Scripts\python -m scripts.generate_fixtures --output fixtures/l2
.venv\Scripts\python -m ruff check .
.venv\Scripts\python -m pytest -m "not integration"
.venv\Scripts\python -m pytest -m integration
.venv\Scripts\python -m scripts.benchmark --iterations 100
```

Генератор использует Arial или DejaVu Sans с поддержкой кириллицы. Путь к другому TTF можно задать через `MEDASSIST_FIXTURE_FONT`. При одинаковом шрифте и версии ReportLab результаты воспроизводимы. Из 22 пар PDF/JSON 19 соответствуют сценариям разбора S01–S19 из матрицы Лизы. Эталонные JSON для CI находятся в `tests/fixtures/pdf/expected`. Сценарии валидации загрузки и таймаута покрываются отдельно в pytest. Для S19 используются тестовые алиасы до получения общего seed. Синтетические референсы приведены только для проверки парсера.

Тесты upload работают с FastAPI и явными тестовыми реализациями зависимостей. Benchmark измеряет последовательный разбор пятистраничного PDF и upload через ASGI TestClient. Результат upload характеризует локальный путь с тестовым хранилищем и репозиторием. Замер с JWT, PostgreSQL и MinIO требуется после их подключения к маршруту.

## Подключение к общему приложению

### Обновление embeddings справочника

Примените общую схему БД, затем `docker/deficiency-reference-rules.sql` и
`docker/search-embeddings.sql`. Для локального запуска используйте Python из
того же окружения, что и backend.

```sh
python -m medassist.catalog_embeddings --catalog-sql путь/к/seed.sql --seed-reference-rules
python -m medassist.catalog_embeddings
```

Первая команда применяет доверенный SQL-файл справочника, добавляет четыре
правила К3 и заполняет векторы. Для повторного запуска используются те же ID правил.
Если справочник уже заполнен, правила можно добавить одним флагом
`--seed-reference-rules`. Вторая команда обновляет векторы после изменений, внесённых отдельно. В Compose
уже внесённые изменения можно проиндексировать командой
`docker compose exec backend python -m medassist.catalog_embeddings`. Параметр
`--catalog-sql -` позволяет передать SQL через stdin, например из хоста с
`docker compose exec -T`.

Команда использует настройки `EMBEDDINGS_URL`, `EMBEDDINGS_MODEL` и при
необходимости `EMBEDDINGS_API_KEY`. В embeddings попадают только справочные
поля активных показателей и правил. Существующий вектор переиспользуется, если
исходный текст и настройки модели совпадают. Если API недоступен, seed и
обновления сохраняются, а записи без актуального вектора доступны текстовому
поиску. Повторный запуск заполнит пропущенные векторы. Без настроенного
endpoint команда применяет SQL и пропускает генерацию.

### Настройки приложения

Штатный `medassist.main:app` запускает OpenAPI и отвечает `503` на корректно сформированную загрузку до подключения JWT. В точке входа общего приложения вызовите `create_app(authenticate=..., repository=..., audit=..., aliases=...)`. Параметры и требования к транзакциям описаны в [docs/api.md](docs/api.md).

Для CORS задайте `CORS_ORIGINS` как JSON-массив точных источников. Без этой переменной список пуст. Лимиты по умолчанию предварительные, на один процесс и на ключ в скользящем окне в 60 секунд. `UPLOAD_LIMIT=10`, `LOGIN_LIMIT=10`, `SEARCH_LIMIT=60`. Upload использует ID аутентифицированного пользователя. Login и search могут создавать свои экземпляры `RateLimiter` с соответствующими настройками.
