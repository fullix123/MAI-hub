from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

urlpatterns = [
    path('', views.home, name='home'),

    # Авторизация и регистрация
    path('register/', views.register, name='register'),
    path('login/', views.CustomLoginView.as_view(), name='login'),
    path('logout/', auth_views.LogoutView.as_view(next_page='login'), name='logout'),

    # Предметы и заметки
    path('subject/create/', views.create_subject, name='create_subject'),
    path('subject/<int:subject_id>/delete/', views.delete_subject, name='delete_subject'),
    path('subject/<int:subject_id>/', views.subject_detail, name='subject_detail'),
    path('subject/<int:subject_id>/note/create/', views.create_note, name='create_note'),
    path('note/<int:note_id>/', views.note_detail, name='note_detail'),
    path('note/<int:note_id>/edit/', views.edit_note, name='edit_note'),
    path('note/<int:note_id>/delete/', views.delete_note, name='delete_note'),
    path('note/<int:note_id>/download/', views.download_note_md, name='download_note_md'),
    path('file/<int:file_id>/download/', views.download_note_file, name='download_note_file'),

    # Группа, расписание, профиль
    path('group-notes/', views.group_notes, name='group_notes'),
    path('schedule/', views.schedule_view, name='schedule'),
    path('schedule/toggle-credit/', views.toggle_credit_view, name='toggle_credit'),
    path('exams/', views.exams_view, name='exams'),
    path('exams/remove-credit/<int:credit_id>/', views.remove_credit_view, name='remove_credit'),
    path('profile/', views.profile_view, name='profile'),
    path('subjects/import/', views.import_subjects, name='import_subjects'),

    # Интеграции и служебные эндпоинты (Render / Telegram Webhook / Cron)
    path('healthz/', views.healthz_view, name='healthz'),
    path('telegram/webhook/', views.telegram_webhook_view, name='telegram_webhook'),
    path('telegram/cron-reminders/', views.telegram_cron_reminders_view, name='telegram_cron_reminders'),
]
