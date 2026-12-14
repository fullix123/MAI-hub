#!/usr/bin/env python
"""Django's command-line utility for administrative tasks."""
import os
import sys


def _bootstrap_local_db() -> None:
    """Автоматически создать локальную SQLite БД и загрузить группы МАИ при первом runserver."""
    if len(sys.argv) < 2 or sys.argv[1] != 'runserver':
        return
    if os.environ.get('RUN_MAIN') == 'true':
        return
    if any(arg in ('-h', '--help') for arg in sys.argv[2:]):
        return

    import django
    from django.conf import settings
    from django.core.management import call_command
    from django.db import connections
    from django.db.migrations.executor import MigrationExecutor

    django.setup()
    connection = connections['default']
    if settings.DATABASES['default']['ENGINE'] != 'django.db.backends.sqlite3':
        return

    executor = MigrationExecutor(connection)
    targets = executor.loader.graph.leaf_nodes()
    if executor.migration_plan(targets):
        print('[INFO] Первый запуск или обновление схемы: создание/обновление базы данных (migrate)...')
        call_command('migrate', interactive=False, verbosity=1)

    from core.models import StudyGroup

    if not StudyGroup.objects.exists():
        print('[INFO] Таблица учебных групп пуста — загрузка каталога групп МАИ...')
        try:
            call_command('load_mai_groups', if_empty=True, verbosity=1)
        except Exception as error:
            print(
                f'[WARN] Не удалось загрузить группы МАИ ({error}). '
                'Сервер всё равно запущен; при необходимости добавьте группы вручную:\n'
                '       python manage.py load_mai_groups --groups М3О-236БВ-25 М8О-201Б-23'
            )


def main():
    """Run administrative tasks."""
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'mai_hub.settings')
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "Couldn't import Django. Are you sure it's installed and "
            "available on your PYTHONPATH environment variable? Did you "
            "forget to activate a virtual environment?"
        ) from exc
    _bootstrap_local_db()
    execute_from_command_line(sys.argv)


if __name__ == '__main__':
    main()
