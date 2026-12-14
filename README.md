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

## Быстрый запуск с нуля (просто копируйте команды)

> **Важно про `.env` и ключи:** файл `.env` (с токеном бота и секретами) и база `db.sqlite3` добавлены в `.gitignore` и **никогда не публикуются в GitHub**. В репозитории лежит только безопасный шаблон `.env.example`.

### Вариант 1. Открыть готовый работающий сайт (без установки)

Сайт уже развёрнут на Render: `https://mai-hub-rvbe.onrender.com`  
*(На бесплатном тарифе после 15 минут простоя первое открытие занимает ~30–50 секунд, пока сервер проснётся.)*

Telegram-бот сервиса: `@mai_hub_notifications_bot` (привязывается в разделе **Профиль** после входа на сайт).

### Вариант 2. Запустить сайт локально на своём компьютере

**Ничего вручную создавать в БД не нужно:** при первом запуске `python manage.py runserver` автоматически создастся файл `db.sqlite3`, применятся все 8 миграций и загрузятся учебные группы МАИ (при наличии интернета). Локальный сайт работает даже **без** файла `.env`.

#### 1) Скачайте репозиторий и перейдите в папку проекта

```bash
git clone https://github.com/fullix123/MAI-hub.git
cd MAI-hub
```

#### 2) Создайте виртуальное окружение и установите зависимости

**Windows (PowerShell):**
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

**Windows (CMD / командная строка):**
```bat
python -m venv .venv
.venv\Scripts\activate.bat
pip install -r requirements.txt
```

**macOS / Linux:**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

*(Если на Windows PowerShell запрещает `Activate.ps1`, можно просто не активировать окружение, а писать `.\.venv\Scripts\python.exe` вместо `python` и `.\.venv\Scripts\pip.exe` вместо `pip`.)*

#### 3) *(По желанию)* Создайте локальный `.env` из шаблона

```powershell
# Windows (PowerShell или CMD):
copy .env.example .env

# macOS / Linux:
cp .env.example .env
```

В шаблоне `.env.example` по умолчанию включён локальный режим `DJANGO_DEBUG=True`, поэтому сайт сразу откроется со всеми стилями и без ошибок ключа. Для подключения своего Telegram-бота укажите внутри `.env` свой `TELEGRAM_BOT_TOKEN` (полученный у `@BotFather`).

#### 4) Запустите сервер (БД создастся автоматически)

```bash
python manage.py runserver
```

После запуска откройте в браузере: **`http://127.0.0.1:8000`**

Нажмите **«Зарегистрироваться»**, придумайте логин/пароль и выберите любую из загруженных учебных групп МАИ (например, `М3О-236БВ-25`).

> Если компьютер без доступа к интернету и при старте появилось предупреждение `[WARN] Не удалось загрузить группы МАИ`, добавьте тестовые группы вручную одной командой:
> ```bash
> python manage.py load_mai_groups --groups М3О-236БВ-25 М8О-201Б-23
> ```

#### 5) *(Опционально)* Доступ в админ-панель `/admin/`

```bash
python manage.py createsuperuser
```

После этого откройте `http://127.0.0.1:8000/admin/`.

### Вариант 3. Запуск в 1 клик на Windows (`start_.bat`)

Если `.venv` и зависимости из шага 2 уже установлены, просто запустите двойным кликом **`start_.bat`** — скрипт сам проверит проект, создаст `.env` из `.env.example` (если его нет), применит миграции, загрузит группы МАИ (`--if-empty`), запустит сайт (локально или через Cloudflare/ngrok) и при наличии `TELEGRAM_BOT_TOKEN` поднимет Telegram-бота в отдельном окне.

---

## Telegram-бот и проверка запросов к БД через консоль

Веб-интерфейс работает на Django (`http://127.0.0.1:8000`), а Telegram-бот (`@mai_hub_notifications_bot`) подключается к той же базе данных через Django ORM.

### 1) Проверка и запросы к БД прямо из консоли (работают без токена и без браузера)

Вывести статистику по всем таблицам базы данных:
```bash
python manage.py shell -c "from django.contrib.auth.models import User; from core.models import StudyGroup, StudentProfile, Subject, Note, NoteFile, MarkedCredit, TelegramNotificationLog, StoredFile; print('Users:', User.objects.count(), '| Groups:', StudyGroup.objects.count(), '| Profiles:', StudentProfile.objects.count(), '| Subjects:', Subject.objects.count(), '| Notes:', Note.objects.count(), '| Files:', NoteFile.objects.count(), '| MarkedCredits:', MarkedCredit.objects.count(), '| TelegramLogs:', TelegramNotificationLog.objects.count(), '| StoredFiles:', StoredFile.objects.count())"
```

Посмотреть первые 10 учебных групп МАИ:
```bash
python manage.py shell -c "from core.models import StudyGroup; print(list(StudyGroup.objects.values_list('name', flat=True)[:10]))"
```

Посмотреть отмеченные зачёты и статус уведомлений Telegram:
```bash
python manage.py shell -c "from core.models import MarkedCredit, TelegramNotificationLog; print('MarkedCredits:', list(MarkedCredit.objects.values('user__username', 'subject', 'date')[:10])); print('ReminderLogs:', list(TelegramNotificationLog.objects.values('user__username', 'event_date', 'days_before')[:10]))"
```

Открыть интерактивную SQL-консоль (SQLite / PostgreSQL):
```bash
python manage.py dbshell
```

### 2) Запуск Telegram-бота и рассылки из консоли

Чтобы запустить Telegram-бота локально от своего имени, вставьте ваш токен от `@BotFather` в локальный файл `.env` (в строку `TELEGRAM_BOT_TOKEN=...`, **не коммитьте `.env`**).

```bash
# Во втором терминале (постоянный приём команд /start, /exams, /stop и рассылка):
python manage.py run_telegram_bot

# Разовая проверка и отправка положенных напоминаний из БД (без ожидания 12:00 МСК):
python manage.py send_exam_reminders --ignore-time
```

*(Без `TELEGRAM_BOT_TOKEN` веб-сайт, конспекты, формулы, расписание и ручная отметка зачётов работают полностью.)*

### 3) Ручная загрузка групп или миграций (если нужно)

```bash
python manage.py migrate
python manage.py load_mai_groups --if-empty
```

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
