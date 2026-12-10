"""Сервис загрузки, кэширования и разбора расписания и списка групп МАИ."""

import argparse
import gzip
import hashlib
import json
import ssl
import sys
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from html.parser import HTMLParser
from pathlib import Path
from typing import Iterable
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request, urlopen

DATE_FORMAT = "%d.%m.%Y"
WEEKDAYS = ("Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье")
EXAM_KEYWORDS = ("экзамен", "зачет", "зачёт", "консультац")
GROUPS_URL = "https://mai.ru/education/studies/schedule/groups.php"
GROUPS_JSON_URL = "https://public.mai.ru/schedule/data/groups.json"
SCHEDULE_URL = "https://public.mai.ru/schedule/data/{digest}.json"
USER_AGENT = "Mozilla/5.0 (compatible; mai-hub/1.0; +https://mai.ru)"
SCHEDULE_CACHE_TIMEOUT = 3600


@dataclass(frozen=True)
class Lesson:
    """Одно занятие группы. Порядок преподавателей и аудиторий соответствует источнику."""

    group: str
    date: date
    start: time
    end: time
    subject: str
    kinds: tuple[str, ...]
    teachers: tuple[str, ...]
    rooms: tuple[str, ...]
    links: tuple[str, ...]


@dataclass(frozen=True)
class MaiGroupCatalogItem:
    """Метаданные учебной группы из каталога МАИ."""

    name: str
    faculty: str = ""
    level: str = ""
    course: str = ""


_CATALOG_METADATA_CACHE: dict[str, MaiGroupCatalogItem] = {}


def _build_ssl_context() -> ssl.SSLContext:
    """Создать SSL-контекст с поддержкой корневого сертификата Минцифры РФ."""
    context = ssl.create_default_context()
    candidates = (
        Path(__file__).resolve().parents[2] / "russian_trusted_root_ca_pem.crt",
        Path(__file__).with_name("russian_trusted_root_ca_pem.crt"),
    )
    for ca_file in candidates:
        if ca_file.is_file():
            context.load_verify_locations(cafile=str(ca_file))
            break
    return context


def _http_get(url: str, timeout: int = 20, retries: int = 2) -> bytes:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json, text/html, */*",
        "Accept-Encoding": "gzip",
    }
    context = _build_ssl_context()
    last_error: Exception | None = None
    for _attempt in range(max(1, retries)):
        request = Request(url, headers=headers)
        try:
            with urlopen(request, timeout=timeout, context=context) as response:
                data = response.read()
                encoding = (response.headers.get("Content-Encoding") or "").lower()
                if "gzip" in encoding:
                    data = gzip.decompress(data)
                return data
        except HTTPError:
            raise
        except (TimeoutError, URLError, OSError) as error:
            last_error = error
    assert last_error is not None
    raise last_error


def load_schedule(group: str) -> dict:
    """Скачать исходный JSON группы и вернуть его в виде словаря."""
    group = group.strip()
    if not group:
        raise ValueError("Укажите название группы.")
    digest = hashlib.md5(group.encode("utf-8"), usedforsecurity=False).hexdigest()
    url = SCHEDULE_URL.format(digest=digest)
    schedule = json.loads(_http_get(url).decode("utf-8"))
    if not isinstance(schedule, dict) or schedule.get("group") != group:
        raise ValueError(f"Источник не вернул расписание группы {group}.")
    return schedule


def parse_time(value: str) -> time:
    """Разобрать время вида '9:00:00', '09:00:00' или '09:00'."""
    if not isinstance(value, str):
        raise ValueError("В расписании отсутствует время занятия.")
    value = value.strip()
    fmt = "%H:%M" if value.count(":") == 1 else "%H:%M:%S"
    return datetime.strptime(value, fmt).time()


def _mapping(value, field: str) -> dict:
    if value is None or value == []:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"Неожиданный формат поля «{field}».")
    return value


def _texts(values: Iterable[object]) -> tuple[str, ...]:
    return tuple(v.strip() for v in values if isinstance(v, str) and v.strip())


def _day_lessons(group: str, day: date, data: dict) -> list[Lesson]:
    lessons = []
    slots = _mapping(data.get("pairs"), "pairs")
    for slot in slots.values():
        for subject, raw in _mapping(slot, "предметы").items():
            entry = _mapping(raw, subject)
            try:
                lesson = Lesson(
                    group=group,
                    date=day,
                    subject=subject.strip(),
                    start=parse_time(entry.get("time_start")),
                    end=parse_time(entry.get("time_end")),
                    kinds=_texts(_mapping(entry.get("type"), "type")),
                    teachers=_texts(_mapping(entry.get("lector"), "lector").values()),
                    rooms=_texts(_mapping(entry.get("room"), "room").values()),
                    links=_texts(entry.get(key) for key in ("lms", "teams", "other")),
                )
            except ValueError as error:
                raise ValueError(f"Ошибка в занятии «{subject}» за {day:%d.%m.%Y}. {error}") from error
            lessons.append(lesson)
    return sorted(lessons, key=lambda lesson: lesson.start)


def parse_schedule(schedule: dict) -> list[Lesson]:
    """Разобрать словарь из load_schedule() или json.load(). Сеть не требуется."""
    if not isinstance(schedule, dict) or not isinstance(schedule.get("group"), str):
        raise ValueError("В JSON расписания отсутствует название группы.")
    group = schedule["group"]
    days = []
    for key, data in schedule.items():
        if key != "group":
            day = datetime.strptime(key, DATE_FORMAT).date()
            days.append((day, _mapping(data, key)))
    lessons = []
    for day, data in sorted(days, key=lambda item: item[0]):
        lessons.extend(_day_lessons(group, day, data))
    return lessons


def get_lessons(group: str) -> list[Lesson]:
    """Вернуть все опубликованные занятия группы в хронологическом порядке."""
    return parse_schedule(load_schedule(group))


def get_cached_lessons(
    group_name: str,
    *,
    force_refresh: bool = False,
) -> tuple[list[Lesson] | None, str | None]:
    """Получить расписание группы с использованием Django cache и обработкой ошибок."""
    from django.core.cache import cache

    cache_key = f"mai_schedule_{group_name}"
    all_lessons = None if force_refresh else cache.get(cache_key)
    if all_lessons is not None:
        return all_lessons, None

    try:
        all_lessons = get_lessons(group_name)
    except HTTPError as error:
        if error.code == 404:
            return None, f"Группа «{group_name}» не найдена на сервере МАИ. Проверьте точное название в админке."
        return None, f"Сервер МАИ вернул ошибку {error.code}."
    except (URLError, OSError, ValueError, json.JSONDecodeError) as error:
        return None, f"Не удалось загрузить расписание для {group_name}: {error}"

    cache.set(cache_key, all_lessons, SCHEDULE_CACHE_TIMEOUT)
    return all_lessons, None


def _week_bounds(day: date) -> tuple[date, date]:
    monday = day - timedelta(days=day.weekday())
    last_day = monday + min(timedelta(days=6), date.max - monday)
    return monday, last_day


def lessons_for_week(lessons: Iterable[Lesson], day: date) -> list[Lesson]:
    """Выбрать из загруженного расписания неделю с понедельника по воскресенье."""
    first, last = _week_bounds(day)
    selected = (lesson for lesson in lessons if first <= lesson.date <= last)
    return sorted(selected, key=lambda lesson: (lesson.date, lesson.start))


def is_exam(lesson: Lesson) -> bool:
    """Проверить, относится ли занятие к сессии."""
    return any(
        keyword in kind.lower()
        for kind in lesson.kinds
        for keyword in EXAM_KEYWORDS
    )


def filter_exams(lessons: Iterable[Lesson]) -> list[Lesson]:
    """Выбрать из загруженного расписания только экзамены, зачёты и консультации."""
    selected = (lesson for lesson in lessons if is_exam(lesson))
    return sorted(selected, key=lambda lesson: (lesson.date, lesson.start))


def get_exams(group: str) -> list[Lesson]:
    """Вернуть все опубликованные экзамены группы в хронологическом порядке."""
    return filter_exams(get_lessons(group))


class _MaiCatalogParser(HTMLParser):
    """Извлекает институты (<select name='department'>) и ссылки на группы (?group=...)."""

    def __init__(self) -> None:
        super().__init__()
        self.current_select: str | None = None
        self.institutes: list[str] = []
        self.groups: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "select":
            self.current_select = attr_map.get("name")
        elif tag == "option" and self.current_select == "department":
            value = (attr_map.get("value") or "").strip()
            if value and value.lower() != "all" and value not in self.institutes:
                self.institutes.append(value)
        elif tag == "a":
            href = attr_map.get("href") or ""
            query = parse_qs(urlparse(href).query)
            if "group" in query:
                group_name = query["group"][0].strip()
                if group_name and group_name not in self.groups:
                    self.groups.append(group_name)

    def handle_endtag(self, tag: str) -> None:
        if tag == "select":
            self.current_select = None


def parse_groups_catalog_html(html_text: str) -> tuple[list[str], list[str]]:
    """Разобрать HTML страницы групп МАИ и вернуть (список_институтов, список_групп)."""
    parser = _MaiCatalogParser()
    parser.feed(html_text)
    return parser.institutes, parser.groups


def parse_groups_json(raw_data: object, institute: str | None = None) -> list[MaiGroupCatalogItem]:
    """Разобрать JSON-каталог групп МАИ (public.mai.ru/schedule/data/groups.json)."""
    if not isinstance(raw_data, list):
        raise ValueError("Ожидался JSON-массив групп МАИ.")

    target_inst = institute.strip().casefold() if institute else None
    items: list[MaiGroupCatalogItem] = []
    seen: set[str] = set()
    for entry in raw_data:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()
        if not name or name in seen:
            continue
        faculty = str(entry.get("fac") or "").strip()
        if target_inst and faculty.casefold() != target_inst:
            continue
        level = str(entry.get("level") or "").strip()
        course = str(entry.get("course") or "").strip()
        seen.add(name)
        items.append(MaiGroupCatalogItem(name=name, faculty=faculty, level=level, course=course))
    return items


def _fetch_mai_groups_from_html(institute: str | None = None) -> list[MaiGroupCatalogItem]:
    if institute:
        query = urlencode({"department": institute, "course": "all"})
        html_text = _http_get(f"{GROUPS_URL}?{query}").decode("utf-8", errors="replace")
        _, groups = parse_groups_catalog_html(html_text)
        return [MaiGroupCatalogItem(name=name, faculty=institute.strip()) for name in groups]

    root_html = _http_get(GROUPS_URL).decode("utf-8", errors="replace")
    institutes, root_groups = parse_groups_catalog_html(root_html)
    if not institutes:
        return [MaiGroupCatalogItem(name=name) for name in root_groups]

    items: list[MaiGroupCatalogItem] = [MaiGroupCatalogItem(name=name) for name in root_groups]
    seen = {item.name for item in items}
    for inst in institutes:
        query = urlencode({"department": inst, "course": "all"})
        inst_html = _http_get(f"{GROUPS_URL}?{query}").decode("utf-8", errors="replace")
        _, inst_groups = parse_groups_catalog_html(inst_html)
        for group_name in inst_groups:
            if group_name not in seen:
                seen.add(group_name)
                items.append(MaiGroupCatalogItem(name=group_name, faculty=inst))
    return items


def fetch_mai_groups_catalog(institute: str | None = None) -> list[MaiGroupCatalogItem]:
    """Загрузить актуальный каталог учебных групп МАИ (JSON с fallback на HTML)."""
    try:
        raw_json = json.loads(_http_get(GROUPS_JSON_URL).decode("utf-8"))
        items = parse_groups_json(raw_json, institute=institute)
    except (HTTPError, URLError, OSError, TimeoutError, ValueError, json.JSONDecodeError):
        items = _fetch_mai_groups_from_html(institute=institute)

    for item in items:
        _CATALOG_METADATA_CACHE[item.name] = item
    return items


def get_cached_group_metadata(name: str) -> MaiGroupCatalogItem | None:
    """Вернуть метаданные группы из последнего загруженного каталога без сетевых запросов."""
    return _CATALOG_METADATA_CACHE.get(name)


def fetch_mai_groups(institute: str | None = None) -> list[str]:
    """Загрузить актуальный список учебных групп со страницы расписания МАИ."""
    return [item.name for item in fetch_mai_groups_catalog(institute=institute)]


def _print_exams(group: str, lessons: list[Lesson]) -> None:
    exams = filter_exams(lessons)
    print(f"{group} · Экзамены и сессия")
    if not exams:
        print("Экзаменов в расписании пока нет.")
        return
    for exam in exams:
        fields = (
            exam.subject,
            ", ".join(exam.kinds),
            ", ".join(exam.rooms),
            ", ".join(exam.teachers),
        )
        details = " · ".join(filter(None, fields))
        print(
            f"{exam.date:%d.%m.%Y} ({WEEKDAYS[exam.date.weekday()]})  "
            f"{exam.start:%H:%M}–{exam.end:%H:%M}  {details}"
        )


def _print_lessons(lessons: list[Lesson]) -> None:
    if not lessons:
        print("На эту дату в расписании нет занятий.")
    for lesson in lessons:
        fields = (
            lesson.subject,
            ", ".join(lesson.kinds),
            ", ".join(lesson.rooms),
            ", ".join(lesson.teachers),
        )
        details = " · ".join(filter(None, fields))
        print(f"{lesson.start:%H:%M}–{lesson.end:%H:%M}  {details}")


def print_day(schedule: dict, day: date) -> None:
    key = day.strftime(DATE_FORMAT)
    group = schedule["group"]
    lessons = _day_lessons(group, day, _mapping(schedule.get(key), key))
    print(f"{group} · {key}")
    _print_lessons(lessons)


def _print_week(group: str, lessons: list[Lesson], day: date) -> None:
    first, last = _week_bounds(day)
    print(f"{group} · {first:%d.%m.%Y} – {last:%d.%m.%Y}")
    selected = lessons_for_week(lessons, day)
    if not selected:
        print("На эту неделю в расписании нет занятий.")
        return

    by_date = {}
    for lesson in selected:
        by_date.setdefault(lesson.date, []).append(lesson)
    for offset in range((last - first).days + 1):
        current = first + timedelta(days=offset)
        print(f"\n{WEEKDAYS[current.weekday()]}, {current:%d.%m.%Y}")
        _print_lessons(by_date.get(current, []))


def _browse_weeks(group: str, lessons: list[Lesson], day: date) -> None:
    _print_week(group, lessons, day)
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return

    while True:
        try:
            command = input("\nEnter — вперёд, минус (-) — назад, 0 — выход\n> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if command == "0":
            return
        if command not in ("", "+", "-"):
            print("Введите минус, плюс, 0 или нажмите Enter.")
            continue
        try:
            day += timedelta(weeks=-1 if command == "-" else 1)
        except OverflowError:
            print("Достигнута граница календаря.")
            continue
        print()
        _print_week(group, lessons, day)


def parse_day(value):
    try:
        return datetime.strptime(value, DATE_FORMAT).date()
    except ValueError as error:
        raise argparse.ArgumentTypeError("введите дату в формате ДД.ММ.ГГГГ") from error


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("group", help="точное название группы из каталога МАИ")
    parser.add_argument(
        "day",
        nargs="?",
        type=parse_day,
        default=date.today(),
        metavar="ДД.ММ.ГГГГ",
        help="по умолчанию сегодня",
    )
    parser.add_argument(
        "-w",
        "--week",
        action="store_true",
        help="показать неделю указанной даты и листать недели в терминале",
    )
    parser.add_argument(
        "-e",
        "--exams",
        action="store_true",
        help="показать расписание экзаменов и сессии",
    )
    args = parser.parse_intermixed_args()

    try:
        schedule = load_schedule(args.group)
        if args.exams:
            _print_exams(schedule["group"], parse_schedule(schedule))
        elif args.week:
            _browse_weeks(schedule["group"], parse_schedule(schedule), args.day)
        else:
            print_day(schedule, args.day)
    except HTTPError as error:
        if error.code == 404:
            parser.exit(1, "Файл группы не найден. Проверьте название по каталогу МАИ.\n")
        parser.exit(1, f"Сервер МАИ вернул HTTP {error.code}.\n")
    except URLError as error:
        if isinstance(error.reason, ssl.SSLCertVerificationError):
            parser.exit(1, "Ошибка проверки HTTPS. Проверьте файл russian_trusted_root_ca_pem.crt.\n")
        parser.exit(1, f"Не удалось подключиться к МАИ. {error.reason}\n")
    except (OSError, ValueError) as error:
        parser.exit(1, f"Не удалось прочитать расписание. {error}\n")


if __name__ == "__main__":
    main()
