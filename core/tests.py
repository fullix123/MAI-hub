import os
import shutil
import tempfile
from datetime import date, datetime, time, timedelta
from io import StringIO
import json
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from zoneinfo import ZoneInfo

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.forms import SubjectForm
from core.models import (
    MarkedCredit,
    Note,
    NoteFile,
    StoredFile,
    StudentProfile,
    StudyGroup,
    Subject,
    TelegramNotificationLog,
)
from core.services.assessments import build_lesson_key, get_user_assessments
from core.services.mai_schedule import (
    GROUPS_JSON_URL,
    Lesson,
    fetch_mai_groups,
    filter_exams,
    get_cached_lessons,
    lessons_for_week,
    parse_groups_catalog_html,
    parse_groups_json,
    parse_schedule,
    parse_time,
)
from core.services.telegram_bot import (
    bind_chat_by_token,
    ensure_link_token,
    get_webhook_secret,
    handle_update,
    send_due_reminders,
)
from core.storage import DatabaseStorage
from core.templatetags.markdown_extras import render_markdown
from core.templatetags.ui_extras import lesson_kind_class
from core.security import get_client_ip
from mai_hub.env import get_env_bool, load_env, resolve_secret_key
from mai_hub.settings import _get_env_int, _get_env_list


class MarkdownRenderTests(TestCase):
    def test_renders_markdown_and_protects_latex(self):
        src = (
            "# Заголовок\n\n"
            "Формула с подчёркиваниями: $x_1 + x_2 = y_n$ и блок:\n\n"
            "$$\n\\int_0^1 x^2 \\, dx = \\frac{1}{3}\n$$\n\n"
            "Код: `$not_math$`"
        )
        rendered = str(render_markdown(src))
        self.assertIn("<h1>Заголовок</h1>", rendered)
        self.assertIn("$x_1 + x_2 = y_n$", rendered)
        self.assertIn("\\int_0^1 x^2 \\, dx", rendered)
        self.assertIn("<code>$not_math$</code>", rendered)
        self.assertNotIn("<em>", rendered)

    def test_sanitizes_xss_outside_and_inside_math(self):
        src = (
            '<script>alert("xss")</script>\n'
            '<img src=x onerror="alert(1)">\n'
            '$<script>alert(2)</script>$'
        )
        rendered = str(render_markdown(src))
        self.assertNotIn("<script>", rendered)
        self.assertNotIn("onerror", rendered)
        self.assertIn("$&lt;script&gt;alert(2)&lt;/script&gt;$", rendered)


class UiHelpersTests(TestCase):
    def test_lesson_kind_badge_colors(self):
        self.assertEqual(lesson_kind_class(("ЛК",)), "badge-purple")
        self.assertEqual(lesson_kind_class(("ПЗ",)), "badge-green")
        self.assertEqual(lesson_kind_class(("ЛР",)), "badge-orange")
        self.assertEqual(lesson_kind_class(("Экзамен",)), "badge-red")
        self.assertEqual(lesson_kind_class(("Зачёт",)), "badge-muted")


class MaiScheduleServiceTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_parse_time_supports_single_and_double_digit_hours(self):
        self.assertEqual(parse_time("9:00:00"), time(9, 0, 0))
        self.assertEqual(parse_time("14:30"), time(14, 30, 0))

    def test_parse_schedule_week_and_exams(self):
        raw_schedule = {
            "group": "М8О-201Б-23",
            "01.12.2026": {
                "pairs": {
                    "1": {
                        "Математический анализ": {
                            "time_start": "9:00:00",
                            "time_end": "10:35:00",
                            "type": {"ЛК": 1},
                            "lector": {"1": "Иванов И.И."},
                            "room": {"1": "ГУК Б-201"},
                            "lms": "",
                            "teams": [],
                            "other": None,
                        }
                    }
                }
            },
            "20.01.2027": {
                "pairs": {
                    "2": {
                        "Алгоритмы и структуры данных": {
                            "time_start": "10:45:00",
                            "time_end": "12:20:00",
                            "type": {"Экзамен": 1},
                            "lector": {"1": "Петров П.П."},
                            "room": {"1": "ГУК В-305"},
                        }
                    }
                }
            },
        }
        lessons = parse_schedule(raw_schedule)
        self.assertEqual(len(lessons), 2)
        self.assertEqual(lessons[0].subject, "Математический анализ")
        self.assertEqual(lessons[0].start, time(9, 0, 0))

        week_lessons = lessons_for_week(lessons, date(2026, 12, 3))
        self.assertEqual(len(week_lessons), 1)
        self.assertEqual(week_lessons[0].subject, "Математический анализ")

        exams = filter_exams(lessons)
        self.assertEqual(len(exams), 1)
        self.assertEqual(exams[0].subject, "Алгоритмы и структуры данных")

    def test_parse_groups_catalog_html(self):
        html = """
        <select name="department">
            <option value="all">Все</option>
            <option value="Институт №8">Институт №8</option>
        </select>
        <a href="index.php?group=%D0%9C8%D0%9E-201%D0%91-23">М8О-201Б-23</a>
        <a href="index.php?group=М8О-202Б-23">М8О-202Б-23</a>
        """
        institutes, groups = parse_groups_catalog_html(html)
        self.assertEqual(institutes, ["Институт №8"])
        self.assertEqual(groups, ["М8О-201Б-23", "М8О-202Б-23"])

    def test_parse_groups_json_filters_and_deduplicates(self):
        payload = [
            {"name": "М3О-236БВ-25", "fac": "Институт №3", "level": "Базовое высшее образование", "course": "2"},
            {"name": "М3О-236БВ-25", "fac": "Институт №3", "level": "Базовое высшее образование", "course": "2"},
            {"name": "М8О-101Б-26", "fac": "Институт №8", "level": "Бакалавриат", "course": "1"},
        ]
        all_items = parse_groups_json(payload)
        self.assertEqual([item.name for item in all_items], ["М3О-236БВ-25", "М8О-101Б-26"])
        self.assertEqual(all_items[0].faculty, "Институт №3")
        self.assertEqual(all_items[0].course, "2")

        inst3 = parse_groups_json(payload, institute="институт №3")
        self.assertEqual([item.name for item in inst3], ["М3О-236БВ-25"])

    def test_fetch_mai_groups_falls_back_to_html_on_json_error(self):
        html = '<a href="index.php?group=М3О-101Б-26">М3О-101Б-26</a>'

        def fake_http_get(url, timeout=20, retries=2):
            if url == GROUPS_JSON_URL:
                raise TimeoutError("timed out")
            return html.encode("utf-8")

        with patch("core.services.mai_schedule._http_get", side_effect=fake_http_get):
            self.assertEqual(fetch_mai_groups(), ["М3О-101Б-26"])

    def test_get_cached_lessons_caches_and_handles_404(self):
        sample = [
            Lesson(
                group="М8О-201Б-23",
                date=date(2026, 12, 3),
                start=time(9, 0),
                end=time(10, 35),
                subject="Физика",
                kinds=("ЛК",),
                teachers=("Сидоров С.С.",),
                rooms=("101",),
                links=(),
            )
        ]
        with patch("core.services.mai_schedule.get_lessons", return_value=sample) as mock_get:
            lessons_first, err1 = get_cached_lessons("М8О-201Б-23")
            lessons_second, err2 = get_cached_lessons("М8О-201Б-23")
            self.assertIsNone(err1)
            self.assertIsNone(err2)
            self.assertEqual(lessons_first, sample)
            self.assertEqual(lessons_second, sample)
            self.assertEqual(mock_get.call_count, 1)

        with patch(
            "core.services.mai_schedule.get_lessons",
            side_effect=HTTPError(url="https://example.com", code=404, msg="Not Found", hdrs=None, fp=None),
        ):
            lessons, err = get_cached_lessons("НЕСУЩ-000")
            self.assertIsNone(lessons)
            self.assertIn("не найдена", err)


class LoadMaiGroupsCommandTests(TestCase):
    def test_load_manual_groups_is_idempotent(self):
        out = StringIO()
        call_command("load_mai_groups", groups=["М8О-201Б-23", "М8О-202Б-23"], stdout=out)
        self.assertEqual(StudyGroup.objects.count(), 2)

        call_command("load_mai_groups", groups=["М8О-201Б-23", "М8О-203Б-23"], stdout=out)
        self.assertEqual(StudyGroup.objects.count(), 3)

    def test_load_groups_from_mai_mock(self):
        out = StringIO()
        with patch(
            "core.management.commands.load_mai_groups.fetch_mai_groups",
            return_value=["М3О-101Б-25", "М8О-201Б-23"],
        ):
            call_command("load_mai_groups", stdout=out)
        self.assertTrue(StudyGroup.objects.filter(name="М3О-101Б-25").exists())

    def test_load_groups_populates_and_updates_metadata_from_json(self):
        StudyGroup.objects.create(name="М3О-236БВ-25")
        payload = (
            '[{"name": "М3О-236БВ-25", "fac": "Институт №3", "level": "Базовое высшее образование", "course": "2"},'
            '{"name": "М8О-101Б-26", "fac": "Институт №8", "level": "Бакалавриат", "course": "1"}]'
        ).encode("utf-8")
        out = StringIO()
        with patch("core.services.mai_schedule._http_get", return_value=payload):
            call_command("load_mai_groups", stdout=out)

        updated = StudyGroup.objects.get(name="М3О-236БВ-25")
        self.assertEqual(updated.faculty, "Институт №3")
        self.assertEqual(updated.course, "2")
        self.assertEqual(updated.meta_label, "Институт №3 · 2 курс")
        created = StudyGroup.objects.get(name="М8О-101Б-26")
        self.assertEqual(created.faculty, "Институт №8")


class AccessControlAndViewsTests(TestCase):
    def setUp(self):
        cache.clear()
        self.tmp_media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp_media, ignore_errors=True)

        self.group1 = StudyGroup.objects.create(name="М8О-201Б-23")
        self.group2 = StudyGroup.objects.create(name="М3О-236БВ-25")

        self.user_a = User.objects.create_user(username="student_a", password="Password123!")
        StudentProfile.objects.create(user=self.user_a, group=self.group1)

        self.user_b = User.objects.create_user(username="student_b", password="Password123!")
        StudentProfile.objects.create(user=self.user_b, group=self.group1)

        self.user_c = User.objects.create_user(username="student_c", password="Password123!")
        StudentProfile.objects.create(user=self.user_c, group=self.group2)

        self.user_no_profile = User.objects.create_user(username="admin_no_prof", password="Password123!")

        self.subject_a = Subject.objects.create(author=self.user_a, name="Дискретная математика")
        self.private_note_a = Note.objects.create(
            author=self.user_a,
            group=self.group1,
            subject=self.subject_a,
            title="Приватная лекция",
            content="Секретный текст",
            is_shared=False,
        )
        self.shared_note_a = Note.objects.create(
            author=self.user_a,
            group=self.group1,
            subject=self.subject_a,
            title="Общая лекция",
            content="Конспект для группы",
            is_shared=True,
        )

    def test_anonymous_redirected_to_custom_login_url(self):
        response = self.client.get(reverse("schedule"))
        self.assertRedirects(response, f"{reverse('login')}?next={reverse('schedule')}")

    def test_idor_protection_on_private_subject_and_notes(self):
        client_b = Client()
        client_b.force_login(self.user_b)

        self.assertEqual(client_b.get(reverse("subject_detail", args=[self.subject_a.id])).status_code, 404)
        self.assertEqual(
            client_b.post(
                reverse("create_note", args=[self.subject_a.id]),
                {"title": "Взлом", "content": "Текст"},
            ).status_code,
            404,
        )
        self.assertFalse(Note.objects.filter(title="Взлом").exists())

        self.assertEqual(client_b.get(reverse("note_detail", args=[self.private_note_a.id])).status_code, 404)
        self.assertEqual(client_b.get(reverse("edit_note", args=[self.private_note_a.id])).status_code, 404)
        self.assertEqual(client_b.post(reverse("delete_note", args=[self.private_note_a.id])).status_code, 404)
        self.assertEqual(client_b.get(reverse("download_note_md", args=[self.private_note_a.id])).status_code, 404)
        self.assertEqual(client_b.post(reverse("delete_subject", args=[self.subject_a.id])).status_code, 404)
        self.assertTrue(Note.objects.filter(id=self.private_note_a.id).exists())
        self.assertTrue(Subject.objects.filter(id=self.subject_a.id).exists())

    def test_shared_note_visible_only_to_same_group_and_read_only(self):
        client_b = Client()
        client_b.force_login(self.user_b)

        group_resp = client_b.get(reverse("group_notes"))
        self.assertEqual(group_resp.status_code, 200)
        self.assertContains(group_resp, "Общая лекция")
        self.assertNotContains(group_resp, "Приватная лекция")

        detail_resp = client_b.get(reverse("note_detail", args=[self.shared_note_a.id]))
        self.assertEqual(detail_resp.status_code, 200)
        self.assertNotContains(detail_resp, reverse("edit_note", args=[self.shared_note_a.id]))
        self.assertEqual(client_b.get(reverse("download_note_md", args=[self.shared_note_a.id])).status_code, 200)
        self.assertEqual(client_b.post(reverse("edit_note", args=[self.shared_note_a.id]), {"title": "X"}).status_code, 404)
        self.assertEqual(client_b.post(reverse("delete_note", args=[self.shared_note_a.id])).status_code, 404)

        client_c = Client()
        client_c.force_login(self.user_c)
        self.assertEqual(client_c.get(reverse("note_detail", args=[self.shared_note_a.id])).status_code, 404)
        self.assertEqual(client_c.get(reverse("download_note_md", args=[self.shared_note_a.id])).status_code, 404)
        self.assertNotContains(client_c.get(reverse("group_notes")), "Общая лекция")

    def test_user_without_profile_or_group_does_not_crash(self):
        client = Client()
        client.force_login(self.user_no_profile)

        for url_name in ("home", "schedule", "exams", "group_notes", "profile"):
            resp = client.get(reverse(url_name))
            self.assertEqual(resp.status_code, 200, f"Неожиданный статус для {url_name}")

        subj = Subject.objects.create(author=self.user_no_profile, name="Личный предмет")
        resp = client.post(
            reverse("create_note", args=[subj.id]),
            {"title": "Личная заметка", "content": "Текст", "is_shared": "on"},
        )
        self.assertRedirects(resp, reverse("subject_detail", args=[subj.id]))
        created = Note.objects.get(title="Личная заметка")
        self.assertIsNone(created.group)
        self.assertFalse(created.is_shared)

    def test_file_upload_download_and_auto_delete_on_disk(self):
        with override_settings(MEDIA_ROOT=self.tmp_media):
            client_a = Client()
            client_a.force_login(self.user_a)

            uploaded = SimpleUploadedFile("lecture1.txt", b"Hello MAI!", content_type="text/plain")
            resp = client_a.post(
                reverse("create_note", args=[self.subject_a.id]),
                {"title": "С файлом", "content": "Смотри файл", "files": uploaded},
            )
            self.assertRedirects(resp, reverse("subject_detail", args=[self.subject_a.id]))

            note = Note.objects.get(title="С файлом")
            note_file = note.files.get()
            file_path = Path(note_file.file.path)
            self.assertTrue(file_path.is_file())

            dl_resp = client_a.get(reverse("download_note_file", args=[note_file.id]))
            self.assertEqual(dl_resp.status_code, 200)
            self.assertEqual(b"".join(dl_resp.streaming_content), b"Hello MAI!")
            dl_resp.close()

            client_b = Client()
            client_b.force_login(self.user_b)
            self.assertEqual(client_b.get(reverse("download_note_file", args=[note_file.id])).status_code, 404)

            client_a.post(reverse("delete_note", args=[note.id]))
            self.assertFalse(file_path.exists())

    def test_oversized_file_rejected_without_saving_note(self):
        with override_settings(MEDIA_ROOT=self.tmp_media, MAX_UPLOAD_FILE_SIZE_MB=0):
            client_a = Client()
            client_a.force_login(self.user_a)

            uploaded = SimpleUploadedFile("big.txt", b"12345", content_type="text/plain")
            resp = client_a.post(
                reverse("create_note", args=[self.subject_a.id]),
                {"title": "Большой файл", "content": "Текст", "files": uploaded},
            )
            self.assertEqual(resp.status_code, 200)
            self.assertFalse(Note.objects.filter(title="Большой файл").exists())

    def test_import_subjects_deduplicates_case_insensitively(self):
        cache.clear()
        sample = [
            Lesson("М8О-201Б-23", date(2026, 12, 3), time(9, 0), time(10, 35), "дискретная математика", ("ЛК",), (), (), ()),
            Lesson("М8О-201Б-23", date(2026, 12, 3), time(10, 45), time(12, 20), "Операционные системы", ("ПЗ",), (), (), ()),
        ]
        client_a = Client()
        client_a.force_login(self.user_a)

        with patch("core.services.mai_schedule.get_lessons", return_value=sample):
            resp = client_a.post(reverse("import_subjects"))
            self.assertRedirects(resp, reverse("home"))

        names = list(Subject.objects.filter(author=self.user_a).values_list("name", flat=True))
        self.assertEqual(sorted(names), ["Дискретная математика", "Операционные системы"])

    def test_subject_form_prevents_duplicate_for_same_user(self):
        form_dup = SubjectForm(data={"name": "  дискретная математика  "}, user=self.user_a)
        self.assertFalse(form_dup.is_valid())

        form_other_user = SubjectForm(data={"name": "Дискретная математика"}, user=self.user_b)
        self.assertTrue(form_other_user.is_valid())

    def test_home_escapes_quotes_in_subject_delete_attributes_and_renders_dialog(self):
        Subject.objects.create(author=self.user_a, name="C'est 'Тест'")
        client_a = Client()
        client_a.force_login(self.user_a)
        resp = client_a.get(reverse("home"))
        self.assertContains(resp, 'id="confirm-delete-dialog"')
        self.assertContains(resp, 'data-delete-title="Удалить предмет «C&#x27;est &#x27;Тест&#x27;»?"')

    def test_cyrillic_case_insensitive_search_in_subject_detail(self):
        client_a = Client()
        client_a.force_login(self.user_a)
        resp = client_a.get(reverse("subject_detail", args=[self.subject_a.id]), {"q": "приватная"})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Приватная лекция")
        self.assertNotContains(resp, "Общая лекция")

    def test_all_pages_render_and_edit_note_deletes_selected_file(self):
        anon = Client()
        for url_name in ("home", "login", "register"):
            self.assertEqual(anon.get(reverse(url_name)).status_code, 200)

        client_a = Client()
        client_a.force_login(self.user_a)
        for url in (
            reverse("create_subject"),
            reverse("create_note", args=[self.subject_a.id]),
            reverse("edit_note", args=[self.private_note_a.id]),
            reverse("profile"),
        ):
            self.assertEqual(client_a.get(url).status_code, 200)

        cache.clear()
        today = timezone.localdate()
        sample = [
            Lesson("М8О-201Б-23", today, time(9, 0), time(10, 35), "Физика", ("ЛК",), ("Иванов И.И.",), ("101",), ("https://lms.mai.ru",)),
            Lesson("М8О-201Б-23", today + timedelta(days=30), time(10, 0), time(12, 0), "Физика", ("Экзамен",), ("Иванов И.И.",), ("202",), ()),
        ]
        with patch("core.services.mai_schedule.get_lessons", return_value=sample):
            sched_resp = client_a.get(reverse("schedule"))
            self.assertContains(sched_resp, "Физика")
            self.assertContains(sched_resp, "badge-purple")
            exams_resp = client_a.get(reverse("exams"))
            self.assertContains(exams_resp, "Экзамен")
            self.assertContains(exams_resp, "badge-red")

        with override_settings(MEDIA_ROOT=self.tmp_media):
            uploaded = SimpleUploadedFile("to_remove.txt", b"bye", content_type="text/plain")
            note_file = NoteFile.objects.create(note=self.private_note_a, file=uploaded)
            file_path = Path(note_file.file.path)
            self.assertTrue(file_path.is_file())

            resp = client_a.post(
                reverse("edit_note", args=[self.private_note_a.id]),
                {
                    "title": "Обновлённая лекция",
                    "content": "Новый текст",
                    "delete_files": [str(note_file.id)],
                },
            )
            self.assertRedirects(resp, reverse("note_detail", args=[self.private_note_a.id]))
            self.assertFalse(NoteFile.objects.filter(id=note_file.id).exists())
            self.assertFalse(file_path.exists())

    def test_register_and_profile_render_searchable_group_combobox_and_submit(self):
        self.group2.faculty = "Институт №3"
        self.group2.course = "2"
        self.group2.level = "Базовое высшее образование"
        self.group2.save()

        anon = Client()
        reg_resp = anon.get(reverse("register"))
        self.assertEqual(reg_resp.status_code, 200)
        self.assertContains(reg_resp, "data-group-combobox")
        self.assertContains(reg_resp, 'data-meta="Институт №3 · 2 курс"')
        self.assertContains(reg_resp, 'data-level="Базовое высшее образование"')

        client_a = Client()
        client_a.force_login(self.user_a)
        prof_get = client_a.get(reverse("profile"))
        self.assertContains(prof_get, "data-group-combobox")
        self.assertContains(prof_get, f'<option value="{self.group1.pk}"')

        prof_post = client_a.post(reverse("profile"), {"group": self.group2.pk})
        self.assertRedirects(prof_post, reverse("home"))
        self.user_a.profile.refresh_from_db()
        self.assertEqual(self.user_a.profile.group, self.group2)


class EnvLoaderTests(TestCase):
    def test_load_env_parses_values_and_preserves_existing_env(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            env_path = Path(tmp_dir) / ".env"
            env_path.write_text(
                "# Комментарий\n"
                "\n"
                "TEST_EXISTING=from_file\n"
                'export TEST_QUOTED="hello=world"\n'
                "TEST_SINGLE='single_val'\n"
                "TEST_HASH=abc#123\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"TEST_EXISTING": "from_os"}, clear=False):
                for key in ("TEST_QUOTED", "TEST_SINGLE", "TEST_HASH"):
                    os.environ.pop(key, None)
                load_env(env_path)
                self.assertEqual(os.environ["TEST_EXISTING"], "from_os")
                self.assertEqual(os.environ["TEST_QUOTED"], "hello=world")
                self.assertEqual(os.environ["TEST_SINGLE"], "single_val")
                self.assertEqual(os.environ["TEST_HASH"], "abc#123")

    def test_load_env_ignores_missing_file(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            load_env(Path(tmp_dir) / "missing.env")

    def test_env_parsing_helpers(self):
        with patch.dict(
            os.environ,
            {
                "TEST_HOSTS": "127.0.0.1, localhost , ",
                "TEST_EMPTY": " , ",
                "TEST_INT_OK": "42",
                "TEST_INT_ZERO": "0",
                "TEST_INT_BAD": "abc",
            },
            clear=False,
        ):
            self.assertEqual(_get_env_list("TEST_HOSTS", ["fallback"]), ["127.0.0.1", "localhost"])
            self.assertEqual(_get_env_list("TEST_EMPTY", ["fallback"]), ["fallback"])
            self.assertEqual(_get_env_int("TEST_INT_OK", 20), 42)
            self.assertEqual(_get_env_int("TEST_INT_ZERO", 20), 0)
            self.assertEqual(_get_env_int("TEST_INT_BAD", 20), 20)


class SecurityHardeningTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.tmp_media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp_media, ignore_errors=True)
        self.group = StudyGroup.objects.create(name="М3О-236БВ-25")
        self.user = User.objects.create_user(username="sec_student", password="StrongPassword123!")
        StudentProfile.objects.create(user=self.user, group=self.group)
        self.subject = Subject.objects.create(author=self.user, name="Информационная безопасность")
        self.note = Note.objects.create(
            author=self.user,
            group=self.group,
            subject=self.subject,
            title="Тест безопасности",
            content="Контент",
        )

    def test_rejects_disallowed_file_extensions_and_enforces_total_upload_limit(self):
        client = Client()
        client.force_login(self.user)

        with override_settings(MEDIA_ROOT=self.tmp_media):
            for filename, mime in (
                ("evil.html", "text/html"),
                ("vector.svg", "image/svg+xml"),
                ("tool.exe", "application/octet-stream"),
                ("noext", "text/plain"),
            ):
                bad_file = SimpleUploadedFile(filename, b"<script>alert(1)</script>", content_type=mime)
                resp = client.post(
                    reverse("create_note", args=[self.subject.id]),
                    {"title": f"Заметка {filename}", "content": "Текст", "files": bad_file},
                )
                self.assertEqual(resp.status_code, 200)
                self.assertFalse(Note.objects.filter(title=f"Заметка {filename}").exists())

        with override_settings(MEDIA_ROOT=self.tmp_media, MAX_UPLOAD_FILE_SIZE_MB=20, MAX_UPLOAD_TOTAL_SIZE_MB=0):
            small_ok = SimpleUploadedFile("notes.txt", b"12345", content_type="text/plain")
            resp = client.post(
                reverse("create_note", args=[self.subject.id]),
                {"title": "Превышен суммарный лимит", "content": "Текст", "files": small_ok},
            )
            self.assertEqual(resp.status_code, 200)
            self.assertFalse(Note.objects.filter(title="Превышен суммарный лимит").exists())

    def test_download_headers_and_inline_policy_prevent_script_execution(self):
        client = Client()
        client.force_login(self.user)

        with override_settings(MEDIA_ROOT=self.tmp_media):
            svg_obj = NoteFile.objects.create(
                note=self.note,
                file=SimpleUploadedFile("legacy.svg", b"<svg onload='alert(1)'></svg>", content_type="image/svg+xml"),
            )
            txt_obj = NoteFile.objects.create(
                note=self.note,
                file=SimpleUploadedFile("readme.txt", b"hello", content_type="text/plain"),
            )
            png_obj = NoteFile.objects.create(
                note=self.note,
                file=SimpleUploadedFile("diagram.png", b"\x89PNG\r\n\x1a\n", content_type="image/png"),
            )
            pdf_obj = NoteFile.objects.create(
                note=self.note,
                file=SimpleUploadedFile("lecture.pdf", b"%PDF-1.4\n", content_type="application/pdf"),
            )

            for obj in (svg_obj, txt_obj):
                resp = client.get(reverse("download_note_file", args=[obj.id]))
                self.assertEqual(resp.status_code, 200)
                self.assertTrue(resp["Content-Disposition"].startswith("attachment;"))
                self.assertEqual(resp["X-Content-Type-Options"], "nosniff")
                self.assertEqual(resp["Content-Security-Policy"], "default-src 'none'; sandbox")
                self.assertEqual(resp["Cache-Control"], "private, no-store")
                resp.close()

            png_resp = client.get(reverse("download_note_file", args=[png_obj.id]))
            self.assertEqual(png_resp.status_code, 200)
            self.assertTrue(png_resp["Content-Disposition"].startswith("inline;"))
            self.assertEqual(png_resp["X-Content-Type-Options"], "nosniff")
            self.assertEqual(png_resp["Content-Security-Policy"], "default-src 'none'; sandbox")
            png_resp.close()

            pdf_resp = client.get(reverse("download_note_file", args=[pdf_obj.id]))
            self.assertEqual(pdf_resp.status_code, 200)
            self.assertTrue(pdf_resp["Content-Disposition"].startswith("inline;"))
            self.assertEqual(pdf_resp["X-Content-Type-Options"], "nosniff")
            self.assertEqual(pdf_resp["Content-Security-Policy"], "default-src 'none'; object-src 'self'")
            pdf_resp.close()

            pdf_dl = client.get(reverse("download_note_file", args=[pdf_obj.id]) + "?download=1")
            self.assertEqual(pdf_dl.status_code, 200)
            self.assertTrue(pdf_dl["Content-Disposition"].startswith("attachment;"))
            self.assertEqual(pdf_dl["Content-Security-Policy"], "default-src 'none'; sandbox")
            pdf_dl.close()

    def test_resolve_secret_key_blocks_insecure_or_short_in_production_and_parses_bool(self):
        for bad_key in ("", "short-key", "django-insecure-abc123456789012345678901234567890"):
            with patch.dict(os.environ, {"DJANGO_SECRET_KEY": bad_key}, clear=False):
                with self.assertRaises(ImproperlyConfigured):
                    resolve_secret_key(debug=False)

        strong_key = "s" * 50
        with patch.dict(os.environ, {"DJANGO_SECRET_KEY": strong_key}, clear=False):
            self.assertEqual(resolve_secret_key(debug=False), strong_key)

        with patch.dict(os.environ, {"B_TRUE": "yes", "B_FALSE": "off", "B_BAD": "maybe"}, clear=False):
            self.assertTrue(get_env_bool("B_TRUE", default=False))
            self.assertFalse(get_env_bool("B_FALSE", default=True))
            self.assertTrue(get_env_bool("B_BAD", default=True))

    @override_settings(LOGIN_RATE_LIMIT_ATTEMPTS=3, LOGIN_RATE_LIMIT_WINDOW_SECONDS=300)
    def test_login_rate_limiting_blocks_brute_force_with_429_and_resets_on_success(self):
        client = Client()
        login_url = reverse("login")

        for _ in range(3):
            resp = client.post(login_url, {"username": "sec_student", "password": "wrong"})
            self.assertEqual(resp.status_code, 200)

        with patch("django.contrib.auth.forms.authenticate", side_effect=AssertionError("Must not authenticate when blocked")):
            blocked = client.post(login_url, {"username": "sec_student", "password": "StrongPassword123!"})
        self.assertEqual(blocked.status_code, 429)
        self.assertIn("Retry-After", blocked)
        self.assertContains(blocked, "Слишком много неудачных попыток входа", status_code=429)

        cache.clear()
        for _ in range(2):
            self.assertEqual(client.post(login_url, {"username": "sec_student", "password": "wrong"}).status_code, 200)

        ok_resp = client.post(login_url, {"username": "sec_student", "password": "StrongPassword123!"})
        self.assertRedirects(ok_resp, reverse("home"))
        client.post(reverse("logout"))

        for _ in range(2):
            self.assertEqual(client.post(login_url, {"username": "sec_student", "password": "wrong"}).status_code, 200)

    @override_settings(REGISTER_RATE_LIMIT_ATTEMPTS=3, REGISTER_RATE_LIMIT_WINDOW_SECONDS=900)
    def test_register_rate_limiting_blocks_spam_with_429(self):
        client = Client()
        reg_url = reverse("register")

        for _ in range(3):
            resp = client.post(reg_url, {"username": ""})
            self.assertEqual(resp.status_code, 200)

        blocked = client.post(reg_url, {"username": ""})
        self.assertEqual(blocked.status_code, 429)
        self.assertIn("Retry-After", blocked)
        self.assertContains(blocked, "Слишком много попыток регистрации", status_code=429)

    def test_get_client_ip_respects_trust_proxy_headers_setting(self):
        rf = RequestFactory()
        req = rf.get("/", REMOTE_ADDR="10.0.0.5", HTTP_X_FORWARDED_FOR="203.0.113.9, 10.0.0.1")

        with override_settings(TRUST_PROXY_HEADERS=False):
            self.assertEqual(get_client_ip(req), "10.0.0.5")

        with override_settings(TRUST_PROXY_HEADERS=True):
            self.assertEqual(get_client_ip(req), "203.0.113.9")


class MarkedCreditAndExamsTests(TestCase):
    def setUp(self):
        cache.clear()
        self.group = StudyGroup.objects.create(name="М8О-201Б-23")
        self.user1 = User.objects.create_user(username="credit_u1", password="Password123!")
        self.user2 = User.objects.create_user(username="credit_u2", password="Password123!")
        StudentProfile.objects.create(user=self.user1, group=self.group)
        StudentProfile.objects.create(user=self.user2, group=self.group)

        self.today = timezone.localdate()
        self.lecture = Lesson(
            self.group.name,
            self.today,
            time(9, 0),
            time(10, 35),
            "Философия",
            ("ЛК",),
            ("Петров П.П.",),
            ("301",),
            (),
        )
        self.consult = Lesson(
            self.group.name,
            self.today + timedelta(days=1),
            time(12, 0),
            time(13, 30),
            "Консультационный курс",
            ("Консультация",),
            ("Иванов И.И.",),
            ("101",),
            (),
        )
        self.exam = Lesson(
            self.group.name,
            self.today + timedelta(days=3),
            time(10, 0),
            time(12, 0),
            "Физика",
            ("Экзамен",),
            ("Иванов И.И.",),
            ("202",),
            (),
        )
        self.sample_lessons = [self.lecture, self.consult, self.exam]

    def tearDown(self):
        cache.clear()

    def test_schedule_credit_toggle_personal_isolation_and_removal(self):
        c1 = Client()
        c2 = Client()
        c1.force_login(self.user1)
        c2.force_login(self.user2)

        lecture_key = build_lesson_key(self.lecture)
        exam_key = build_lesson_key(self.exam)

        with patch("core.services.mai_schedule.get_lessons", return_value=self.sample_lessons):
            sched_resp = c1.get(reverse("schedule"))
            self.assertContains(sched_resp, "Отметить как зачёт")
            self.assertContains(sched_resp, lecture_key)

            # Официальный экзамен нельзя пометить вручную как зачёт
            bad_resp = c1.post(
                reverse("toggle_credit"),
                {"lesson_key": exam_key, "week": "0"},
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            self.assertEqual(bad_resp.status_code, 400)
            self.assertFalse(MarkedCredit.objects.exists())

            # AJAX-переключение обычной пары в 1 клик
            ajax_on = c1.post(
                reverse("toggle_credit"),
                {"lesson_key": lecture_key, "week": "0"},
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            self.assertEqual(ajax_on.status_code, 200)
            self.assertTrue(ajax_on.json()["marked"])
            credit_id = ajax_on.json()["credit_id"]
            self.assertTrue(MarkedCredit.objects.filter(id=credit_id, user=self.user1).exists())

            # В расписании и экзаменах у user1 отметка видна, а у user2 — нет
            self.assertContains(c1.get(reverse("schedule")), "Зачёт ✓ · Снять")
            exams_u1 = c1.get(reverse("exams"))
            self.assertContains(exams_u1, "Философия")
            self.assertContains(exams_u1, "Отмечен вручную")
            self.assertContains(exams_u1, "Физика")
            self.assertNotContains(exams_u1, "Консультационный курс")

            exams_u2 = c2.get(reverse("exams"))
            self.assertNotContains(exams_u2, "Философия")
            self.assertContains(exams_u2, "Физика")

            # IDOR: user2 не может удалить отметку user1
            idor_resp = c2.post(reverse("remove_credit", args=[credit_id]))
            self.assertEqual(idor_resp.status_code, 404)
            self.assertTrue(MarkedCredit.objects.filter(id=credit_id).exists())

            # user1 может снять отметку прямо со страницы экзаменов
            del_resp = c1.post(reverse("remove_credit", args=[credit_id]))
            self.assertRedirects(del_resp, reverse("exams"))
            self.assertFalse(MarkedCredit.objects.filter(id=credit_id).exists())

            # Обычный form POST без AJAX редиректит обратно на ту же неделю
            form_on = c1.post(reverse("toggle_credit"), {"lesson_key": lecture_key, "week": "2"})
            self.assertRedirects(form_on, f"{reverse('schedule')}?week=2")
            form_off = c1.post(reverse("toggle_credit"), {"lesson_key": lecture_key, "week": "2"})
            self.assertRedirects(form_off, f"{reverse('schedule')}?week=2")
            self.assertFalse(MarkedCredit.objects.exists())

    def test_marked_credits_survive_mai_api_outage_and_filter_consultations(self):
        c1 = Client()
        c1.force_login(self.user1)

        MarkedCredit.objects.create(
            user=self.user1,
            group_name=self.group.name,
            lesson_key="manual_key_1",
            date=self.today + timedelta(days=5),
            start_time=time(10, 45),
            end_time=time(12, 20),
            subject="Базы данных",
        )

        # Консультации исключаются, но если пользователь сам отметил её как зачёт — попадает
        only_notifiable = get_user_assessments(
            self.user1,
            self.group.name,
            all_lessons=self.sample_lessons,
            only_notifiable=True,
        )
        subjects = [item.subject for item in only_notifiable]
        self.assertIn("Физика", subjects)
        self.assertIn("Базы данных", subjects)
        self.assertNotIn("Консультационный курс", subjects)

        # Если API МАИ недоступен — сохранённый вручную зачёт всё равно виден в «Экзаменах»
        cache.clear()
        with patch("core.services.mai_schedule.get_lessons", side_effect=OSError("timeout")):
            exams_resp = c1.get(reverse("exams"))
            self.assertEqual(exams_resp.status_code, 200)
            self.assertContains(exams_resp, "Базы данных")
            self.assertContains(exams_resp, "отмеченные вами зачёты сохранены")


@override_settings(
    TELEGRAM_BOT_TOKEN="123456:TEST_TOKEN",
    TELEGRAM_BOT_USERNAME="mai_hub_test_bot",
    TELEGRAM_REMINDER_HOUR=12,
    TELEGRAM_REMINDER_OFFSETS=(7, 3, 1),
)
class TelegramBotAndRemindersTests(TestCase):
    def setUp(self):
        cache.clear()
        self.group = StudyGroup.objects.create(name="М8О-201Б-23")
        self.user = User.objects.create_user(username="tg_student", password="Password123!")
        self.profile = StudentProfile.objects.create(user=self.user, group=self.group)

    def tearDown(self):
        cache.clear()

    def test_profile_deep_link_binding_and_bot_commands(self):
        client = Client()
        client.force_login(self.user)

        get_resp = client.get(reverse("profile"))
        self.assertEqual(get_resp.status_code, 200)
        self.profile.refresh_from_db()
        token1 = self.profile.telegram_link_token
        self.assertTrue(token1)
        self.assertContains(get_resp, f"https://t.me/mai_hub_test_bot?start={token1}")

        # Обновление токена заменяет старый
        client.post(reverse("profile"), {"action": "tg_refresh_link"})
        self.profile.refresh_from_db()
        token2 = self.profile.telegram_link_token
        self.assertNotEqual(token1, token2)

        # Истёкший токен отклоняется
        self.profile.telegram_link_token_expires_at = timezone.now() - timedelta(minutes=1)
        self.profile.save(update_fields=["telegram_link_token_expires_at"])
        _, expired_status = bind_chat_by_token(token2, chat_id=555001, tg_username="tg_user")
        self.assertEqual(expired_status, "expired")

        # Действующий токен привязывается через /start <token>
        valid_token = ensure_link_token(self.profile, force_new=True)
        sent_messages = []

        def fake_request(method, payload=None, *, timeout=15):
            if method == "sendMessage":
                sent_messages.append(payload)
                return {"message_id": len(sent_messages)}
            return []

        with patch("core.services.telegram_bot.telegram_request", side_effect=fake_request):
            reply = handle_update({
                "update_id": 1,
                "message": {
                    "chat": {"id": 777123},
                    "from": {"username": "mai_coder"},
                    "text": f"/start {valid_token}",
                },
            })
            self.assertIn("успешно привязан", reply)

            self.profile.refresh_from_db()
            self.assertEqual(self.profile.telegram_chat_id, 777123)
            self.assertEqual(self.profile.telegram_username, "mai_coder")
            self.assertEqual(self.profile.telegram_link_token, "")

            # Повторно тот же одноразовый токен не работает
            reuse_reply = handle_update({
                "update_id": 2,
                "message": {"chat": {"id": 777123}, "text": f"/start {valid_token}"},
            })
            self.assertIn("Недействительная", reuse_reply)

            # Страница профиля показывает подключённый аккаунт, switch и действия
            linked_page = client.get(reverse("profile"))
            self.assertContains(linked_page, "@mai_coder")
            self.assertContains(linked_page, 'type="checkbox"')
            self.assertContains(linked_page, "switch")

            # Переключение уведомлений через UI профиля и тестовое сообщение
            client.post(reverse("profile"), {"action": "tg_toggle_notifications"})
            self.profile.refresh_from_db()
            self.assertFalse(self.profile.telegram_notifications_enabled)

            client.post(
                reverse("profile"),
                {"action": "tg_toggle_notifications", "telegram_notifications_enabled": "on"},
            )
            self.profile.refresh_from_db()
            self.assertTrue(self.profile.telegram_notifications_enabled)

            client.post(reverse("profile"), {"action": "tg_test"})
            self.assertTrue(any("Тестовое уведомление" in m["text"] for m in sent_messages))

            # /stop и /start команды бота
            stop_reply = handle_update({
                "update_id": 3,
                "message": {"chat": {"id": 777123}, "text": "/stop"},
            })
            self.assertIn("на паузу", stop_reply)
            self.profile.refresh_from_db()
            self.assertFalse(self.profile.telegram_notifications_enabled)

            start_reply = handle_update({
                "update_id": 4,
                "message": {"chat": {"id": 777123}, "text": "/start"},
            })
            self.assertIn("включены", start_reply)
            self.profile.refresh_from_db()
            self.assertTrue(self.profile.telegram_notifications_enabled)

            # /exams в боте показывает официальный экзамен и ручной зачёт, без консультаций
            msk_today = timezone.localdate()
            lessons = [
                Lesson(self.group.name, msk_today + timedelta(days=3), time(10, 0), time(12, 0), "Матанализ", ("Экзамен",), (), ("404",), ()),
                Lesson(self.group.name, msk_today + timedelta(days=1), time(14, 0), time(15, 30), "Консультация матан", ("Консультация",), (), (), ()),
            ]
            MarkedCredit.objects.create(
                user=self.user,
                group_name=self.group.name,
                lesson_key="k_credit_cmd",
                date=msk_today + timedelta(days=7),
                start_time=time(9, 0),
                end_time=time(10, 35),
                subject="Физкультура",
            )
            with patch("core.services.mai_schedule.get_lessons", return_value=lessons):
                exams_reply = handle_update({
                    "update_id": 5,
                    "message": {"chat": {"id": 777123}, "text": "/exams"},
                })
                self.assertIn("Матанализ", exams_reply)
                self.assertIn("Физкультура", exams_reply)
                self.assertNotIn("Консультация матан", exams_reply)

        # Отвязка в профиле
        client.post(reverse("profile"), {"action": "tg_unlink"})
        self.profile.refresh_from_db()
        self.assertIsNone(self.profile.telegram_chat_id)
        self.assertEqual(self.profile.telegram_username, "")

    def test_send_due_reminders_schedule_offsets_and_dedup(self):
        self.profile.telegram_chat_id = 888999
        self.profile.telegram_notifications_enabled = True
        self.profile.save()

        msk = ZoneInfo("Europe/Moscow")
        morning = datetime(2026, 6, 1, 11, 30, tzinfo=msk)
        noon = datetime(2026, 6, 1, 12, 5, tzinfo=msk)
        base_date = noon.date()

        lessons = [
            Lesson(self.group.name, base_date + timedelta(days=7), time(10, 0), time(12, 0), "Алгебра", ("Экзамен",), (), ("201",), ()),
            Lesson(self.group.name, base_date + timedelta(days=5), time(10, 0), time(12, 0), "Физика", ("Экзамен",), (), ("202",), ()),
            Lesson(self.group.name, base_date + timedelta(days=1), time(11, 0), time(12, 30), "Консультация", ("Консультация",), (), (), ()),
            Lesson(self.group.name, base_date + timedelta(days=1), time(13, 0), time(14, 30), "История", ("Зачёт",), (), ("105",), ()),
        ]
        MarkedCredit.objects.create(
            user=self.user,
            group_name=self.group.name,
            lesson_key="credit_3days",
            date=base_date + timedelta(days=3),
            start_time=time(14, 30),
            end_time=time(16, 0),
            subject="Сети ЭВМ",
        )

        sent_texts = []

        def fake_send(chat_id, text):
            sent_texts.append((chat_id, text))
            return {"message_id": len(sent_texts)}

        with (
            patch("core.services.mai_schedule.get_lessons", return_value=lessons),
            patch("core.services.telegram_bot.send_telegram_message", side_effect=fake_send),
        ):
            # До 12:00 МСК без ignore_time уведомления не уходят
            early = send_due_reminders(now=morning)
            self.assertEqual(early["skipped_before_hour"], 1)
            self.assertEqual(early["sent"], 0)
            self.assertEqual(len(sent_texts), 0)

            # После 12:00 МСК отправляются строго события за 7, 3 и 1 день (без 5 дней и без Консультации)
            first_run = send_due_reminders(now=noon)
            self.assertEqual(first_run["sent"], 3)
            self.assertEqual(len(sent_texts), 3)
            joined = "\n".join(text for _, text in sent_texts)
            self.assertIn("Алгебра", joined)
            self.assertIn("Сети ЭВМ", joined)
            self.assertIn("История", joined)
            self.assertNotIn("Физика", joined)
            self.assertNotIn("Консультация", joined)
            self.assertEqual(TelegramNotificationLog.objects.count(), 3)

            # Повторный запуск в тот же день не шлёт дубликаты
            second_run = send_due_reminders(now=noon + timedelta(minutes=10))
            self.assertEqual(second_run["sent"], 0)
            self.assertEqual(second_run["skipped_already_sent"], 3)
            self.assertEqual(len(sent_texts), 3)

        # Отметка зачёта на завтра через schedule/toggle-credit после 12:00 МСК сразу досылает напоминание
        client = Client()
        client.force_login(self.user)
        late_noon = timezone.localtime().replace(hour=13, minute=0, second=0, microsecond=0)
        morning_same_day = timezone.localtime().replace(hour=10, minute=0, second=0, microsecond=0)
        tomorrow_lesson = Lesson(
            self.group.name,
            late_noon.date() + timedelta(days=1),
            time(16, 30),
            time(18, 0),
            "Защита информации",
            ("ПЗ",),
            (),
            ("Б-507",),
            (),
        )
        from core.services.assessments import build_lesson_key
        lesson_key = build_lesson_key(tomorrow_lesson)

        catchup_texts = []
        with (
            patch("core.views.get_cached_lessons", return_value=([tomorrow_lesson], None)),
            patch("core.services.telegram_bot.timezone.localtime", return_value=morning_same_day),
            patch("core.services.telegram_bot.send_telegram_message", side_effect=lambda cid, txt: catchup_texts.append((cid, txt)) or {"message_id": 10}),
        ):
            r_morning = client.post(
                reverse("toggle_credit"),
                {"lesson_key": lesson_key},
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            self.assertEqual(r_morning.status_code, 200)
            self.assertFalse(r_morning.json()["reminder_sent"])
            self.assertEqual(len(catchup_texts), 0)

        # Снимаем и ставим после 12:00 МСК — уведомление приходит сразу и повтор не дублируется
        client.post(reverse("toggle_credit"), {"lesson_key": lesson_key}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        with (
            patch("core.views.get_cached_lessons", return_value=([tomorrow_lesson], None)),
            patch("core.services.telegram_bot.timezone.localtime", return_value=late_noon),
            patch("core.services.telegram_bot.send_telegram_message", side_effect=lambda cid, txt: catchup_texts.append((cid, txt)) or {"message_id": 11}),
        ):
            r_evening = client.post(
                reverse("toggle_credit"),
                {"lesson_key": lesson_key},
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            self.assertEqual(r_evening.status_code, 200)
            payload = r_evening.json()
            self.assertTrue(payload["marked"])
            self.assertTrue(payload["reminder_sent"])
            self.assertEqual(len(catchup_texts), 1)
            self.assertIn("Защита информации", catchup_texts[0][1])

            # Обычный cron позже в тот же день не дублирует уже отправленное напоминание
            with patch("core.services.mai_schedule.get_lessons", return_value=[tomorrow_lesson]):
                after_cron = send_due_reminders(now=late_noon + timedelta(minutes=30))
                self.assertEqual(after_cron["sent"], 0)
                self.assertGreaterEqual(after_cron["skipped_already_sent"], 1)

        # Management-команда send_exam_reminders --ignore-time работает без ошибок
        out = StringIO()
        with (
            patch("core.services.mai_schedule.get_lessons", return_value=lessons),
            patch("core.services.telegram_bot.send_telegram_message", return_value={"message_id": 1}),
        ):
            call_command("send_exam_reminders", "--ignore-time", stdout=out)
        self.assertIn("Готово:", out.getvalue())

        # Management-команда run_telegram_bot отрабатывает max_iterations=1 без падений
        bot_out = StringIO()
        with (
            patch("core.services.telegram_bot.telegram_request", return_value=[]),
            patch("core.services.mai_schedule.get_lessons", return_value=[]),
        ):
            call_command(
                "run_telegram_bot",
                "--poll-timeout=1",
                "--check-interval=60",
                "--max-iterations=1",
                stdout=bot_out,
            )
        self.assertIn("@mai_hub_test_bot", bot_out.getvalue())


@override_settings(
    STORAGES={
        "default": {"BACKEND": "core.storage.DatabaseStorage"},
        "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
    }
)
class RenderDeploymentAndDbStorageTests(TestCase):
    def setUp(self):
        cache.clear()
        self.group = StudyGroup.objects.create(name="М8О-201Б-23")
        self.user = User.objects.create_user(username="render_user", password="Password123!")
        self.profile = StudentProfile.objects.create(user=self.user, group=self.group)
        self.subject = Subject.objects.create(author=self.user, name="Операционные системы")

    def tearDown(self):
        cache.clear()

    def test_database_storage_upload_download_security_and_cleanup(self):
        client = Client()
        client.force_login(self.user)

        pdf_bytes = b"%PDF-1.4\n%test-db-content\n"
        uploaded = SimpleUploadedFile("lab1.pdf", pdf_bytes, content_type="application/pdf")

        resp = client.post(
            reverse("create_note", args=[self.subject.id]),
            {"title": "Конспект ОС", "content": "Текст", "files": uploaded},
        )
        self.assertRedirects(resp, reverse("subject_detail", args=[self.subject.id]))

        note_file = NoteFile.objects.get()
        self.assertEqual(StoredFile.objects.count(), 1)
        stored = StoredFile.objects.get(name=note_file.file.name)
        self.assertEqual(bytes(stored.content), pdf_bytes)
        self.assertEqual(stored.size, len(pdf_bytes))

        dl = client.get(reverse("download_note_file", args=[note_file.id]))
        self.assertEqual(dl.status_code, 200)
        self.assertEqual(b"".join(dl.streaming_content), pdf_bytes)
        self.assertEqual(dl["X-Content-Type-Options"], "nosniff")
        dl.close()

        # Защита от path traversal в DatabaseStorage
        storage = DatabaseStorage()
        with self.assertRaises(ValueError):
            storage.exists("../etc/passwd")
        with self.assertRaises(FileNotFoundError):
            storage.open("missing/file.txt")

        # Удаление заметки удаляет и запись в StoredFile
        del_resp = client.post(reverse("delete_note", args=[note_file.note_id]))
        self.assertRedirects(del_resp, reverse("subject_detail", args=[self.subject.id]))
        self.assertEqual(StoredFile.objects.count(), 0)

    def test_healthz_and_load_mai_groups_if_empty(self):
        client = Client()
        resp = client.get(reverse("healthz"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.content, b"ok")

        with patch("core.management.commands.load_mai_groups.fetch_mai_groups", side_effect=AssertionError("Should skip")):
            out = StringIO()
            call_command("load_mai_groups", "--if-empty", stdout=out)
            self.assertIn("уже заполнена", out.getvalue())

    @override_settings(
        TELEGRAM_BOT_TOKEN="123456:TEST_TOKEN",
        TELEGRAM_BOT_USERNAME="mai_hub_test_bot",
        TELEGRAM_WEBHOOK_SECRET="wh_secret_abc",
        TELEGRAM_CRON_SECRET="cron_secret_xyz",
    )
    def test_telegram_webhook_cron_and_setup_command(self):
        client = Client()

        # Webhook отклоняет неверный или отсутствующий секрет
        bad_wh = client.post(
            reverse("telegram_webhook"),
            data=json.dumps({"update_id": 1}),
            content_type="application/json",
        )
        self.assertEqual(bad_wh.status_code, 403)

        bad_json = client.post(
            reverse("telegram_webhook"),
            data="{broken",
            content_type="application/json",
            HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN="wh_secret_abc",
        )
        self.assertEqual(bad_json.status_code, 400)

        token = ensure_link_token(self.profile, force_new=True)
        with patch("core.services.telegram_bot.telegram_request", return_value={"message_id": 1}):
            ok_wh = client.post(
                reverse("telegram_webhook"),
                data=json.dumps({
                    "update_id": 10,
                    "message": {
                        "chat": {"id": 445566},
                        "from": {"username": "render_tg"},
                        "text": f"/start {token}",
                    },
                }),
                content_type="application/json",
                HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN=get_webhook_secret(),
            )
            self.assertEqual(ok_wh.status_code, 200)
            self.assertTrue(ok_wh.json()["ok"])

        self.profile.refresh_from_db()
        self.assertEqual(self.profile.telegram_chat_id, 445566)
        self.assertEqual(self.profile.telegram_username, "render_tg")

        # Cron endpoint защищён секретом
        self.assertEqual(client.get(reverse("telegram_cron_reminders")).status_code, 403)
        self.assertEqual(
            client.get(reverse("telegram_cron_reminders"), HTTP_X_CRON_SECRET="wrong").status_code,
            403,
        )

        tomorrow = timezone.localdate() + timedelta(days=1)
        lessons = [
            Lesson(self.group.name, tomorrow, time(9, 0), time(11, 0), "Операционные системы", ("Экзамен",), (), (), ()),
        ]
        with (
            patch("core.services.mai_schedule.get_lessons", return_value=lessons),
            patch("core.services.telegram_bot.send_telegram_message", return_value={"message_id": 2}),
        ):
            cron_resp = client.post(
                reverse("telegram_cron_reminders") + "?ignore_time=1",
                HTTP_AUTHORIZATION="Bearer cron_secret_xyz",
            )
            self.assertEqual(cron_resp.status_code, 200)
            self.assertEqual(cron_resp.json()["sent"], 1)

        # Команда configure_telegram_webhook вызывает setWebhook с правильным URL и секретом
        calls = []

        def fake_tg_req(method, payload=None, *, timeout=15):
            calls.append((method, payload))
            return True

        out = StringIO()
        with patch("core.services.telegram_bot.telegram_request", side_effect=fake_tg_req):
            call_command("configure_telegram_webhook", "--url=https://mai-hub.onrender.com", stdout=out)

        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "setWebhook")
        self.assertEqual(calls[0][1]["url"], "https://mai-hub.onrender.com/telegram/webhook/")
        self.assertEqual(calls[0][1]["secret_token"], "wh_secret_abc")
        self.assertIn("https://mai-hub.onrender.com/telegram/webhook/", out.getvalue())

        # Значения со спецсимволами (например base64 из Render generateValue) нормализуются в [0-9a-f]
        with override_settings(TELEGRAM_WEBHOOK_SECRET="abc+def/ghi=="):
            normalized = get_webhook_secret()
            self.assertRegex(normalized, r"^[A-Za-z0-9_-]{1,256}$")
            self.assertNotEqual(normalized, "abc+def/ghi==")
