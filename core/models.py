import os

from django.contrib.auth.models import User
from django.db import models
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.utils import timezone


class StudyGroup(models.Model):
    name = models.CharField(verbose_name="Номер группы", max_length=50, unique=True)
    faculty = models.CharField(verbose_name="Институт", max_length=120, blank=True, default="")
    level = models.CharField(verbose_name="Уровень образования", max_length=120, blank=True, default="")
    course = models.CharField(verbose_name="Курс", max_length=16, blank=True, default="")

    def __str__(self):
        return self.name

    @property
    def meta_label(self) -> str:
        parts = []
        if self.faculty:
            parts.append(self.faculty)
        if self.course:
            parts.append(f"{self.course} курс")
        return " · ".join(parts)

    class Meta:
        verbose_name = "Учебная группа"
        verbose_name_plural = "Учебные группы"
        ordering = ['name']


class StudentProfile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="profile")
    group = models.ForeignKey(StudyGroup, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Группа")
    telegram_chat_id = models.BigIntegerField(
        null=True, blank=True, unique=True, verbose_name="Telegram Chat ID"
    )
    telegram_username = models.CharField(
        max_length=64, blank=True, default="", verbose_name="Telegram @username"
    )
    telegram_notifications_enabled = models.BooleanField(
        default=True, verbose_name="Уведомления в Telegram"
    )
    telegram_link_token = models.CharField(
        max_length=64, blank=True, default="", db_index=True, verbose_name="Токен привязки Telegram"
    )
    telegram_link_token_expires_at = models.DateTimeField(
        null=True, blank=True, verbose_name="Срок действия токена"
    )

    @property
    def has_telegram(self) -> bool:
        return self.telegram_chat_id is not None

    def __str__(self):
        return self.user.username

    class Meta:
        verbose_name = "Профиль студента"
        verbose_name_plural = "Профили студентов"


class MarkedCredit(models.Model):
    """Пара из расписания, отмеченная студентом как зачёт."""

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="marked_credits",
        verbose_name="Студент",
    )
    group_name = models.CharField(verbose_name="Группа", max_length=50)
    lesson_key = models.CharField(verbose_name="Ключ пары", max_length=64)
    date = models.DateField(verbose_name="Дата")
    start_time = models.TimeField(verbose_name="Начало")
    end_time = models.TimeField(verbose_name="Конец")
    subject = models.CharField(verbose_name="Предмет", max_length=255)
    teachers_text = models.CharField(verbose_name="Преподаватели", max_length=500, blank=True, default="")
    rooms_text = models.CharField(verbose_name="Аудитории", max_length=500, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.user.username}: {self.subject} ({self.date:%d.%m.%Y})"

    class Meta:
        verbose_name = "Отмеченный зачёт"
        verbose_name_plural = "Отмеченные зачёты"
        ordering = ['date', 'start_time']
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'lesson_key'],
                name='unique_marked_credit_per_user',
            ),
        ]


class TelegramNotificationLog(models.Model):
    """Журнал отправленных напоминаний для защиты от повторных рассылок."""

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="telegram_notifications",
        verbose_name="Студент",
    )
    event_key = models.CharField(verbose_name="Ключ события", max_length=80)
    days_before = models.PositiveSmallIntegerField(verbose_name="Дней до события")
    event_date = models.DateField(verbose_name="Дата события")
    sent_at = models.DateTimeField(auto_now_add=True, verbose_name="Отправлено")

    def __str__(self):
        return f"{self.user.username}: {self.event_key} (-{self.days_before} дн.)"

    class Meta:
        verbose_name = "Telegram-уведомление"
        verbose_name_plural = "Журнал Telegram-уведомлений"
        ordering = ['-sent_at']
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'event_key', 'days_before'],
                name='unique_telegram_reminder_per_threshold',
            ),
        ]


class Subject(models.Model):
    author = models.ForeignKey(User, on_delete=models.CASCADE, verbose_name="Студент")
    name = models.CharField(verbose_name="Название предмета", max_length=100)

    def __str__(self):
        return self.name

    class Meta:
        verbose_name = "Предмет"
        verbose_name_plural = "Предметы"
        ordering = ['name']


class Note(models.Model):
    author = models.ForeignKey(User, on_delete=models.CASCADE, verbose_name="Автор")
    group = models.ForeignKey(
        StudyGroup,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="notes",
        verbose_name="Группа",
    )
    subject = models.ForeignKey(Subject, on_delete=models.CASCADE, related_name="notes", verbose_name="Предмет")
    title = models.CharField(verbose_name="Заголовок/Тема", max_length=200)
    content = models.TextField(verbose_name="Текст заметки (конспект/дз)", blank=True)
    is_shared = models.BooleanField(default=False, verbose_name="Доступна одногруппникам")
    created_at = models.DateTimeField(verbose_name="Время создания", auto_now_add=True)
    updated_at = models.DateTimeField(verbose_name="Время обновления", auto_now=True)

    def can_view(self, user, user_group=None) -> bool:
        """Проверить, может ли пользователь просматривать эту заметку."""
        if not user or not user.is_authenticated:
            return False
        if self.author_id == user.id:
            return True
        return bool(self.is_shared and self.group_id and user_group and self.group_id == user_group.id)

    def __str__(self):
        return f"{self.subject.name} - {self.title}"

    class Meta:
        verbose_name = "Заметка"
        verbose_name_plural = "Заметки"
        ordering = ['-created_at']


def user_directory_path(instance, filename):
    """Формирует путь загрузки файла с разбивкой по автору, году и месяцу."""
    now = timezone.now()
    username = instance.note.author.username
    return f"notes_files/user_{username}/{now.year}/{now.strftime('%m')}/{filename}"


class NoteFile(models.Model):
    note = models.ForeignKey(Note, on_delete=models.CASCADE, related_name="files", verbose_name="Заметка")
    file = models.FileField(upload_to=user_directory_path, verbose_name="Файл")
    uploaded_at = models.DateTimeField(auto_now_add=True)

    @property
    def filename(self) -> str:
        return os.path.basename(self.file.name)

    def __str__(self):
        return self.file.name

    class Meta:
        verbose_name = "Файл к заметке"
        verbose_name_plural = "Файлы к заметкам"


class StoredFile(models.Model):
    """Бинарное хранилище файлов заметок в базе данных (для Render и облаков без диска)."""

    name = models.CharField(max_length=512, unique=True, verbose_name="Путь/имя файла")
    content = models.BinaryField(verbose_name="Содержимое")
    size = models.PositiveBigIntegerField(default=0, verbose_name="Размер (байт)")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Создан")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Обновлён")

    def __str__(self):
        return f"{self.name} ({self.size} байт)"

    class Meta:
        verbose_name = "Файл в БД"
        verbose_name_plural = "Файлы в БД"
        ordering = ['-created_at']


@receiver(post_delete, sender=NoteFile)
def auto_delete_file_on_delete(sender, instance, **kwargs):
    """Удаляет файл с диска/хранилища после удаления записи NoteFile из БД."""
    if instance.file and instance.file.name:
        storage = instance.file.storage
        if storage.exists(instance.file.name):
            storage.delete(instance.file.name)
