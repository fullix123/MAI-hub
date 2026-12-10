from datetime import timedelta
import hmac
import json
import logging
from urllib.parse import quote

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, views as auth_views
from django.contrib.auth.decorators import login_required
from django.db.models import Count
from django.http import FileResponse, Http404, HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods, require_POST

from .forms import (
    CustomAuthenticationForm,
    NoteForm,
    ProfileGroupForm,
    SubjectForm,
    UserRegistrationForm,
)
from .models import MarkedCredit, Note, NoteFile, StudentProfile, StudyGroup, Subject
from .security import (
    apply_download_security_headers,
    clear_rate_limit,
    get_client_ip,
    is_inline_safe_extension,
    is_rate_limited,
    record_rate_limit_hit,
    validate_uploaded_files,
)
from .services.assessments import (
    build_lesson_key,
    get_user_assessments,
    get_user_marked_keys,
    is_notifiable_kinds,
    toggle_marked_credit,
)
from .services.mai_schedule import (
    WEEKDAYS,
    _week_bounds,
    get_cached_lessons,
    lessons_for_week,
)
from .services.telegram_bot import (
    build_deep_link,
    ensure_link_token,
    get_bot_username,
    get_cron_secret,
    get_webhook_secret,
    handle_update,
    is_bot_configured,
    send_due_reminder_for_credit,
    send_due_reminders,
    send_test_notification,
)

logger = logging.getLogger(__name__)


def _get_user_group(user):
    """Безопасно получить учебную группу пользователя (создав профиль при необходимости)."""
    profile, _ = StudentProfile.objects.get_or_create(user=user)
    return profile.group


def _validate_uploaded_files(files) -> list[str]:
    """Проверить расширения и размер загружаемых файлов."""
    return validate_uploaded_files(files)


def home(request):
    if request.user.is_authenticated:
        user_group = _get_user_group(request.user)
        subjects = (
            Subject.objects
            .filter(author=request.user)
            .annotate(notes_count=Count('notes'))
        )
        shared_notes_count = (
            Note.objects.filter(group=user_group, is_shared=True).count()
            if user_group
            else 0
        )
    else:
        user_group = None
        subjects = []
        shared_notes_count = 0

    return render(request, 'core/home.html', {
        'subjects': subjects,
        'user_group': user_group,
        'shared_notes_count': shared_notes_count,
    })


@login_required
def subject_detail(request, subject_id):
    subject = get_object_or_404(Subject, id=subject_id, author=request.user)
    query = request.GET.get('q', '').strip()
    notes = subject.notes.prefetch_related('files')
    if query:
        q_cf = query.casefold()
        notes = [
            note for note in notes
            if q_cf in note.title.casefold() or q_cf in note.content.casefold()
        ]

    return render(request, 'core/subject_detail.html', {
        'subject': subject,
        'notes': notes,
        'query': query,
    })


@login_required
def create_note(request, subject_id):
    subject = get_object_or_404(Subject, id=subject_id, author=request.user)
    user_group = _get_user_group(request.user)

    if request.method == 'POST':
        form = NoteForm(request.POST, request.FILES)
        files = request.FILES.getlist('files')
        file_errors = _validate_uploaded_files(files)
        for err in file_errors:
            messages.error(request, err)

        if form.is_valid() and not file_errors:
            note = form.save(commit=False)
            note.author = request.user
            note.group = user_group
            note.subject = subject
            if note.is_shared and not user_group:
                note.is_shared = False
                messages.warning(
                    request,
                    "Конспект сохранён как личный: чтобы делиться с группой, выберите группу в профиле.",
                )
            note.save()

            for uploaded in files:
                NoteFile.objects.create(note=note, file=uploaded)

            messages.success(request, "Конспект успешно создан.")
            return redirect('subject_detail', subject_id=subject.id)
    else:
        form = NoteForm()

    return render(request, 'core/create_note.html', {
        'form': form,
        'subject': subject,
        'user_group': user_group,
    })


@login_required
def note_detail(request, note_id):
    note = get_object_or_404(
        Note.objects.select_related('subject', 'author', 'group').prefetch_related('files'),
        id=note_id,
    )
    user_group = _get_user_group(request.user)
    if not note.can_view(request.user, user_group):
        raise Http404("Заметка не найдена")

    return render(request, 'core/note_detail.html', {
        'note': note,
        'is_owner': note.author_id == request.user.id,
    })


@login_required
def edit_note(request, note_id):
    note = get_object_or_404(Note, id=note_id, author=request.user)
    user_group = _get_user_group(request.user)

    if request.method == 'POST':
        form = NoteForm(request.POST, instance=note)
        files = request.FILES.getlist('files')
        file_errors = _validate_uploaded_files(files)
        for err in file_errors:
            messages.error(request, err)

        if form.is_valid() and not file_errors:
            updated_note = form.save(commit=False)
            if updated_note.group is None and user_group is not None:
                updated_note.group = user_group
            if updated_note.is_shared and not updated_note.group:
                updated_note.is_shared = False
                messages.warning(
                    request,
                    "Чтобы делиться с группой, сначала укажите учебную группу в профиле.",
                )
            updated_note.save()

            delete_ids = [
                int(file_id)
                for file_id in request.POST.getlist('delete_files')
                if file_id.isdigit()
            ]
            if delete_ids:
                NoteFile.objects.filter(id__in=delete_ids, note=note).delete()

            for uploaded in files:
                NoteFile.objects.create(note=note, file=uploaded)

            messages.success(request, "Заметка успешно обновлена.")
            return redirect('note_detail', note_id=note.id)
    else:
        form = NoteForm(instance=note)

    return render(request, 'core/edit_note.html', {'form': form, 'note': note})


@login_required
def delete_note(request, note_id):
    note = get_object_or_404(Note, id=note_id, author=request.user)
    subject_id = note.subject.id

    if request.method == 'POST':
        note.delete()
        messages.success(request, "Заметка удалена.")

    return redirect('subject_detail', subject_id=subject_id)


@login_required
def group_notes(request):
    user_group = _get_user_group(request.user)
    query = request.GET.get('q', '').strip()
    notes = Note.objects.none()

    if user_group:
        notes = (
            Note.objects
            .filter(group=user_group, is_shared=True)
            .select_related('subject', 'author')
            .prefetch_related('files')
        )
        if query:
            q_cf = query.casefold()
            notes = [
                note for note in notes
                if (
                    q_cf in note.title.casefold()
                    or q_cf in note.content.casefold()
                    or q_cf in note.subject.name.casefold()
                )
            ]

    return render(request, 'core/group_notes.html', {
        'user_group': user_group,
        'notes': notes,
        'query': query,
    })


class CustomLoginView(auth_views.LoginView):
    template_name = 'core/login.html'
    authentication_form = CustomAuthenticationForm
    redirect_authenticated_user = True

    def _login_rate_keys(self, request) -> tuple[str, str]:
        ip = get_client_ip(request)
        username = (request.POST.get('username') or '').strip().lower()
        return f"{ip}:{username}", ip

    def post(self, request, *args, **kwargs):
        limit = getattr(settings, 'LOGIN_RATE_LIMIT_ATTEMPTS', 5)
        window = getattr(settings, 'LOGIN_RATE_LIMIT_WINDOW_SECONDS', 300)
        user_key, ip = self._login_rate_keys(request)

        blocked_user, wait_user = is_rate_limited('login_user', user_key, limit, window)
        blocked_ip, wait_ip = is_rate_limited('login_ip', ip, limit * 2, window)
        if blocked_user or blocked_ip:
            retry_after = max(wait_user, wait_ip)
            form = self.form_class(request, initial={'username': (request.POST.get('username') or '').strip()})
            response = self.render_to_response(
                self.get_context_data(
                    form=form,
                    rate_limit_error=f"Слишком много неудачных попыток входа. Повторите через {retry_after} сек.",
                ),
                status=429,
            )
            response['Retry-After'] = str(retry_after)
            return response

        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        user_key, _ = self._login_rate_keys(self.request)
        clear_rate_limit('login_user', user_key)
        return super().form_valid(form)

    def form_invalid(self, form):
        window = getattr(settings, 'LOGIN_RATE_LIMIT_WINDOW_SECONDS', 300)
        user_key, ip = self._login_rate_keys(self.request)
        record_rate_limit_hit('login_user', user_key, window)
        record_rate_limit_hit('login_ip', ip, window)
        return super().form_invalid(form)


def register(request):
    if request.user.is_authenticated:
        return redirect('home')

    if request.method == 'POST':
        limit = getattr(settings, 'REGISTER_RATE_LIMIT_ATTEMPTS', 5)
        window = getattr(settings, 'REGISTER_RATE_LIMIT_WINDOW_SECONDS', 900)
        ip = get_client_ip(request)
        blocked, retry_after = is_rate_limited('register_ip', ip, limit, window)
        if blocked:
            form = UserRegistrationForm(initial={'username': (request.POST.get('username') or '').strip()})
            response = render(request, 'core/register.html', {
                'form': form,
                'has_groups': StudyGroup.objects.exists(),
                'rate_limit_error': f"Слишком много попыток регистрации. Повторите через {retry_after} сек.",
            }, status=429)
            response['Retry-After'] = str(retry_after)
            return response

        record_rate_limit_hit('register_ip', ip, window)
        form = UserRegistrationForm(request.POST)
        if form.is_valid():
            user = form.save()
            login(request, user)
            messages.success(request, f"Добро пожаловать, {user.username}!")
            return redirect('home')
    else:
        form = UserRegistrationForm()

    return render(request, 'core/register.html', {
        'form': form,
        'has_groups': StudyGroup.objects.exists(),
    })


@login_required
def create_subject(request):
    if request.method == 'POST':
        form = SubjectForm(request.POST, user=request.user)
        if form.is_valid():
            subject = form.save(commit=False)
            subject.author = request.user
            subject.save()
            messages.success(request, f"Предмет «{subject.name}» добавлен.")
            return redirect('home')
    else:
        form = SubjectForm(user=request.user)
    return render(request, 'core/create_subject.html', {'form': form})


@login_required
def delete_subject(request, subject_id):
    subject = get_object_or_404(Subject, id=subject_id, author=request.user)

    if request.method == 'POST':
        subject_name = subject.name
        subject.delete()
        messages.success(request, f"Предмет «{subject_name}» и все его заметки удалены.")

    return redirect('home')


@login_required
def schedule_view(request):
    user_group = _get_user_group(request.user)
    try:
        week_offset = int(request.GET.get('week', 0))
    except ValueError:
        week_offset = 0

    today = timezone.localdate()
    target_day = today + timedelta(weeks=week_offset)
    week_start, week_end = _week_bounds(target_day)

    if not user_group:
        return render(request, 'core/schedule.html', {
            'group_name': None,
            'week_start': week_start,
            'week_end': week_end,
            'week_offset': week_offset,
            'prev_week': week_offset - 1,
            'next_week': week_offset + 1,
            'days_schedule': [],
            'error_message': "Сначала выберите учебную группу в профиле.",
        })

    group_name = user_group.name
    force_refresh = request.GET.get('refresh') == '1'
    all_lessons, error_message = get_cached_lessons(group_name, force_refresh=force_refresh)

    days_schedule = []
    if all_lessons is not None:
        marked_keys = get_user_marked_keys(request.user, group_name)
        week_lessons = lessons_for_week(all_lessons, target_day)
        by_date = {}
        for lesson in week_lessons:
            lesson_key = build_lesson_key(lesson)
            entry = {
                'lesson': lesson,
                'key': lesson_key,
                'is_official_assessment': is_notifiable_kinds(lesson.kinds),
                'is_marked_credit': lesson_key in marked_keys,
            }
            by_date.setdefault(lesson.date, []).append(entry)

        for offset in range(7):
            current_day = week_start + timedelta(days=offset)
            day_lessons = by_date.get(current_day, [])
            if day_lessons or current_day.weekday() < 6:
                days_schedule.append({
                    'date': current_day,
                    'weekday': WEEKDAYS[current_day.weekday()],
                    'lessons': day_lessons,
                    'is_today': current_day == today,
                })

    return render(request, 'core/schedule.html', {
        'group_name': group_name,
        'week_start': week_start,
        'week_end': week_end,
        'week_offset': week_offset,
        'prev_week': week_offset - 1,
        'next_week': week_offset + 1,
        'days_schedule': days_schedule,
        'error_message': error_message,
    })


@login_required
@require_POST
def toggle_credit_view(request):
    profile, _ = StudentProfile.objects.select_related('group').get_or_create(user=request.user)
    user_group = profile.group
    is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    try:
        week_offset = int((request.POST.get('week') or '0').strip())
    except ValueError:
        week_offset = 0

    redirect_target = reverse('schedule')
    if week_offset:
        redirect_target = f"{redirect_target}?week={week_offset}"

    if not user_group:
        msg = "Сначала выберите учебную группу в профиле."
        if is_ajax:
            return JsonResponse({'ok': False, 'error': msg}, status=400)
        messages.error(request, msg)
        return redirect('profile')

    lesson_key = (request.POST.get('lesson_key') or '').strip()
    all_lessons, error_message = get_cached_lessons(user_group.name)
    has_existing = MarkedCredit.objects.filter(
        user=request.user,
        lesson_key=lesson_key,
    ).exists()
    if all_lessons is None and not has_existing:
        msg = error_message or "Не удалось загрузить расписание группы."
        if is_ajax:
            return JsonResponse({'ok': False, 'error': msg}, status=503)
        messages.error(request, msg)
        return redirect(redirect_target)

    try:
        created, credit = toggle_marked_credit(
            request.user,
            user_group.name,
            all_lessons,
            lesson_key,
        )
    except ValueError as error:
        if is_ajax:
            return JsonResponse({'ok': False, 'error': str(error)}, status=400)
        messages.error(request, str(error))
        return redirect(redirect_target)

    reminder_sent = False
    if created and credit is not None:
        reminder_sent = send_due_reminder_for_credit(profile, credit)

    status_text = (
        "Пара отмечена как зачёт и добавлена в «Экзамены»."
        if created
        else "Отметка зачёта снята."
    )
    if reminder_sent:
        status_text = f"{status_text} Напоминание отправлено в Telegram."
    if is_ajax:
        return JsonResponse({
            'ok': True,
            'marked': created,
            'credit_id': credit.id if credit else None,
            'reminder_sent': reminder_sent,
            'message': status_text,
        })

    messages.success(request, status_text)
    return redirect(redirect_target)


@login_required
def profile_view(request):
    profile, _ = StudentProfile.objects.get_or_create(user=request.user)
    form = ProfileGroupForm(instance=profile)

    if request.method == 'POST':
        action = (request.POST.get('action') or 'save_group').strip()
        if action == 'tg_refresh_link':
            if is_bot_configured():
                ensure_link_token(profile, force_new=True)
                messages.success(request, "Ссылка привязки Telegram обновлена (действует 30 минут).")
            else:
                messages.error(request, "Telegram-бот пока не настроен: укажите TELEGRAM_BOT_TOKEN в .env.")
            return redirect('profile')
        if action == 'tg_toggle_notifications':
            enabled = request.POST.get('telegram_notifications_enabled') in ('on', 'true', '1')
            profile.telegram_notifications_enabled = enabled
            profile.save(update_fields=['telegram_notifications_enabled'])
            messages.success(
                request,
                "Напоминания в Telegram включены." if enabled else "Напоминания в Telegram приостановлены.",
            )
            return redirect('profile')
        if action == 'tg_test':
            ok, info_msg = send_test_notification(profile)
            if ok:
                messages.success(request, info_msg)
            else:
                messages.error(request, info_msg)
            return redirect('profile')
        if action == 'tg_unlink':
            profile.telegram_chat_id = None
            profile.telegram_username = ''
            profile.telegram_link_token = ''
            profile.telegram_link_token_expires_at = None
            profile.save(update_fields=[
                'telegram_chat_id',
                'telegram_username',
                'telegram_link_token',
                'telegram_link_token_expires_at',
            ])
            messages.success(request, "Telegram отвязан от профиля.")
            return redirect('profile')

        form = ProfileGroupForm(request.POST, instance=profile)
        if form.is_valid():
            form.save()
            messages.success(request, f"Учебная группа изменена на {profile.group.name}.")
            return redirect('home')

    tg_bot_configured = is_bot_configured()
    tg_link_token = ''
    tg_deep_link = ''
    tg_bot_username = ''
    if tg_bot_configured:
        if not profile.has_telegram:
            tg_link_token = ensure_link_token(profile)
            tg_deep_link = build_deep_link(tg_link_token, allow_network=True)
        tg_bot_username = get_bot_username(allow_network=False)

    return render(request, 'core/profile.html', {
        'form': form,
        'profile': profile,
        'tg_bot_configured': tg_bot_configured,
        'tg_bot_username': tg_bot_username,
        'tg_link_token': tg_link_token,
        'tg_deep_link': tg_deep_link,
        'tg_reminder_hour': getattr(settings, 'TELEGRAM_REMINDER_HOUR', 12),
    })


@login_required
def import_subjects(request):
    if request.method != 'POST':
        return redirect('home')

    user_group = _get_user_group(request.user)
    if not user_group:
        messages.error(request, "Сначала выберите учебную группу в профиле.")
        return redirect('profile')

    group_name = user_group.name
    all_lessons, error_message = get_cached_lessons(group_name)
    if all_lessons is None:
        messages.error(request, error_message or f"Не удалось загрузить расписание для {group_name}.")
        return redirect('home')

    schedule_subjects = sorted({
        lesson.subject.strip()[:100]
        for lesson in all_lessons
        if lesson.subject and lesson.subject.strip()
    })

    existing_names = {
        name.strip().casefold()
        for name in Subject.objects.filter(author=request.user).values_list('name', flat=True)
    }

    new_subjects = [
        Subject(author=request.user, name=name)
        for name in schedule_subjects
        if name.casefold() not in existing_names
    ]

    if new_subjects:
        Subject.objects.bulk_create(new_subjects)
        messages.success(request, f"Импортировано новых предметов из расписания: {len(new_subjects)}.")
    else:
        messages.info(request, "Все предметы из расписания уже есть в вашем списке.")

    return redirect('home')


@login_required
def download_note_md(request, note_id):
    note = get_object_or_404(Note, id=note_id)
    user_group = _get_user_group(request.user)
    if not note.can_view(request.user, user_group):
        raise Http404("Заметка не найдена")

    md_text = f"# {note.title}\n\n{note.content}"
    response = HttpResponse(md_text, content_type="text/markdown; charset=utf-8")

    filename = quote(f"{note.title}.md")
    response["Content-Disposition"] = f"attachment; filename*=UTF-8''{filename}"
    return response


@login_required
def download_note_file(request, file_id):
    file_obj = get_object_or_404(NoteFile.objects.select_related('note'), id=file_id)
    user_group = _get_user_group(request.user)
    if not file_obj.note.can_view(request.user, user_group):
        raise Http404("Файл не найден")

    try:
        file_handle = file_obj.file.open('rb')
    except FileNotFoundError as error:
        raise Http404("Файл отсутствует на сервере") from error

    as_attachment = (request.GET.get('download') == '1') or not is_inline_safe_extension(file_obj.filename)
    response = FileResponse(file_handle, as_attachment=as_attachment, filename=file_obj.filename)
    return apply_download_security_headers(response, file_obj.filename, as_attachment=as_attachment)


@login_required
def exams_view(request):
    profile, _ = StudentProfile.objects.select_related('group').get_or_create(user=request.user)
    user_group = profile.group
    tg_connected = profile.has_telegram
    tg_enabled = profile.telegram_notifications_enabled

    if not user_group:
        return render(request, 'core/exams.html', {
            'group_name': None,
            'upcoming_exams': [],
            'past_exams': [],
            'error_message': "Сначала выберите учебную группу в профиле.",
            'tg_connected': tg_connected,
            'tg_enabled': tg_enabled,
        })

    group_name = user_group.name
    force_refresh = request.GET.get('refresh') == '1'
    all_lessons, error_message = get_cached_lessons(group_name, force_refresh=force_refresh)

    upcoming_exams = []
    past_exams = []
    today = timezone.localdate()
    assessments = get_user_assessments(
        request.user,
        group_name,
        all_lessons=all_lessons,
        only_notifiable=True,
    )
    for exam in assessments:
        days_left = (exam.date - today).days
        item = {
            'lesson': exam,
            'weekday': WEEKDAYS[exam.date.weekday()],
            'days_left': days_left,
        }
        if days_left >= 0:
            upcoming_exams.append(item)
        else:
            past_exams.append(item)

    page_error = error_message if (error_message and not upcoming_exams and not past_exams) else None
    schedule_warning = error_message if (error_message and (upcoming_exams or past_exams)) else None

    return render(request, 'core/exams.html', {
        'group_name': group_name,
        'upcoming_exams': upcoming_exams,
        'past_exams': past_exams,
        'error_message': page_error,
        'schedule_warning': schedule_warning,
        'tg_connected': tg_connected,
        'tg_enabled': tg_enabled,
    })


@login_required
@require_POST
def remove_credit_view(request, credit_id):
    credit = get_object_or_404(MarkedCredit, id=credit_id, user=request.user)
    subject_name = credit.subject
    credit.delete()
    messages.success(request, f"Отметка зачёта для «{subject_name}» снята.")
    return redirect('exams')


@require_http_methods(['GET', 'HEAD'])
def healthz_view(request):
    """Простая проверка живости сервиса для Render."""
    return HttpResponse("ok", content_type="text/plain")


@csrf_exempt
@require_POST
def telegram_webhook_view(request):
    """Приём входящих сообщений Telegram-бота по Webhook (для работы на Render)."""
    expected_secret = get_webhook_secret()
    provided_secret = request.headers.get('X-Telegram-Bot-Api-Secret-Token', '')
    if not expected_secret or not hmac.compare_digest(provided_secret, expected_secret):
        return HttpResponseForbidden("Forbidden")

    try:
        payload = json.loads(request.body.decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return JsonResponse({'ok': False, 'error': 'invalid_json'}, status=400)

    if not isinstance(payload, dict):
        return JsonResponse({'ok': False, 'error': 'invalid_payload'}, status=400)

    try:
        handle_update(payload)
    except Exception:
        logger.exception("Неожиданная ошибка при обработке webhook Telegram")
    return JsonResponse({'ok': True})


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def telegram_cron_reminders_view(request):
    """Защищённый URL для запуска ежедневной рассылки напоминаний внешним планировщиком."""
    expected_secret = get_cron_secret()
    provided_secret = (request.headers.get('X-Cron-Secret') or '').strip()
    if not provided_secret:
        auth_header = (request.headers.get('Authorization') or '').strip()
        if auth_header.lower().startswith('bearer '):
            provided_secret = auth_header[7:].strip()

    if not expected_secret or not hmac.compare_digest(provided_secret, expected_secret):
        return HttpResponseForbidden("Forbidden")

    ignore_time = request.GET.get('ignore_time') == '1'
    stats = send_due_reminders(ignore_time=ignore_time)
    return JsonResponse({'ok': True, **stats})
