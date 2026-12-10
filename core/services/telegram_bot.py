"""Клиент Telegram Bot API, привязка профилей и планировщик напоминаний."""

from datetime import timedelta
import hashlib
import hmac
import html
import json
import logging
import re
import secrets
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.cache import cache
from django.db import IntegrityError, close_old_connections, transaction
from django.utils import timezone

from core.models import MarkedCredit, StudentProfile, TelegramNotificationLog
from core.services.assessments import (
    AssessmentItem,
    assessment_from_credit,
    get_user_assessments,
)
from core.services.mai_schedule import WEEKDAYS, get_cached_lessons

logger = logging.getLogger(__name__)

TELEGRAM_API_BASE = "https://api.telegram.org/bot{token}/{method}"
BOT_USERNAME_CACHE_KEY = "mai_hub_telegram_bot_username"
BOT_USERNAME_CACHE_TTL = 3600
LINK_TOKEN_TTL_MINUTES = 30

THRESHOLD_LABELS = {
    7: "Через 7 дней (ровно через неделю)",
    3: "Через 3 дня",
    1: "Завтра!",
}


class TelegramApiError(RuntimeError):
    """Ошибка взаимодействия с Telegram Bot API."""


def is_bot_configured() -> bool:
    """Проверить, задан ли токен Telegram-бота в настройках."""
    return bool(getattr(settings, "TELEGRAM_BOT_TOKEN", "").strip())


def _bot_token() -> str:
    token = getattr(settings, "TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise TelegramApiError("Не задан TELEGRAM_BOT_TOKEN в .env / переменных окружения.")
    return token


def telegram_request(
    method: str,
    payload: dict | None = None,
    *,
    timeout: int = 15,
) -> dict | list | bool:
    """Выполнить JSON-запрос к Telegram Bot API."""
    url = TELEGRAM_API_BASE.format(token=_bot_token(), method=method)
    body = json.dumps(payload or {}).encode("utf-8")
    request = Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8")
    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        raise TelegramApiError(f"Telegram API вернул HTTP {error.code}: {details}") from error
    except (URLError, TimeoutError, OSError) as error:
        raise TelegramApiError(f"Ошибка сети при обращении к Telegram API: {error}") from error

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as error:
        raise TelegramApiError("Telegram API вернул некорректный JSON.") from error

    if not parsed.get("ok"):
        raise TelegramApiError(parsed.get("description") or "Неизвестная ошибка Telegram API.")

    return parsed.get("result")


def get_bot_username(*, allow_network: bool = True) -> str:
    """Вернуть username бота без @ (из settings, кэша или getMe)."""
    configured = getattr(settings, "TELEGRAM_BOT_USERNAME", "").strip().lstrip("@")
    if configured:
        return configured

    cached = cache.get(BOT_USERNAME_CACHE_KEY)
    if cached:
        return cached

    if not allow_network or not is_bot_configured():
        return ""

    try:
        me = telegram_request("getMe", timeout=4)
    except TelegramApiError as error:
        logger.warning("Не удалось получить username бота через getMe: %s", error)
        return ""

    username = ""
    if isinstance(me, dict):
        username = (me.get("username") or "").strip().lstrip("@")
    if username:
        cache.set(BOT_USERNAME_CACHE_KEY, username, BOT_USERNAME_CACHE_TTL)
    return username


def ensure_link_token(profile: StudentProfile, *, force_new: bool = False) -> str:
    """Вернуть действующий одноразовый токен привязки Telegram или выпустить новый."""
    now = timezone.now()
    if (
        not force_new
        and profile.telegram_link_token
        and profile.telegram_link_token_expires_at
        and profile.telegram_link_token_expires_at > now
    ):
        return profile.telegram_link_token

    profile.telegram_link_token = secrets.token_urlsafe(16)
    profile.telegram_link_token_expires_at = now + timedelta(minutes=LINK_TOKEN_TTL_MINUTES)
    profile.save(update_fields=["telegram_link_token", "telegram_link_token_expires_at"])
    return profile.telegram_link_token


def build_deep_link(token: str, *, allow_network: bool = True) -> str:
    """Сформировать deep-link вида https://t.me/<bot>?start=<token>."""
    username = get_bot_username(allow_network=allow_network)
    if not username or not token:
        return ""
    return f"https://t.me/{username}?start={token}"


def bind_chat_by_token(
    token: str,
    chat_id: int,
    tg_username: str = "",
) -> tuple[StudentProfile | None, str]:
    """Привязать Telegram chat_id к профилю по одноразовому токену."""
    token = (token or "").strip()
    if not token:
        return None, "invalid"

    profile = (
        StudentProfile.objects
        .select_related("user", "group")
        .filter(telegram_link_token=token)
        .first()
    )
    if profile is None:
        return None, "invalid"

    if (
        profile.telegram_link_token_expires_at
        and profile.telegram_link_token_expires_at < timezone.now()
    ):
        return None, "expired"

    clean_username = (tg_username or "").strip().lstrip("@")[:64]
    with transaction.atomic():
        (
            StudentProfile.objects
            .filter(telegram_chat_id=chat_id)
            .exclude(pk=profile.pk)
            .update(telegram_chat_id=None, telegram_username="")
        )
        profile.telegram_chat_id = chat_id
        profile.telegram_username = clean_username
        profile.telegram_notifications_enabled = True
        profile.telegram_link_token = ""
        profile.telegram_link_token_expires_at = None
        profile.save(update_fields=[
            "telegram_chat_id",
            "telegram_username",
            "telegram_notifications_enabled",
            "telegram_link_token",
            "telegram_link_token_expires_at",
        ])
    return profile, "ok"


def send_telegram_message(chat_id: int, text: str) -> dict | bool:
    """Отправить HTML-сообщение пользователю в Telegram."""
    return telegram_request(
        "sendMessage",
        {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
        timeout=15,
    )


def send_test_notification(profile: StudentProfile) -> tuple[bool, str]:
    """Отправить тестовое сообщение для проверки привязки Telegram."""
    if not is_bot_configured():
        return False, "Telegram-бот пока не настроен (укажите TELEGRAM_BOT_TOKEN в .env)."
    if not profile.telegram_chat_id:
        return False, "Сначала привяжите Telegram к профилю."

    group_label = profile.group.name if profile.group else "не выбрана"
    hour = getattr(settings, "TELEGRAM_REMINDER_HOUR", 12)
    text = (
        "<b>Тестовое уведомление — МАИ Студент</b>\n\n"
        f"Аккаунт: <code>{html.escape(profile.user.username)}</code>\n"
        f"Группа: <b>{html.escape(group_label)}</b>\n"
        f"Напоминания о зачётах и экзаменах будут приходить в {hour:02d}:00 МСК "
        "за 7 дней, 3 дня и 1 день."
    )
    try:
        send_telegram_message(profile.telegram_chat_id, text)
    except TelegramApiError as error:
        return False, f"Не удалось отправить сообщение: {error}"
    return True, "Тестовое уведомление отправлено в Telegram."


def _format_days_left_ru(days_left: int) -> str:
    if days_left == 0:
        return "Сегодня"
    if days_left == 1:
        return "Завтра (через 1 дн.)"
    return f"Через {days_left} дн."


def _format_assessment_line(item: AssessmentItem, days_left: int) -> str:
    weekday = WEEKDAYS[item.date.weekday()]
    time_range = f"{item.start:%H:%M}–{item.end:%H:%M}"
    lines = [
        f"• <b>{html.escape(item.subject)}</b> — <i>{html.escape(item.kind_label)}</i>",
        f"  📅 {item.date:%d.%m.%Y} ({weekday}) {time_range} · <b>{_format_days_left_ru(days_left)}</b>",
    ]
    details = []
    if item.rooms:
        details.append(", ".join(item.rooms))
    if item.teachers:
        details.append(", ".join(item.teachers))
    if details:
        lines.append(f"  📍 {html.escape(' · '.join(details))}")
    return "\n".join(lines)


def format_reminder_message(item: AssessmentItem, days_left: int, group_name: str) -> str:
    """Сформировать текст напоминания за 7, 3 или 1 день до зачёта/экзамена."""
    heading_lead = THRESHOLD_LABELS.get(days_left, f"Через {days_left} дн.")
    weekday = WEEKDAYS[item.date.weekday()]
    time_range = f"{item.start:%H:%M}–{item.end:%H:%M}"
    badge_kind = "Зачёт (отмечен вами)" if item.is_user_credit else item.kind_label

    lines = [
        f"🔔 <b>Напоминание: {heading_lead.lower()}</b>",
        "",
        f"📚 <b>{html.escape(item.subject)}</b>",
        f"🏷 Тип: <b>{html.escape(badge_kind)}</b>",
        f"📅 Когда: <b>{item.date:%d.%m.%Y} ({weekday}), {time_range}</b>",
        f"🎓 Группа: {html.escape(group_name)}",
    ]
    if item.rooms:
        lines.append(f"📍 Аудитория: {html.escape(', '.join(item.rooms))}")
    if item.teachers:
        lines.append(f"👤 Преподаватель: {html.escape(', '.join(item.teachers))}")
    return "\n".join(lines)


def _format_upcoming_exams_text(profile: StudentProfile) -> str:
    if not profile.group:
        return (
            "У вас пока не выбрана учебная группа.\n"
            "Откройте «Настройки профиля» на сайте и выберите группу."
        )

    lessons, error = get_cached_lessons(profile.group.name)
    items = get_user_assessments(
        profile.user,
        profile.group.name,
        all_lessons=lessons,
        only_notifiable=True,
    )
    today = timezone.localdate()
    upcoming = [item for item in items if item.date >= today]

    if not upcoming:
        if error:
            return f"Не удалось загрузить расписание ({html.escape(error)})."
        return (
            f"Для группы <b>{html.escape(profile.group.name)}</b> пока нет "
            "предстоящих экзаменов и отмеченных зачётов.\n\n"
            "Отметить пару как зачёт можно на вкладке «Расписание» на сайте."
        )

    lines = [
        f"📋 <b>Ближайшие экзамены и зачёты ({html.escape(profile.group.name)}):</b>",
        "",
    ]
    for item in upcoming[:15]:
        days_left = (item.date - today).days
        lines.append(_format_assessment_line(item, days_left))
        lines.append("")
    if len(upcoming) > 15:
        lines.append(f"<i>Показаны первые 15 событий из {len(upcoming)}.</i>")
    return "\n".join(lines).strip()


def _help_text() -> str:
    return (
        "<b>Команды бота «МАИ Студент»</b>\n\n"
        "/exams — показать ближайшие экзамены и отмеченные вами зачёты\n"
        "/stop — поставить уведомления на паузу\n"
        "/start — включить уведомления или привязать аккаунт\n"
        "/help — эта справка\n\n"
        "Отметить зачёт в 1 клик можно прямо на карточке пары в разделе «Расписание» на сайте."
    )


def handle_update(update: dict) -> str | None:
    """Обработать входящий update от Telegram и вернуть ответ (если был отправлен)."""
    message = update.get("message") or update.get("edited_message")
    if not isinstance(message, dict):
        return None

    chat = message.get("chat") or {}
    chat_id = chat.get("id")
    raw_text = (message.get("text") or "").strip()
    if not chat_id or not raw_text:
        return None

    tg_user = message.get("from") or {}
    tg_username = (tg_user.get("username") or "").strip()

    parts = raw_text.split(maxsplit=1)
    command = parts[0].split("@", 1)[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""

    profile = (
        StudentProfile.objects
        .select_related("user", "group")
        .filter(telegram_chat_id=chat_id)
        .first()
    )

    hour = getattr(settings, "TELEGRAM_REMINDER_HOUR", 12)

    if command == "/start":
        if arg:
            bound_profile, status = bind_chat_by_token(arg, chat_id, tg_username=tg_username)
            if status == "ok" and bound_profile is not None:
                group_label = bound_profile.group.name if bound_profile.group else "не выбрана"
                reply = (
                    f"✅ Аккаунт <b>{html.escape(bound_profile.user.username)}</b> успешно привязан!\n"
                    f"Группа: <b>{html.escape(group_label)}</b>\n\n"
                    f"Я буду напоминать в {hour:02d}:00 МСК за <b>7 дней</b>, <b>3 дня</b> и <b>1 день</b> "
                    "до экзаменов и отмеченных вами зачётов.\n\n"
                    "Посмотреть список сейчас: /exams\n"
                    "Отключить уведомления: /stop"
                )
            elif status == "expired":
                reply = (
                    "⏳ Срок действия ссылки для привязки истёк.\n"
                    "Откройте «Настройки профиля» на сайте и нажмите «Подключить Telegram» ещё раз."
                )
            else:
                reply = (
                    "Недействительная ссылка привязки.\n"
                    "Откройте «Настройки профиля» на сайте и перейдите по кнопке «Подключить Telegram»."
                )
        elif profile is not None:
            if not profile.telegram_notifications_enabled:
                profile.telegram_notifications_enabled = True
                profile.save(update_fields=["telegram_notifications_enabled"])
            reply = (
                f"👋 С возвращением, <b>{html.escape(profile.user.username)}</b>!\n"
                f"Уведомления включены (в {hour:02d}:00 МСК за 7, 3 и 1 день до зачёта/экзамена).\n\n"
                "Список событий: /exams\n"
                "Справка: /help"
            )
        else:
            reply = (
                "👋 Привет! Я бот <b>МАИ Студент</b>.\n\n"
                "Чтобы получать напоминания о зачётах и экзаменах, откройте профиль на сайте "
                "и нажмите <b>«Подключить Telegram»</b>."
            )
    elif command == "/exams":
        if profile is None:
            reply = (
                "Telegram пока не привязан к аккаунту.\n"
                "Откройте «Настройки профиля» на сайте и нажмите «Подключить Telegram»."
            )
        else:
            reply = _format_upcoming_exams_text(profile)
    elif command == "/stop":
        if profile is None:
            reply = "Ваш Telegram ещё не привязан к аккаунту."
        else:
            profile.telegram_notifications_enabled = False
            profile.save(update_fields=["telegram_notifications_enabled"])
            reply = (
                "🔕 Уведомления поставлены на паузу.\n"
                "Вернуть напоминания можно командой /start или переключателем в профиле на сайте."
            )
    elif command == "/help":
        reply = _help_text()
    else:
        reply = _help_text()

    try:
        send_telegram_message(chat_id, reply)
    except TelegramApiError as error:
        logger.warning("Не удалось отправить ответ в Telegram chat_id=%s: %s", chat_id, error)
    return reply


def _deliver_assessment_reminder(
    profile: StudentProfile,
    item: AssessmentItem,
    group_name: str,
    *,
    today,
    offsets: set[int],
) -> str:
    """Отправить одно напоминание по событию, если наступил порог и дубля ещё нет."""
    days_left = (item.date - today).days
    if days_left not in offsets:
        return "skipped_offset"

    already_sent = TelegramNotificationLog.objects.filter(
        user=profile.user,
        event_key=item.key,
        days_before=days_left,
    ).exists()
    if already_sent:
        return "skipped_already_sent"

    text = format_reminder_message(item, days_left, group_name)
    try:
        send_telegram_message(profile.telegram_chat_id, text)
    except TelegramApiError as error:
        logger.error(
            "Ошибка отправки напоминания пользователю %s (%s): %s",
            profile.user.username,
            item.subject,
            error,
        )
        return "errors"

    try:
        TelegramNotificationLog.objects.get_or_create(
            user=profile.user,
            event_key=item.key,
            days_before=days_left,
            defaults={"event_date": item.date},
        )
    except IntegrityError:
        pass
    return "sent"


def send_due_reminder_for_credit(
    profile: StudentProfile | None,
    credit: MarkedCredit | None,
    *,
    now=None,
) -> bool:
    """Сразу дослать напоминание при отметке зачёта после часа ежедневной рассылки."""
    if (
        not is_bot_configured()
        or profile is None
        or credit is None
        or not profile.telegram_chat_id
        or not profile.telegram_notifications_enabled
        or not credit.group_name
    ):
        return False

    local_now = timezone.localtime(now or timezone.now())
    reminder_hour = getattr(settings, "TELEGRAM_REMINDER_HOUR", 12)
    if local_now.hour < reminder_hour:
        return False

    offsets = set(getattr(settings, "TELEGRAM_REMINDER_OFFSETS", (7, 3, 1)))
    item = assessment_from_credit(credit)
    return (
        _deliver_assessment_reminder(
            profile,
            item,
            credit.group_name,
            today=local_now.date(),
            offsets=offsets,
        )
        == "sent"
    )


def send_due_reminders(*, now=None, ignore_time: bool = False) -> dict[str, int]:
    """Проверить и отправить все положенные напоминания (за 7, 3 и 1 день)."""
    stats = {"sent": 0, "skipped_before_hour": 0, "skipped_already_sent": 0, "errors": 0}
    if not is_bot_configured():
        return stats

    local_now = timezone.localtime(now or timezone.now())
    reminder_hour = getattr(settings, "TELEGRAM_REMINDER_HOUR", 12)
    if not ignore_time and local_now.hour < reminder_hour:
        stats["skipped_before_hour"] = 1
        return stats

    today = local_now.date()
    offsets = set(getattr(settings, "TELEGRAM_REMINDER_OFFSETS", (7, 3, 1)))

    profiles = list(
        StudentProfile.objects
        .select_related("user", "group")
        .filter(
            telegram_chat_id__isnull=False,
            telegram_notifications_enabled=True,
            group__isnull=False,
        )
    )
    if not profiles:
        return stats

    lessons_cache: dict[str, list | None] = {}
    for profile in profiles:
        group_name = profile.group.name
        if group_name not in lessons_cache:
            lessons, _ = get_cached_lessons(group_name)
            lessons_cache[group_name] = lessons

        items = get_user_assessments(
            profile.user,
            group_name,
            all_lessons=lessons_cache[group_name],
            only_notifiable=True,
        )
        for item in items:
            outcome = _deliver_assessment_reminder(
                profile,
                item,
                group_name,
                today=today,
                offsets=offsets,
            )
            if outcome in stats:
                stats[outcome] += 1

    return stats


def run_bot_loop(
    *,
    poll_timeout: int = 25,
    check_interval: int = 60,
    retry_delay: float = 5.0,
    max_iterations: int | None = None,
) -> int:
    """Запустить бесконечный long-polling цикл бота и периодическую рассылку напоминаний."""
    if not is_bot_configured():
        raise TelegramApiError("TELEGRAM_BOT_TOKEN не задан.")

    # Если ранее бот использовался через webhook на Render, снимаем его перед getUpdates.
    try:
        telegram_request("deleteWebhook", {"drop_pending_updates": False}, timeout=10)
    except TelegramApiError as error:
        logger.warning("Не удалось выполнить deleteWebhook перед long-polling: %s", error)

    offset: int | None = None
    last_reminder_check = -float(check_interval)
    iterations = 0
    processed_updates = 0

    while max_iterations is None or iterations < max_iterations:
        iterations += 1
        close_old_connections()

        now_mono = time.monotonic()
        if now_mono - last_reminder_check >= check_interval:
            last_reminder_check = now_mono
            try:
                stats = send_due_reminders()
                if stats["sent"] or stats["errors"]:
                    logger.info("Проверка напоминаний: %s", stats)
            except Exception:
                logger.exception("Неожиданная ошибка при проверке напоминаний")

        payload: dict[str, object] = {
            "timeout": poll_timeout,
            "allowed_updates": ["message", "edited_message"],
        }
        if offset is not None:
            payload["offset"] = offset

        try:
            updates = telegram_request("getUpdates", payload, timeout=poll_timeout + 10)
        except TelegramApiError as error:
            logger.warning("Ошибка getUpdates Telegram API: %s", error)
            if max_iterations is not None and iterations >= max_iterations:
                break
            time.sleep(retry_delay)
            continue

        if isinstance(updates, list):
            for update in updates:
                if not isinstance(update, dict):
                    continue
                update_id = update.get("update_id")
                if isinstance(update_id, int):
                    offset = max(offset or 0, update_id + 1)
                try:
                    handle_update(update)
                    processed_updates += 1
                except Exception:
                    logger.exception("Ошибка обработки update_id=%s", update_id)

    return processed_updates


WEBHOOK_SECRET_RE = re.compile(r"^[A-Za-z0-9_-]{1,256}$")


def get_webhook_secret() -> str:
    """Вернуть секрет заголовка X-Telegram-Bot-Api-Secret-Token (из настроек или производный)."""
    explicit = getattr(settings, "TELEGRAM_WEBHOOK_SECRET", "").strip()
    if explicit:
        if WEBHOOK_SECRET_RE.match(explicit):
            return explicit
        # Render generateValue: true создаёт base64 с '+', '/' и '=' — нормализуем к [0-9a-f].
        return hmac.new(
            settings.SECRET_KEY.encode("utf-8"),
            explicit.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()[:48]
    if not is_bot_configured():
        return ""
    return hmac.new(
        settings.SECRET_KEY.encode("utf-8"),
        _bot_token().encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()[:48]


def get_cron_secret() -> str:
    """Вернуть секрет для защищённого эндпоинта ежедневной рассылки."""
    return getattr(settings, "TELEGRAM_CRON_SECRET", "").strip()


def setup_webhook(
    *,
    base_url: str = "",
    drop_pending_updates: bool = False,
) -> tuple[bool, str]:
    """Настроить Telegram setWebhook на <base_url>/telegram/webhook/."""
    if not is_bot_configured():
        return False, "TELEGRAM_BOT_TOKEN не задан — настройка webhook пропущена."

    target_base = (base_url or getattr(settings, "RENDER_EXTERNAL_URL", "")).strip().rstrip("/")
    if not target_base:
        return False, "Не задан HTTPS URL (RENDER_EXTERNAL_URL или --url) — webhook не установлен."

    webhook_url = f"{target_base}/telegram/webhook/"
    try:
        telegram_request(
            "setWebhook",
            {
                "url": webhook_url,
                "secret_token": get_webhook_secret(),
                "allowed_updates": ["message", "edited_message"],
                "drop_pending_updates": drop_pending_updates,
            },
            timeout=15,
        )
    except TelegramApiError as error:
        return False, f"Не удалось установить webhook ({webhook_url}): {error}"

    return True, f"Telegram webhook настроен: {webhook_url}"
