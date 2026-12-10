"""Management-команда для загрузки учебных групп МАИ в таблицу StudyGroup."""

from urllib.error import HTTPError, URLError

from django.core.management.base import BaseCommand, CommandError

from core.models import StudyGroup
from core.services.mai_schedule import fetch_mai_groups, get_cached_group_metadata


class Command(BaseCommand):
    help = "Загрузить список учебных групп МАИ с сайта расписания или добавить вручную."

    def add_arguments(self, parser):
        parser.add_argument(
            "--institute",
            help="Загрузить группы только указанного факультета/института (например, 'Институт №8').",
        )
        parser.add_argument(
            "--groups",
            nargs="+",
            help="Добавить указанные группы напрямую без запроса к сайту МАИ.",
        )
        parser.add_argument(
            "--if-empty",
            action="store_true",
            help="Выполнить загрузку только если таблица StudyGroup пока пуста.",
        )

    def handle(self, *args, **options):
        if options.get("if_empty") and StudyGroup.objects.exists():
            self.stdout.write("Таблица StudyGroup уже заполнена — загрузка пропущена.")
            return

        manual_groups = options.get("groups")
        if manual_groups:
            names = [name.strip() for name in manual_groups if name.strip()]
        else:
            try:
                names = fetch_mai_groups(institute=options.get("institute"))
            except (HTTPError, URLError, OSError, ValueError) as error:
                raise CommandError(f"Не удалось загрузить список групп МАИ: {error}") from error

        if not names:
            self.stdout.write(self.style.WARNING("Список групп пуст — ничего не добавлено."))
            return

        valid_names = sorted({name[:50] for name in names if name})
        existing = {
            group.name: group
            for group in StudyGroup.objects.filter(name__in=valid_names)
        }
        to_create = []
        to_update = []
        for name in valid_names:
            meta = None if manual_groups else get_cached_group_metadata(name)
            faculty = meta.faculty[:120] if meta else ""
            level = meta.level[:120] if meta else ""
            course = meta.course[:16] if meta else ""
            if name not in existing:
                to_create.append(
                    StudyGroup(name=name, faculty=faculty, level=level, course=course)
                )
            elif meta and (
                existing[name].faculty != faculty
                or existing[name].level != level
                or existing[name].course != course
            ):
                group = existing[name]
                group.faculty = faculty
                group.level = level
                group.course = course
                to_update.append(group)

        if to_create:
            StudyGroup.objects.bulk_create(to_create, ignore_conflicts=True)
        if to_update:
            StudyGroup.objects.bulk_update(to_update, ["faculty", "level", "course"])

        self.stdout.write(
            self.style.SUCCESS(
                f"Готово: добавлено новых групп — {len(to_create)}, обновлено — {len(to_update)}, всего в каталоге — {len(valid_names)}."
            )
        )
