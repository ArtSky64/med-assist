# Инструкция по интеграции Frontend с MedAssist API

Актуальный машиночитаемый контракт описан в [openapi.json](./openapi.json), текстовая спецификация — в [api.md](./api.md).

---

## 1. Базовый URL, запуск backend и CORS

- **Base URL по умолчанию**: `http://127.0.0.1:8000` (или `http://localhost:8000`, порт задаётся через `BACKEND_PORT`).
- **Интерактивная документация**:
  - Swagger UI: `http://127.0.0.1:8000/docs`
  - Схема OpenAPI: `http://127.0.0.1:8000/openapi.json`
- **Команда запуска через Docker Compose** (после настройки `.env` из `.env.example`):

```sh
docker compose up --build --wait
```

- **Локальный запуск backend** (из виртуального окружения Python 3.12):

```sh
uvicorn medassist.main:app --host 127.0.0.1 --port 8000
```

- **CORS**: список разрешённых origin задаётся в `.env` строгим JSON-массивом без хвостового слэша. Если фронтенд открывается и по `localhost`, и по `127.0.0.1`, должны быть указаны оба адреса:

```env
CORS_ORIGINS=["http://localhost:5173","http://127.0.0.1:5173"]
```

Разрешённые заголовки: `Authorization`, `Content-Type`, `X-External-AI-Consent`. Backend возвращает заголовок `X-Qwen-Status`. Разрешённые методы: `GET`, `POST`, `PUT`, `DELETE`, `OPTIONS`.

> **Важно про реальный режим (без моков):** при отключении `VITE_USE_MOCKS` фронтенд должен работать только через реальный HTTP-клиент. Нельзя подменять ошибки `404` / `503` / неподключённые функции данными из локального мок-хранилища.

---

## 2. Аутентификация и жизненный цикл сессии

> Контракт ниже активен: `medassist.main:app` создаётся через `create_default_app()`, подключает PostgreSQL-репозитории документов и identity, MinIO, аудит и JWT. [openapi.json](./openapi.json) сгенерирован из этого приложения и содержит все перечисленные маршруты. `GET /healthz` — liveness, `GET /readyz` — readiness (проверяет БД и MinIO; `503` до завершения миграции/seed или при недоступности зависимостей).

- **Схема авторизации**: `HTTPBearer` — заголовок `Authorization: Bearer <access_token>`.
- **Публичные эндпоинты (без токена)**:
  - `POST /auth/register`
  - `POST /auth/login`
- Все остальные маршруты требуют валидный JWT.

### Поток регистрации и входа
1. `POST /auth/register` принимает `{ email, password, consent }`.
   - `password`: 8–128 символов.
   - `consent`: **обязательно `true`** (время согласия выставляет сервер).
   - Возвращает `201 UserResponse` (без токена). Дубликат email возвращает `409`.
2. Сразу после регистрации фронтенд вызывает `POST /auth/login` с `{ email, password }`.
   - Возвращает `200 TokenResponse`: `{ access_token, token_type: "bearer", expires_in }` (`expires_in` в секундах, по умолчанию `1800` = 30 минут, настройка сервера `30–60` мин).
   - Неверные данные -> `401`, превышение лимита попыток (`LOGIN_LIMIT=10` за 60с по IP) -> `429`.
3. При необходимости загрузить профиль/пользователя: `GET /me` и `GET /me/profile`.
4. **Refresh-токенов в системе нет.** При получении `401` на любом защищённом запросе или по истечении `expires_in` фронтенд обязан очистить токен и состояние Pinia и перевести пользователя на страницу входа.

---

## 3. Критичные правила форматов данных

### 3.1. Числа анализов (Decimal строками)
Поля `value`, `ref_min`, `ref_max` в ответах API (`LabResult`, `LabResultResponse`, `InsightResponse`) сериализуются как **строки** (`"132.5000"`, `"132.5"` или `null`), чтобы не терять точность `NUMERIC(12,4)`.
- В запросах редактирования (`PUT /lab-results/{id}`) и ручного ввода (`POST /documents/{id}/results`) backend принимает как строку (`"132.5"`), так и число (`132.5`), либо `null`.
- Не форматируйте значения через `float` перед обратной отправкой на сервер; отображайте строку как есть либо с контролируемым округлением только для UI.

### 3.2. Отсутствующие значения и массивы
- Отсутствующие скалярные поля всегда `null` (не пустая строка `""` и не `0`).
- Отсутствующие списки всегда `[]` (`items`, `results`, `warnings`, `parse_warnings`, `allergies`, `chronic_conditions`).

### 3.3. Идентификаторы, даты и время
- **UUID**: строки формата UUID v4 (`id`, `document_id`, `user_id`, `medical_event_id`).
- **Даты (`date`)**: `YYYY-MM-DD` (`date_of_birth`, `event_date`, `date_issued`, `expires_at`).
- **Дата и время (`date-time`)**: ISO 8601 с часовым поясом (`2026-11-08T12:00:00Z`).
- **`measured_at` при загрузке PDF**: принимает `YYYY-MM-DD` или ISO 8601 **с обязательным часовым поясом** (`Z` или `+03:00`). Передача даты-времени без таймзоны (например `2026-11-08T12:00:00`) вернёт `422`.

### 3.4. Пагинация
Единый контракт ответа для списков (`GET /documents`, `GET /medical-events`, `GET /search`):

```json
{
  "items": [],
  "total": 0,
  "limit": 50,
  "offset": 0
}
```

Всегда проверяйте `total` относительно `offset + items.length` (особенно в `/medical-events` и `/documents`), чтобы фронтенд не терял записи за пределами первой страницы.

---

## 4. Единый адаптер ошибок HTTP

На стороне API поле `detail` в JSON-ответе при ошибках может иметь **три формата**:

| Формат `response.data.detail` | Когда встречается | Пример |
| --- | --- | --- |
| **Строка (`string`)** | Бизнес-ошибки: `401`, `404`, `409`, `422` (границы `ref_min > ref_max`, конспект без подтверждённых данных, пустой поиск), `429`, `503` | `{"detail": "Документ не найден или недоступен"}` |
| **Объект (`ErrorDetail`)** | Ошибки файла и таймаута в `POST /documents/upload` (`413`, `415`, `422`, `504`) | `{"detail": {"code": "PARSE_NO_TEXT_LAYER", "message": "..."}}` |
| **Массив (`ValidationError[]`)** | Ошибки типов/параметров FastAPI / Pydantic (`422`) | `{"detail": [{"loc": ["query", "limit"], "msg": "...", "type": "..."}]}` |

### Сводная таблица критичных кодов
- `401 Unauthorized` — отсутствует, недействителен или истёк JWT -> сброс сессии и редирект на `/login`.
- `404 Not Found` — запись не существует **или** принадлежит другому пользователю (намеренно не различаются).
- `409 Conflict` — дубликат email при регистрации, дубликат `indicator_code` при ручном добавлении результата, конфликт конкурентного удаления во время парсинга.
- `413 / 415` — слишком большой PDF (> 10 МиБ), не `application/pdf` или отсутствует сигнатура `%PDF`.
- `422 Unprocessable Entity` — невалидные поля, `ref_min > ref_max`, битый/зашифрованный/нетекстовый/слишком длинный (> 5 стр.) PDF, `> 20` ID в конспекте или нет подтверждённых результатов.
- `429 Too Many Requests` — превышен лимит запросов в 60-секундном окне (`LOGIN_LIMIT=10`, `UPLOAD_LIMIT=10`, `SEARCH_LIMIT=60`).
- `503 Service Unavailable` — недоступна БД, MinIO или сервис ещё не подключён.
- `504 Gateway Timeout` — превышен 15-секундный лимит обработки PDF (`PARSE_TIMEOUT`).

---

## 5. Специфика интеграции по экранам

### 5.1. Профиль и удаление аккаунта (`/me`, `/me/profile`, `DELETE /me`)
- `GET /me/profile` возвращает личные поля пользователя и медицинский профиль (`blood_type`, `allergies`, `chronic_conditions`, `notes`).
- `PUT /me/profile` — частичное обновление: передавайте только изменённые поля; пол (`sex`) принимает `"M"`, `"F"` или `null`.
- Серверное хранение фото/аватара профиля в API отсутствует — не отправляйте файлы аватара на backend.
- `DELETE /me` (`204 No Content`): полностью удаляет пользователя, все его документы, результаты, события и PDF-файлы из MinIO, обезличивает аудит.
  - Требовать явное подтверждение пользователя перед вызовом.
  - Очищать локальную сессию и токен **только после `204`**. При `401` / `404` / `503` показывать ошибку и не имитировать удаление.

### 5.2. Медицинские события (`/medical-events`)
- Допустимые значения `event_type`: `surgery`, `hospitalization`, `vaccination`, `chronic_condition`, `other`.
- Фильтр `GET /medical-events?limit=50&offset=0&event_type=...`.
- Флаг `is_significant: true` автоматически включает событие в конспект и генерацию вопросов врачу.
- У медицинского события нет поля `document_id`.

### 5.3. Загрузка PDF (`/documents/upload`)
- `Content-Type: multipart/form-data`, обязательное поле `file`, опциональные `template` (`"basic"` | `"extended"`) и `measured_at`.
- **Запрос синхронный, polling не используется.** Серверный таймаут парсинга — 15 секунд, поэтому клиентский таймаут Axios/fetch должен быть минимум `20000 мс`. Блокируйте повторный клик кнопки загрузки на время ожидания.
- Коды ошибок в `detail.code`:
  - `PARSE_FILE_TOO_LARGE` (`413`)
  - `PARSE_UNSUPPORTED_MIME` (`415`)
  - `PARSE_INVALID_SIGNATURE` (`415`)
  - `PARSE_INVALID_PDF` (`422`)
  - `PARSE_ENCRYPTED` (`422`)
  - `PARSE_TOO_MANY_PAGES` (`422`)
  - `PARSE_NO_TEXT_LAYER` (`422`)
  - `PARSE_TIMEOUT` (`504`)
- **Проверка результата при `201 Created`**: статус `201` возвращается и в случае, когда файл сохранён, но парсер не нашёл ни одного показателя (`parsing.status === "failed"`, `parsing.parse_error_code === "PARSE_NO_INDICATORS"`). В этом случае **нельзя** показывать экран успеха парсинга — сообщите пользователю, что показатели не распознаны, и предложите проверить/добавить их вручную или загрузить другой бланк.
- Предупреждения парсера `parsing.warnings`: `duplicate_indicator`, `unknown_indicator`, `unparseable_value`, `missing_value`, `negative_value`, `bounded_value`, `sex_reference_pending`, `invalid_reference`, `low_coverage`.

### 5.4. Список документов и сроки действия (`/documents`, `/documents/{id}`)
- Используйте **только серверное поле `validity_status`**: `"valid"`, `"expiring"`, `"expired"`, `"unknown"`.
- **Нельзя пересчитывать срок действия на фронтенде** и нельзя зашивать фиксированный срок (например, 14 дней). Не путайте `measured_at` (дата анализа) и `expires_at` (дата окончания действия документа).
- В саму дату окончания статус равен `"expiring"`, а `"expired"` наступает со следующего дня.
- Статус `"unknown"` означает отсутствие утверждённого правила или даты — отображайте нейтральный бейдж, без красного предупреждения о просрочке.
- Загрузка оригинального PDF через отдельный download-эндпоинт в API не предусмотрена; для печати и врача используется `GET /conspect/pdf`.
- `DELETE /documents/{id}` возвращает `204` (или `503`, если не удалось удалить объект из MinIO).

### 5.5. Проверка, правка и подтверждение результатов (`/documents/{id}/results`, `/lab-results/{id}`, `/documents/{id}/confirm`)
- Для каждой строки показывайте `indicator_code`, `raw_value`, `value`, `unit`, `ref_min`, `ref_max`, `ref_text`, `ref_sex`, `parse_confidence`, `needs_review`, `is_confirmed_by_user`.
- **Раздельные референсы М/Ж**: если в бланке две колонки (М и Ж), парсер выставляет предупреждение `sex_reference_pending`, записывает текст обоих диапазонов в `ref_text` (`"М: ... | Ж: ..."`), оставляя `ref_min = null`, `ref_max = null`, `ref_sex = null`. **Фронтенд не должен автоматически выбирать диапазон за пользователя** — выбор пола (`"M"` | `"F"`) и ввод границ делает сам пользователь через `PUT /lab-results/{id}`.
- **`PUT /lab-results/{id}`**:
  - Отправляйте только редактируемые поля (`value`, `unit`, `ref_min`, `ref_max`, `ref_sex`).
  - Явно переданный в `PUT` `ref_text` сохраняется как есть. Если запрос меняет `ref_min`, `ref_max` или `ref_sex` и не передаёт `ref_text`, сервер обнуляет `ref_text`, чтобы не показывать устаревший текст; чтобы оставить текст, передайте его явно.
  - Если указаны обе границы, должно выполняться `ref_min <= ref_max` (иначе `422`).
  - **Важно:** любое изменение строки через `PUT` автоматически сбрасывает `is_confirmed_by_user = false`. UI должен обновить состояние строки и снова предложить подтверждение документа.
- **`POST /documents/{id}/confirm`**:
  - Переводит все строки документа в `is_confirmed_by_user = true`, `needs_review = false` и возвращает `{ document_id, confirmed_count }`.
  - Качественные показатели (где `value === null`, но заполнен `raw_value`) также подтверждаются этим запросом.
- **`POST /documents/{id}/results`** (ручное добавление):
  - Добавляет строку с `source: "manual"`, `needs_review: true` и `is_confirmed_by_user: false`; для попадания в аналитику и конспект нужно подтверждение через `POST /documents/{id}/confirm`.
  - Повторный `indicator_code` в том же документе возвращает `409`.
  - Канонические коды показателей из справочника БД: `HGB`, `RBC`, `HCT`, `PLT`, `WBC`, `MCV`, `MCH`, `MCHC`, `RDW`, `RDW_CV`, `RDW_SD`, `MPV`, `NEUT_ABS`, `NEUT_PCT`, `LYMPH_ABS`, `LYMPH_PCT`, `MONO_ABS`, `MONO_PCT`, `EOS_ABS`, `EOS_PCT`, `BASO_ABS`, `BASO_PCT`, `FERRITIN`, `IRON`, `B12`, `FOLATE`, `VITAMIN_D`, `TSH` (не смешивать `RDW` с `RDW_CV` / `RDW_SD`).

### 5.6. Отклонения и поиск (`/insights/me`, `/search`)
- **`GET /insights/me`**:
  - Возвращает аналитику **только по подтверждённым** (`is_confirmed_by_user === true`) результатам. Если документ загружен, но ещё не подтверждён — его показателей здесь не будет.
  - `status`: `"below"` | `"above"` | `"in_range"` | `"unknown"` (например, когда отсутствуют `value`, единица или обе числовые границы).
  - `rule`: сработавшее клиническое правило (`{ id, attention_level: "info" | "attention" | "important", explanation }`) или `null`.
- **`GET /insights/me/history/{indicator_code}`** возвращает датированные числовые точки одной единицы с пагинацией. Передавайте `unit`, `limit` и `offset`.
- **`GET /documents/{document_id}/results/{result_id}/explanation`** возвращает справочное пояснение, статус контекста, источники и подсказку, с кем обсудить результат.
- **`GET /search`**:
  - Query: `q` (обязателен, 1–200 непустых символов), `limit` (1–100, default 20), `offset` (>= 0, default 0).
  - `used_fallback: true` обозначает штатный текстовый поиск без согласия или при недоступности embeddings.

### 5.7. Конспект для приёма врача (`/conspect/questions`, `/conspect/pdf`)
- Массив `document_ids` в query передаётся **повторяющимися параметрами без квадратных скобок**:
  `GET /conspect/questions?document_ids=<uuid1>&document_ids=<uuid2>`
- Ограничения:
  - от `1` до `20` UUID (`> 20` или пусто -> `422`);
  - все документы должны принадлежать пользователю (хотя бы один чужой/несуществующий ID -> `404` на весь запрос);
  - среди выбранных документов должен быть хотя бы один подтверждённый результат (иначе `422`).
- В `GET /conspect/questions` поле `generated_by` принимает `"template"` или `"qwen"`. При выключенном/недоступном AI сервер автоматически отдаёт шаблонные вопросы (`"template"`), что считается нормальной работой.
- Передавайте `X-External-AI-Consent: true` для поиска или конспекта только после явного согласия пользователя на внешнюю обработку. Оба маршрута конспекта возвращают `X-Qwen-Status`.
- В `GET /conspect/pdf` запрашивайте бинарный поток (`responseType: "blob"`) и сохраняйте/открывайте `Blob` с типом `application/pdf`. При статусе ошибки (`4xx`/`5xx`) прочитайте текст ошибки из `Blob` и распарсите JSON `{ detail }`.

---

## 6. Готовые фрагменты для Axios-клиента (Vue 3 / TypeScript)

### 6.1. Сериализация `document_ids` и извлечение ошибок

```ts
import axios, { AxiosError } from "axios";

export const api = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:8000",
  timeout: 15000,
});

api.interceptors.request.use((config) => {
  const token = localStorage.getItem("access_token");
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

export interface NormalizedApiError {
  status: number;
  code: string | null;
  message: string;
}

export async function normalizeApiError(error: unknown): Promise<NormalizedApiError> {
  if (!(error instanceof AxiosError)) {
    return { status: 0, code: null, message: "Неизвестная ошибка сети" };
  }
  const status = error.response?.status ?? 0;
  let data: any = error.response?.data;

  if (data instanceof Blob) {
    try {
      data = JSON.parse(await data.text());
    } catch {
      return { status, code: null, message: "Ошибка загрузки файла" };
    }
  }

  const detail = data?.detail;
  if (typeof detail === "string") {
    return { status, code: null, message: detail };
  }
  if (detail && typeof detail === "object" && !Array.isArray(detail)) {
    return { status, code: detail.code ?? null, message: detail.message ?? "Ошибка запроса" };
  }
  if (Array.isArray(detail) && detail.length > 0) {
    return {
      status,
      code: "VALIDATION_ERROR",
      message: detail.map((item) => item.msg).join("; "),
    };
  }
  return { status, code: null, message: error.message || "Сервер недоступен" };
}
```

### 6.2. Вызов `upload`, вопросов и скачивания PDF-конспекта

```ts
export async function uploadAnalysisPdf(
  file: File,
  options?: { template?: "basic" | "extended"; measured_at?: string },
) {
  const form = new FormData();
  form.append("file", file);
  if (options?.template) form.append("template", options.template);
  if (options?.measured_at) form.append("measured_at", options.measured_at);

  const { data } = await api.post("/documents/upload", form, {
    timeout: 25000,
  });
  return data;
}

function buildDocumentIdsParams(documentIds: string[]): URLSearchParams {
  const params = new URLSearchParams();
  for (const id of documentIds) {
    params.append("document_ids", id);
  }
  return params;
}

export async function fetchConspectQuestions(documentIds: string[]) {
  const { data } = await api.get("/conspect/questions", {
    params: buildDocumentIdsParams(documentIds),
  });
  return data;
}

export async function downloadConspectPdf(documentIds: string[]): Promise<Blob> {
  const { data } = await api.get("/conspect/pdf", {
    params: buildDocumentIdsParams(documentIds),
    responseType: "blob",
  });
  return data;
}
```

---

## 7. Чек-лист проверки после переключения на реальный API

1. Регистрация с `consent: true` -> автоматический `login` -> сохранение JWT -> получение `/me` и `/me/profile`.
2. Редактирование профиля (`PUT /me/profile`) и CRUD медицинских событий (`GET/POST/PUT/DELETE /medical-events`, фильтрация и пагинация).
3. Загрузка PDF (`POST /documents/upload`) с проверкой:
   - валидный PDF (`201`, `parsing.status === "parsed"`);
   - PDF без показателей (`201`, `parsing.status === "failed"`, `PARSE_NO_INDICATORS` — корректное предупреждение, не успех);
   - не-PDF / зашифрованный / > 5 страниц / > 10 МиБ -> понятное сообщение по `detail.code`.
4. Проверка строк результата: явная передача `ref_text` при изменении границ, выбор пола `M`/`F`, редактирование значений (`PUT /lab-results/{id}` сбрасывает `is_confirmed_by_user`), ручное добавление (`POST /documents/{id}/results`, обработка `409`), подтверждение (`POST /documents/{id}/confirm`).
5. Проверка `GET /insights/me` (появляются только подтверждённые результаты) и `GET /search` (корректная работа при `used_fallback: true`).
6. Проверка конспекта: ограничение 1..20 документов, сообщение при отсутствии подтверждённых результатов (`422`), просмотр вопросов и скачивание PDF (`GET /conspect/pdf`).
7. Удаление документа (`DELETE /documents/{id}`) и удаление аккаунта (`DELETE /me`) с очисткой сессии только после `204`.
8. Истёкший или отсутствующий токен (`401`) возвращает пользователя на экран входа без зависаний.
