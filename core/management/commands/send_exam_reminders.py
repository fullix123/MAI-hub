"""Management-команда для однократной проверки и отправки напоминаний в Telegram."""

from django.core.management.base import BaseCommand, CommandError

from core.services.telegram_bot import is_bot_configured, send_due_reminders


class Command(BaseCommand):
    help = "Проверить предстоящие зачёты и экзамены и отправить напоминания (за 7, 3 и 1 день)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--ignore-time",
            action="store_true",
            help="Отправить уведомления независимо от текущего времени суток (игнорируя TELEGRAM_REMINDER_HOUR).",
        )

    def handle(self, *args, **options):
        if not is_bot_configured():
            raise CommandError("Укажите TELEGRAM_BOT_TOKEN в .env или переменных окружения.")

        stats = send_due_reminders(ignore_time=bool(options.get("ignore_time")))
        if stats.get("skipped_before_hour"):
            self.stdout.write(
                self.style.WARNING("Рассылка отложена: ещё не наступил час отправки (TELEGRAM_REMINDER_HOUR).")
            )
            return

        self.stdout.write(
            self.style.SUCCESS(
                "Готово: отправлено {sent}, уже было отправлено {skipped_already_sent}, ошибок {errors}.".format(
                    **stats
                )
            )
        )
