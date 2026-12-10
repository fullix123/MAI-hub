"""Management-команда для автоматической настройки Telegram Webhook (Render / HTTPS)."""

from django.core.management.base import BaseCommand, CommandError

from core.services.telegram_bot import setup_webhook


class Command(BaseCommand):
    help = "Настроить Telegram setWebhook на публичный HTTPS URL сайта (например, RENDER_EXTERNAL_URL)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--url",
            default="",
            help="Базовый HTTPS URL сайта (по умолчанию берётся settings.RENDER_EXTERNAL_URL).",
        )
        parser.add_argument(
            "--drop-pending",
            action="store_true",
            help="Сбросить накопившиеся в Telegram очереди обновлений.",
        )
        parser.add_argument(
            "--strict",
            action="store_true",
            help="Завершиться с ошибкой, если webhook не удалось установить.",
        )

    def handle(self, *args, **options):
        ok, message = setup_webhook(
            base_url=options.get("url") or "",
            drop_pending_updates=bool(options.get("drop_pending")),
        )
        if ok:
            self.stdout.write(self.style.SUCCESS(message))
            return
        if options.get("strict"):
            raise CommandError(message)
        self.stdout.write(self.style.WARNING(message))
