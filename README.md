# МАИ Студент (`mai_hub`)

Веб-сервис для студентов МАИ на базе **Django**: личные и групповые конспекты в Markdown с формулами LaTeX, хранение учебных файлов (на диске или в PostgreSQL), актуальное расписание пар и экзаменов МАИ, персональный выбор зачётов и Telegram-бот напоминаний о сессии.

Развёрнутая версия на Render: `https://mai-hub-rvbe.onrender.com`

## Возможности

- **Личное пространство предметов и конспектов**: сетка карточек предметов с цветовыми маркерами, поиск конспектов, прикрепление и потоковое скачивание файлов (с автоматическим удалением вложений по сигналу `post_delete`).
- **Markdown + LaTeX редактор**: встроенный редактор `EasyMDE` с предпросмотром формул (`KaTeX`), серверный рендеринг (`Markdown`) и санитизация HTML (`nh3`) для защиты от XSS, экспорт конспекта в `.md` по RFC 5987.
- **Обмен конспектами с учебной группой**: публикация выбранного конспекта для одногруппников (доступ только на чтение внутри своей группы).
- **Интерфейс по макету Figma**: переиспользуемая дизайн-система на чистом CSS (`@layer`), векторный фон на рабочих экранах (`airplane-departure.svg`, `cloud-*.svg`), строгий светлый стиль форм, прогрессивное улучшение на Vanilla JS (`<dialog>`, Popover API, ARIA Combobox для поиска среди учебных групп).
- **Интеграция с расписанием МАИ и выбор зачётов**:
  - автоматический импорт предметов группы из расписания и просмотр расписания по неделям с кэшированием;
  - **отметка зачётов в 1 клик** прямо на карточке пары (`MarkedCredit`, AJAX-обновление без перезагрузки + fallback `POST`);
  - раздел «Экзамены» с объединённым списком официальных экзаменов/зачётов МАИ, ручных зачётов и обратным отсчётом дней;
  - management-команда `load_mai_groups` (поддержка `--institute`, `--groups`, `--if-empty`).
- **Telegram-бот уведомлений о сессии** (`core/services/telegram_bot.py` на стандартной библиотеке `urllib.request`):
  - привязка аккаунта в профиле по одноразовой ссылке deep-link (срок 30 минут) и переключатель уведомлений;
  - команды `/start`, `/exams`, `/stop`, `/help`;
  - ежедневная рассылка за **7**, **3** и **1 день** до экзаменов и отмеченных зачётов (с `12:00` МСК, с исключением чистых консультаций и защитой от повторов в `TelegramNotificationLog`);
  - поддержка как локального long-polling (`run_telegram_bot`), так и облачной работы через `/telegram/webhook/` и `/telegram/cron-reminders/`.
- **Хранение файлов в PostgreSQL (`DatabaseStorage`) и облачный деплой на Render**:
  - при наличии `DATABASE_URL` (или `USE_DB_MEDIA_STORAGE=True`) вложения сохраняются в таблице `StoredFile` вместо эфемерной ФС контейнера;
  - раздача сжатой статики через `WhiteNoiseMiddleware`, health-check `/healthz/`, Blueprint-конфиг `render.yaml` и скрипт сборки `build.sh`.
- **Информационная безопасность**: хэширование паролей `PBKDF2`, rate limiting (`HTTP 429` + `Retry-After`) на `/login/` и `/register/`, IDOR-защита с возвратом `404`, белый список расширений и лимиты `20`/`50` МБ на вложения, заголовки `nosniff` и `Content-Security-Policy` при выдаче файлов, проверка `DJANGO_SECRET_KEY` при `DJANGO_DEBUG=False`, проверка секретов Webhook/Cron через `hmac.compare_digest`.

## Стек технологий

- Python 3.12+ (Render runtime `3.14.10`) / Django 6.1.3
- SQLite (`db.sqlite3`) локально / PostgreSQL (`psycopg` + `dj-database-url`) и `DatabaseStorage` на Render
- Gunicorn + WhiteNoise (`CompressedStaticFilesStorage`)
- Markdown 3.11.3 + `nh3` 0.3.8 + EasyMDE + KaTeX
- Telegram Bot API (`urllib.request`, Webhook и long-polling)
- Интеграция с МАИ (`core/services/mai_schedule.py`, сертификат `russian_trusted_root_ca_pem.crt`)

## Структура проекта

```text
├── core/
│   ├── management/commands/
│   │   ├── configure_telegram_webhook.py  # Регистрация Webhook на Render/HTTPS
│   │   ├── load_mai_groups.py             # Импорт учебных групп МАИ (--if-empty, --groups)
│   │   ├── run_telegram_bot.py            # Локальный long-polling бот + планировщик
│   │   └── send_exam_reminders.py         # Разовый запуск проверки/отправки напоминаний
│   ├── migrations/                        # Миграции 0001–0008 (вкл. MarkedCredit, StoredFile)
│   ├── services/
│   │   ├── assessments.py                 # Объединение экзаменов МАИ и ручных зачётов
│   │   ├── mai_schedule.py                # Загрузка, кэширование и парсинг расписания МАИ
│   │   └── telegram_bot.py                # Telegram Bot API, deep-link, Webhook, напоминания
│   ├── static/core/
│   │   ├── img/                           # SVG-ассеты фона из Figma (самолёт и облака)
│   │   ├── app.js                         # Поповеры, <dialog>, Combobox, AJAX-зачёты, копирование
│   │   └── styles.css                     # Дизайн-система на базе макета Figma (@layer)
│   ├── templates/core/                    # HTML-шаблоны на базе base.html
│   ├── templatetags/
│   │   ├── markdown_extras.py             # Рендеринг Markdown + LaTeX + защита от XSS
│   │   └── ui_extras.py                   # Цветовые бейджи типов занятий
│   ├── admin.py
│   ├── forms.py
│   ├── models.py                          # 8 моделей + сигнал post_delete автоочистки файлов
│   ├── security.py                        # Rate limiting, доверие к прокси-IP, контроль файлов
│   ├── storage.py                         # Кастомный DatabaseStorage (таблица StoredFile)
│   ├── tests.py                           # 40 модульных и интеграционных тестов (10 классов)
│   ├── urls.py                            # 23 маршрута приложения и интеграций
│   └── views.py
├── mai_hub/
│   ├── env.py                             # Загрузка .env без внешних зависимостей
│   ├── settings.py                        # Настройки локальной среды, Render, PostgreSQL и Telegram
│   └── urls.py
├── .env.example                           # Шаблон переменных окружения
├── .gitignore
├── build.sh                               # Скрипт сборки для Render (collectstatic, migrate, группы)
├── manage.py
├── render.yaml                            # Blueprint-конфигурация Render (Web Service + PostgreSQL)
├── requirements.txt
├── russian_trusted_root_ca_pem.crt
└── start_.bat                             # Быстрый запуск сайта, бота и Cloudflare/ngrok-туннеля
```

## Быстрый старт (локально)

1. Создайте и активируйте виртуальное окружение, установите зависимости:
   ```bash
   python -m venv .venv
   # Windows:
   .venv\Scripts\activate
   pip install -r requirements.txt
   ```

2. Скопируйте `.env.example` в `.env` и задайте параметры (`DJANGO_SECRET_KEY`, `DJANGO_DEBUG`, при необходимости `TELEGRAM_BOT_TOKEN` и `TELEGRAM_BOT_USERNAME`).

3. Примените миграции:
   ```bash
   python manage.py migrate
   ```

4. Загрузите учебные группы МАИ в базу данных (или добавьте вручную для оффлайн-теста):
   ```bash
   python manage.py load_mai_groups
   # или без доступа к сети:
   python manage.py load_mai_groups --groups М8О-201Б-23 М3О-236БВ-25
   ```

5. (Опционально) Создайте суперпользователя для доступа к `/admin/`:
   ```bash
   python manage.py createsuperuser
   ```

6. Запустите локальный сервер (и при необходимости Telegram-бота в режиме long-polling):
   ```bash
   python manage.py runserver
   # во втором терминале (если настроен TELEGRAM_BOT_TOKEN):
   python manage.py run_telegram_bot
   ```
   Разовая проверка отправки уведомлений без ожидания `12:00` МСК:
   ```bash
   python manage.py send_exam_reminders --ignore-time
   ```

### Быстрый запуск на Windows (`start_.bat`)

Сценарий `start_.bat` автоматически проверяет проект (`manage.py check`), применяет миграции, при наличии `TELEGRAM_BOT_TOKEN` запускает `run_telegram_bot` в отдельном окне и позволяет поднять сайт локально либо с публичным HTTPS-туннелем (Cloudflare Tunnel или ngrok).

## Деплой на Render (PostgreSQL + Webhook/Cron)

Проект готов к развёртыванию по Blueprint-файлу `render.yaml`:

- **`build.sh`**: устанавливает зависимости, собирает статику (`collectstatic --noinput`), при наличии `DATABASE_URL` применяет миграции и загружает группы командой `load_mai_groups --if-empty`.
- **Стартовая команда**: `migrate` -> `load_mai_groups --if-empty` -> `configure_telegram_webhook` -> запуск `gunicorn mai_hub.wsgi:application`.
- **Переменные окружения Render**: `DATABASE_URL` (из подключённой PostgreSQL), `DJANGO_DEBUG=False`, `DJANGO_SECRET_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_USERNAME`, `TELEGRAM_WEBHOOK_SECRET`, `TELEGRAM_CRON_SECRET`.
- **Внешний Cron для ежедневных уведомлений**: настройте ежедневный HTTP-запрос (например, на `cron-job.org` в `12:05` по МСК) на адрес `/telegram/cron-reminders/` с заголовком `X-Cron-Secret: <TELEGRAM_CRON_SECRET>` (или `Authorization: Bearer <TELEGRAM_CRON_SECRET>`).

## Запуск тестов

```bash
python manage.py test -v 2
```

В `core/tests.py` содержатся 40 модульных и интеграционных тестов в 10 классах (`MarkdownRenderTests`, `UiHelpersTests`, `MaiScheduleServiceTests`, `LoadMaiGroupsCommandTests`, `AccessControlAndViewsTests`, `EnvLoaderTests`, `SecurityHardeningTests`, `MarkedCreditAndExamsTests`, `TelegramBotAndRemindersTests`, `RenderDeploymentAndDbStorageTests`).
