# MedAssist backend

Бэкап, восстановление, сверка MinIO с БД и проверка HTTPS описаны в
[docs/operations.md](docs/operations.md).

FastAPI-модуль загрузки и разбора текстовых PDF с общим анализом крови. Для разработки и проверки используются синтетические данные. Контракт описан в [docs/api.md](docs/api.md).

## Docker Compose

Скопируйте `.env.example` в `.env`. Задайте локальные значения `POSTGRES_PASSWORD`, `MINIO_ROOT_USER` и `MINIO_ROOT_PASSWORD`. Сгенерируйте секрет командой `python -c "import secrets; print(secrets.token_urlsafe(48))"` и вставьте результат в `JWT_SECRET`. Секрет должен содержать не менее 32 байт; храните его только в `.env` и не добавляйте `.env` в Git. Пароль MinIO должен содержать минимум 8 символов. Затем запустите:

```sh
docker compose up --build --wait
docker compose ps
```

Для остановки окружения выполните `docker compose down`.

FastAPI доступен на `http://127.0.0.1:8000/docs`. Порт меняется через `BACKEND_PORT`. PostgreSQL 16 и MinIO доступны внутри сети Compose. Расширение pgvector включается при инициализации новой БД. Compose собирает MinIO из [зафиксированного релиза исходного кода](https://github.com/minio/minio/releases/tag/RELEASE.2025-10-15T17-29-55Z).

Одноразовый сервис `migrate` применяет общую схему, патчи `03_deficiency_rules.sql`, `04_indicator_history.sql`, `05_search_embeddings.sql` и идемпотентный seed к той же БД до старта API. SQL также монтируется в `docker-entrypoint-initdb.d` для первичной инициализации, но `migrate` нужен для уже существующего volume: `down -v` не является штатным способом обновления и удалит данные. Повторный `docker compose up --build --wait` безопасен.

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
$env:MEDASSIST_TEST_DSN = "postgresql+psycopg://medassist:PASSWORD@127.0.0.1:5432/medassist"
.venv\Scripts\python -m pytest -m integration -k postgres_repository
.venv\Scripts\python -m scripts.benchmark --iterations 100
```

Генератор использует Arial или DejaVu Sans с поддержкой кириллицы. Путь к другому TTF можно задать через `MEDASSIST_FIXTURE_FONT`. При одинаковом шрифте и версии ReportLab результаты воспроизводимы. Из 22 пар PDF/JSON 19 соответствуют сценариям разбора S01–S19 из матрицы Лизы. Эталонные JSON для CI находятся в `tests/fixtures/pdf/expected`. Сценарии валидации загрузки и таймаута покрываются отдельно в pytest. Для S19 используются тестовые алиасы до получения общего seed. Синтетические референсы приведены только для проверки парсера.

Тесты upload работают с FastAPI и явными тестовыми реализациями зависимостей. Тест `tests/test_postgres_repository.py` пропускается без `MEDASSIST_TEST_DSN` и проверяет реальный цикл документов на уже мигрированной PostgreSQL, включая `/conspect/questions` и `/conspect/pdf`. Benchmark измеряет последовательный разбор пятистраничного PDF и upload через ASGI TestClient. Результат upload характеризует локальный путь с тестовым хранилищем и репозиторием; полный замер с реальными JWT и MinIO выполняется отдельно.

## Подключение к общему приложению

### Обновление embeddings справочника

Примените общую схему БД: миграции `03`–`05` уже добавляют поля поиска и
историю. Для локального запуска используйте Python из того же окружения, что и
backend.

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

Qwen выключен по умолчанию. Для вызова внешней модели нужны `QWEN_ENABLED=true`, `QWEN_URL`, `QWEN_MODEL` и при необходимости `QWEN_API_KEY`, а также явный заголовок `X-External-AI-Consent: true` на `/conspect/questions` и `/conspect/pdf`. Без согласия используются шаблонные вопросы, а ответ содержит `X-Qwen-Status: consent_required`. Поиск обращается к внешнему embeddings API только при настроенном `EMBEDDINGS_URL` и том же заголовке согласия; иначе работает текстовый поиск.

### Настройки приложения

Штатный `medassist.main:app` создаётся через `create_default_app()`: подключены JWT, `PostgresDocumentRepository`, `PostgresIdentityRepository`, MinIO, аудит и поиск. При старте обязателен `JWT_SECRET` не короче 32 байт; при отсутствии секрета импорт приложения завершается ошибкой с явным сообщением. `GET /healthz` отвечает за liveness, `GET /readyz` проверяет БД и MinIO и отдаёт `503`, пока зависимости недоступны. Для тестовых реализаций можно напрямую вызвать `create_app(authenticate=..., identity_repository=..., repository=..., storage=..., audit=..., aliases=...)`. Демо-пользователь для медицинских данных не предусмотрен. Параметры и требования к транзакциям описаны в [docs/api.md](docs/api.md).

Для CORS задайте `CORS_ORIGINS` как JSON-массив точных источников. Без этой переменной список пуст. Лимиты по умолчанию предварительные, на один процесс и на ключ в скользящем окне в 60 секунд. `UPLOAD_LIMIT=10`, `LOGIN_LIMIT=10`, `SEARCH_LIMIT=60`. Upload использует ID аутентифицированного пользователя. Login и search могут создавать свои экземпляры `RateLimiter` с соответствующими настройками.
