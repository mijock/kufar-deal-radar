# Kufar Deal Radar

Асинхронный Telegram-бот 24/7 для мониторинга объявлений на `kufar.by`, оценки реальной рыночной стоимости через Vision LLM (Gemini API) по тексту и фото и отправки ссылок на варианты ниже рынка.

## Возможности

- **Работа без Selenium / Playwright:** запросы идут напрямую в JSON API Куфара (`api.kufar.by/search-api/v2/search/rendered-paginated` и детальная карточка объявления при необходимости).
- **Гибкий парсер ссылок:** принимает как обычную ссылку поиска `kufar.by/...`, так и готовую API-ссылку из DevTools, принудительно выставляя сортировку «сначала новые» (`sort=lst.d`).
- **Дедупликация и отслеживание снижения цены:** хранит `ad_id`, `category_id`, `seller_id`, `price_byn`, `last_price_byn` в SQLite. Повторные объявления с той же ценой пропускаются, а при снижении цены лот повторно отправляется в оценку с пометкой старой и новой цены.
- **Четырёхступенчатая оптимизация API:**
  1. Бесплатный предфильтр до вызова LLM (чёрный список продавцов, цена `0`/договорная, диапазон `min-max`, стоп-слова).
  2. Двухпроходный Vision: сжатие фото в памяти (`Pillow`, 768px / JPEG 75). На первом проходе отправляется 1 фото (если описание длиннее 150 символов) или до 2 фото. Второй проход (до 3 дополнительных фото до 1024px) запускается только при `needs_more_photos: true`.
  3. Оценка через эталонный конфиг + таблицу поправок + локальный RAG-lite (до 8 последних разобранных объявлений той же категории за 14 дней из SQLite).
  4. Единая `asyncio.Queue` с одним воркером, паузой `LLM_MIN_INTERVAL_SEC`, автоматическим переключением `LLM_PRIMARY_MODEL` -> `LLM_FALLBACK_MODEL` при `429 ResourceExhausted` и суточным лимитом `LLM_MAX_DAILY_CALLS` (уведомление на 80%, мягкая пауза на 100%).
- **Управление прямо в Telegram:** добавление/редактирование категорий через FSM-мастер, тестовая проверка категории, статистика расхода API и токенов, пауза/запуск мониторинга, блокировка продавцов и фидбек (`Выгодно` / `Мимо`) прямо из алерта.

## Структура проекта

```text
kufar_deal_radar/
├── app/
│   ├── __init__.py
│   ├── config.py
│   ├── logging_config.py
│   ├── scheduler.py
│   ├── db/
│   │   ├── __init__.py
│   │   ├── models.py
│   │   └── repository.py
│   ├── kufar/
│   │   ├── __init__.py
│   │   ├── schemas.py
│   │   ├── url_parser.py
│   │   ├── client.py
│   │   ├── prefilter.py
│   │   └── images.py
│   ├── llm/
│   │   ├── __init__.py
│   │   ├── schemas.py
│   │   ├── base.py
│   │   ├── prompts.py
│   │   ├── gemini_evaluator.py
│   │   └── queue_worker.py
│   └── bot/
│       ├── __init__.py
│       ├── filters.py
│       ├── states.py
│       ├── keyboards.py
│       ├── formatters.py
│       ├── handlers.py
│       └── app.py
├── tests/
│   ├── test_url_parser.py
│   ├── test_prefilter.py
│   ├── test_images.py
│   └── test_fallback_worker.py
├── main.py
├── requirements.txt
├── pytest.ini
├── Dockerfile
├── docker-compose.yml
├── .env.example
└── .gitignore
```

## Быстрый старт (Docker)

1. Скопируйте `.env.example` в `.env` и заполните `BOT_TOKEN`, `ADMIN_IDS`, `GEMINI_API_KEY`:
   ```bash
   cp .env.example .env
   ```
2. Запустите контейнер:
   ```bash
   docker compose up -d --build
   ```
3. Проверьте логи:
   ```bash
   docker compose logs -f
   ```

## Локальный запуск

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python main.py
```

## Запуск тестов

```bash
pytest -v
```
