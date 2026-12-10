"""Объединение официальных экзаменов расписания МАИ и личных зачётов студента."""

from dataclasses import dataclass
from datetime import date, time
import hashlib
from typing import Iterable

from core.models import MarkedCredit
from core.services.mai_schedule import Lesson, filter_exams


@dataclass(frozen=True)
class AssessmentItem:
    """Единое представление экзамена, зачёта или консультации."""

    key: str
    date: date
    start: time
    end: time
    subject: str
    kinds: tuple[str, ...]
    teachers: tuple[str, ...]
    rooms: tuple[str, ...]
    links: tuple[str, ...]
    is_user_credit: bool = False
    marked_credit_id: int | None = None
    notify_eligible: bool = True

    @property
    def kind_label(self) -> str:
        return ", ".join(self.kinds) if self.kinds else "Зачёт"


def build_lesson_key(lesson: Lesson) -> str:
    """Построить детерминированный ключ для конкретной пары в расписании."""
    payload = "|".join([
        lesson.group.strip(),
        lesson.date.isoformat(),
        lesson.start.strftime("%H:%M"),
        lesson.end.strftime("%H:%M"),
        lesson.subject.strip(),
    ])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def is_notifiable_kinds(kinds: Iterable[str]) -> bool:
    """Исключить чисто консультационные слоты из уведомлений (оставить экзамены и зачёты)."""
    text = " ".join(kinds).casefold() if kinds else ""
    return ("экз" in text) or ("зач" in text)


def _split_joined_text(value: str) -> tuple[str, ...]:
    if not value:
        return ()
    return tuple(part.strip() for part in value.split(", ") if part.strip())


def assessment_from_exam(lesson: Lesson) -> AssessmentItem:
    """Преобразовать официальное событие расписания МАИ в AssessmentItem."""
    return AssessmentItem(
        key=build_lesson_key(lesson),
        date=lesson.date,
        start=lesson.start,
        end=lesson.end,
        subject=lesson.subject,
        kinds=lesson.kinds,
        teachers=lesson.teachers,
        rooms=lesson.rooms,
        links=lesson.links,
        is_user_credit=False,
        marked_credit_id=None,
        notify_eligible=is_notifiable_kinds(lesson.kinds),
    )


def assessment_from_credit(credit: MarkedCredit) -> AssessmentItem:
    """Преобразовать сохранённую отметку зачёта студента в AssessmentItem."""
    return AssessmentItem(
        key=credit.lesson_key,
        date=credit.date,
        start=credit.start_time,
        end=credit.end_time,
        subject=credit.subject,
        kinds=("Зачёт",),
        teachers=_split_joined_text(credit.teachers_text),
        rooms=_split_joined_text(credit.rooms_text),
        links=(),
        is_user_credit=True,
        marked_credit_id=credit.id,
        notify_eligible=True,
    )


def get_user_marked_keys(user, group_name: str) -> set[str]:
    """Вернуть множество ключей пар, отмеченных пользователем как зачёт."""
    if not user or not user.is_authenticated or not group_name:
        return set()
    return set(
        MarkedCredit.objects
        .filter(user=user, group_name=group_name)
        .values_list("lesson_key", flat=True)
    )


def toggle_marked_credit(
    user,
    group_name: str,
    lessons: Iterable[Lesson] | None,
    lesson_key: str,
) -> tuple[bool, MarkedCredit | None]:
    """Переключить отметку «Зачёт» на выбранной паре. Возвращает (created, credit)."""
    lesson_key = (lesson_key or "").strip()
    if not lesson_key:
        raise ValueError("Не передан идентификатор пары.")

    existing = MarkedCredit.objects.filter(user=user, lesson_key=lesson_key).first()
    if existing is not None:
        existing.delete()
        return False, None

    if not lessons:
        raise ValueError("Расписание группы недоступно, не удалось отметить пару.")

    target = next((lesson for lesson in lessons if build_lesson_key(lesson) == lesson_key), None)
    if target is None:
        raise ValueError("Выбранная пара не найдена в расписании группы.")

    if is_notifiable_kinds(target.kinds):
        raise ValueError("Для этой пары уже указан экзамен или зачёт в официальном расписании.")

    credit = MarkedCredit.objects.create(
        user=user,
        group_name=group_name,
        lesson_key=lesson_key,
        date=target.date,
        start_time=target.start,
        end_time=target.end,
        subject=target.subject[:255],
        teachers_text=", ".join(target.teachers)[:500],
        rooms_text=", ".join(target.rooms)[:500],
    )
    return True, credit


def get_user_assessments(
    user,
    group_name: str,
    *,
    all_lessons: Iterable[Lesson] | None = None,
    only_notifiable: bool = False,
) -> list[AssessmentItem]:
    """Собрать хронологический список экзаменов из расписания и личных зачётов студента."""
    merged: dict[str, AssessmentItem] = {}

    if all_lessons is not None:
        for exam in filter_exams(all_lessons):
            item = assessment_from_exam(exam)
            if only_notifiable and not item.notify_eligible:
                continue
            merged[item.key] = item

    if user and getattr(user, "is_authenticated", False) and group_name:
        credits = MarkedCredit.objects.filter(user=user, group_name=group_name)
        for credit in credits:
            if credit.lesson_key not in merged:
                merged[credit.lesson_key] = assessment_from_credit(credit)

    items = list(merged.values())
    if only_notifiable:
        items = [item for item in items if item.notify_eligible]

    return sorted(items, key=lambda item: (item.date, item.start, item.subject))
