"""Management-команда для запуска Telegram-бота в режиме long-polling."""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core.services.telegram_bot import (
    TelegramApiError,
    get_bot_username,
    is_bot_configured,
    run_bot_loop,
)


class Command(BaseCommand):
    help = "Запустить Telegram-бота (long-polling) и планировщик уведомлений о зачётах и экзаменах."

    def add_arguments(self, parser):
        parser.add_argument(
            "--poll-timeout",
            type=int,
            default=25,
            help="Таймаут long-polling запроса getUpdates в секундах (по умолчанию 25).",
        )
        parser.add_argument(
            "--check-interval",
            type=int,
            default=60,
            help="Интервал проверки предстоящих зачётов/экзаменов в секундах (по умолчанию 60).",
        )
        parser.add_argument(
            "--max-iterations",
            type=int,
            default=None,
            help="Максимальное число итераций цикла (для отладки и тестов).",
        )

    def handle(self, *args, **options):
        if not is_bot_configured():
            raise CommandError("Укажите TELEGRAM_BOT_TOKEN в .env или переменных окружения.")

        try:
            username = get_bot_username(allow_network=True)
        except TelegramApiError as error:
            self.stderr.write(self.style.WARNING(f"Не удалось проверить getMe при старте: {error}"))
            username = getattr(settings, "TELEGRAM_BOT_USERNAME", "").strip().lstrip("@")

        bot_label = f"@{username}" if username else "(имя не определено)"
        hour = getattr(settings, "TELEGRAM_REMINDER_HOUR", 12)
        self.stdout.write(
            self.style.SUCCESS(
                f"Telegram-бот {bot_label} запущен. Рассылка напоминаний ежедневно с {hour:02d}:00 МСК. Нажмите Ctrl+C для остановки."
            )
        )

        try:
            run_bot_loop(
                poll_timeout=max(1, options["poll_timeout"]),
                check_interval=max(1, options["check_interval"]),
                max_iterations=options["max_iterations"],
            )
        except KeyboardInterrupt:
            self.stdout.write(self.style.WARNING("\nTelegram-бот остановлен пользователем."))
