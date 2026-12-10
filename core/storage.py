"""Django File Storage в таблице PostgreSQL/SQLite (для платформ без постоянного диска)."""

import posixpath

from django.core.files.base import ContentFile
from django.core.files.storage import Storage
from django.db import transaction
from django.utils.deconstruct import deconstructible

from core.models import StoredFile


@deconstructible
class DatabaseStorage(Storage):
    """Хранит загруженные медиа-файлы в таблице StoredFile вместо локального диска."""

    @staticmethod
    def _normalize_name(name: str) -> str:
        raw = (name or "").replace("\\", "/").lstrip("/")
        normalized = posixpath.normpath(raw)
        if normalized in ("", ".") or normalized.startswith("../") or normalized == "..":
            raise ValueError(f"Некорректный путь файла: {name!r}")
        return normalized.lstrip("/")

    def _open(self, name, mode="rb"):
        clean_name = self._normalize_name(name)
        record = StoredFile.objects.filter(name=clean_name).only("content").first()
        if record is None:
            raise FileNotFoundError(f"Файл {clean_name} не найден в базе данных.")
        return ContentFile(bytes(record.content), name=clean_name)

    def _save(self, name, content):
        clean_name = self._normalize_name(name)
        if hasattr(content, "seek"):
            try:
                content.seek(0)
            except OSError:
                pass
        data = content.read()
        if isinstance(data, str):
            data = data.encode("utf-8")
        elif isinstance(data, memoryview):
            data = data.tobytes()

        with transaction.atomic():
            StoredFile.objects.update_or_create(
                name=clean_name,
                defaults={
                    "content": data,
                    "size": len(data),
                },
            )
        return clean_name

    def delete(self, name):
        if not name:
            return
        clean_name = self._normalize_name(name)
        StoredFile.objects.filter(name=clean_name).delete()

    def exists(self, name):
        if not name:
            return False
        clean_name = self._normalize_name(name)
        return StoredFile.objects.filter(name=clean_name).exists()

    def size(self, name):
        clean_name = self._normalize_name(name)
        file_size = (
            StoredFile.objects
            .filter(name=clean_name)
            .values_list("size", flat=True)
            .first()
        )
        if file_size is None:
            raise FileNotFoundError(f"Файл {clean_name} не найден в базе данных.")
        return int(file_size)

    def url(self, name):
        raise NotImplementedError("Прямые URL хранилища не используются: отдача идёт через download_note_file.")
