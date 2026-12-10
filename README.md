# МАИ Студент (`mai_hub`)

Веб-сервис для студентов МАИ на базе **Django**: личные и групповые конспекты в Markdown с формулами LaTeX, хранение учебных файлов, актуальное расписание пар и экзаменов с официального сайта МАИ.

## Возможности

- **Личное пространство предметов и конспектов**: сетка карточек предметов с цветовыми маркерами, просмотр заметок по предмету, прикрепление и скачивание файлов (с автоматическим удалением файлов с диска при удалении заметки).
- **Markdown + LaTeX редактор**: встроенный редактор `EasyMDE` с предпросмотром формул (`KaTeX`), серверный рендеринг (`Markdown`) и санитизация HTML (`nh3`) для защиты от XSS, экспорт конспекта в `.md`.
- **Обмен конспектами с учебной группой**: возможность поделиться выбранным конспектом с одногруппниками (доступ только на чтение внутри своей группы).
- **Интеграция с расписанием МАИ**:
  - автоматический импорт предметов группы из расписания;
  - просмотр расписания на неделю с навигацией и кэшированием;
  - раздел «Экзамены и сессия» с обратным отсчётом дней;
  - management-команда `load_mai_groups` для загрузки каталога групп МАИ.

## Стек технологий

- Python 3.12+ / Django 6.1.3
- SQLite (`db.sqlite3`)
- Markdown + nh3 + EasyMDE + KaTeX
- Интеграция с расписанием МАИ (`core/services/mai_schedule.py`, сертификат `russian_trusted_root_ca_pem.crt`)

## Структура проекта

```text
├── core/
│   ├── management/commands/
│   │   └── load_mai_groups.py   # Импорт учебных групп МАИ в БД
│   ├── services/
│   │   └── mai_schedule.py      # Загрузка, кэширование и парсинг расписания МАИ
│   ├── static/core/
│   │   ├── app.js               # Меню-поповеры, модальный диалог удаления, выбор файлов
│   │   └── styles.css           # Дизайн-система на базе макета Figma
│   ├── templates/core/          # HTML-шаблоны на базе base.html
│   ├── templatetags/
│   │   ├── markdown_extras.py   # Рендеринг Markdown + LaTeX + защита от XSS
│   │   └── ui_extras.py         # Цветовые бейджи типов занятий
│   ├── forms.py
│   ├── models.py
│   ├── security.py            # Rate limiting и проверка загружаемых/выдаваемых файлов
│   ├── tests.py
│   ├── urls.py
│   └── views.py
├── mai_hub/
│   ├── env.py                 # Загрузка переменных окружения из .env
│   ├── settings.py
│   └── urls.py
├── .env.example               # Шаблон переменных окружения
├── .gitignore
├── manage.py
├── requirements.txt
└── russian_trusted_root_ca_pem.crt
```

## Быстрый старт

1. Активируйте виртуальное окружение и установите зависимости:
   ```bash
   python -m venv .venv
   # Windows:
   .venv\Scripts\activate
   pip install -r requirements.txt
   ```

2. При необходимости скопируйте `.env.example` в `.env` и задайте свои настройки (`DJANGO_SECRET_KEY`, `DJANGO_DEBUG`, `DJANGO_ALLOWED_HOSTS`, `DJANGO_CSRF_TRUSTED_ORIGINS`, `MAX_UPLOAD_FILE_SIZE_MB`).

3. Примените миграции:
   ```bash
   python manage.py migrate
   ```

4. Загрузите учебные группы МАИ в базу данных (или добавьте вручную для локального теста):
   ```bash
   python manage.py load_mai_groups
   # или без доступа к сети:
   python manage.py load_mai_groups --groups М8О-201Б-23 М3О-236БВ-25
   ```

5. (Опционально) Создайте суперпользователя для доступа к `/admin/`:
   ```bash
   python manage.py createsuperuser
   ```

6. Запустите локальный сервер:
   ```bash
   python manage.py runserver
   ```

## Запуск тестов

```bash
python manage.py test
```
