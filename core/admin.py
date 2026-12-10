from django.contrib import admin
from .models import (
    MarkedCredit,
    Note,
    NoteFile,
    StoredFile,
    StudentProfile,
    StudyGroup,
    Subject,
    TelegramNotificationLog,
)


# Делаем так, чтобы файлы можно было прикреплять прямо на странице создания заметки
class NoteFileInline(admin.TabularInline):
    model = NoteFile
    extra = 1


@admin.register(Note)
class NoteAdmin(admin.ModelAdmin):
    list_display = ('title', 'subject', 'group', 'author', 'is_shared', 'created_at')
    list_filter = ('subject', 'group', 'is_shared')
    search_fields = ('title', 'content')
    inlines = [NoteFileInline]  # Подключаем файлы внутрь заметки


@admin.register(StudyGroup)
class StudyGroupAdmin(admin.ModelAdmin):
    list_display = ('name', 'faculty', 'course', 'level')
    list_filter = ('faculty', 'course', 'level')
    search_fields = ('name', 'faculty', 'level')


@admin.register(StudentProfile)
class StudentProfileAdmin(admin.ModelAdmin):
    list_display = ('user', 'group', 'telegram_username', 'telegram_chat_id', 'telegram_notifications_enabled')
    list_filter = ('telegram_notifications_enabled',)
    search_fields = ('user__username', 'telegram_username', 'group__name')


@admin.register(MarkedCredit)
class MarkedCreditAdmin(admin.ModelAdmin):
    list_display = ('subject', 'user', 'group_name', 'date', 'start_time')
    list_filter = ('group_name', 'date')
    search_fields = ('subject', 'user__username')


@admin.register(TelegramNotificationLog)
class TelegramNotificationLogAdmin(admin.ModelAdmin):
    list_display = ('user', 'event_key', 'days_before', 'event_date', 'sent_at')
    list_filter = ('days_before', 'event_date')


@admin.register(StoredFile)
class StoredFileAdmin(admin.ModelAdmin):
    list_display = ('name', 'size', 'created_at', 'updated_at')
    search_fields = ('name',)
    readonly_fields = ('size', 'created_at', 'updated_at')
    exclude = ('content',)


admin.site.register(Subject)