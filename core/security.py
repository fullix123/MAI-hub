"""Серверные механизмы безопасности: ограничение частоты запросов и контроль вложений."""
import hashlib
import time
from pathlib import Path

from django.conf import settings
from django.core.cache import cache


def _cache_key(scope: str, identifier: str) -> str:
    digest = hashlib.sha256(f"{scope}:{identifier}".encode("utf-8")).hexdigest()
    return f"ratelimit:{scope}:{digest}"


def get_client_ip(request) -> str:
    """Определить IP клиента, доверяя proxy-заголовкам только при включённом TRUST_PROXY_HEADERS."""
    if getattr(settings, "TRUST_PROXY_HEADERS", False):
        cf_ip = (request.META.get("HTTP_CF_CONNECTING_IP") or "").strip()
        if cf_ip:
            return cf_ip
        forwarded = (request.META.get("HTTP_X_FORWARDED_FOR") or "").strip()
        if forwarded:
            first_ip = forwarded.split(",", 1)[0].strip()
            if first_ip:
                return first_ip
    return (request.META.get("REMOTE_ADDR") or "unknown").strip() or "unknown"


def is_rate_limited(scope: str, identifier: str, limit: int, window_seconds: int) -> tuple[bool, int]:
    """Проверить, превышен ли лимит попыток в скользящем окне. Возвращает (blocked, retry_after_sec)."""
    if limit <= 0 or window_seconds <= 0:
        return False, 0

    now = time.monotonic()
    key = _cache_key(scope, identifier)
    timestamps = cache.get(key, [])
    recent = [ts for ts in timestamps if 0 <= now - ts < window_seconds]
    if len(recent) >= limit:
        retry_after = max(1, int(window_seconds - (now - recent[0])) + 1)
        return True, retry_after
    return False, 0


def record_rate_limit_hit(scope: str, identifier: str, window_seconds: int) -> None:
    """Зафиксировать попытку в скользящем окне кэша."""
    if window_seconds <= 0:
        return

    now = time.monotonic()
    key = _cache_key(scope, identifier)
    timestamps = cache.get(key, [])
    recent = [ts for ts in timestamps if 0 <= now - ts < window_seconds]
    recent.append(now)
    cache.set(key, recent, timeout=window_seconds)


def clear_rate_limit(scope: str, identifier: str) -> None:
    """Сбросить счётчик попыток (например, после успешного входа)."""
    cache.delete(_cache_key(scope, identifier))


def validate_uploaded_files(files) -> list[str]:
    """Проверить расширения, размер каждого файла и суммарный объём запроса."""
    max_mb = getattr(settings, "MAX_UPLOAD_FILE_SIZE_MB", 20)
    max_total_mb = getattr(settings, "MAX_UPLOAD_TOTAL_SIZE_MB", 50)
    allowed_exts = getattr(settings, "ALLOWED_UPLOAD_EXTENSIONS", frozenset())

    max_bytes = max_mb * 1024 * 1024
    max_total_bytes = max_total_mb * 1024 * 1024

    errors = []
    total_bytes = 0
    for uploaded in files:
        ext = Path(uploaded.name).suffix.lower()
        if allowed_exts and (not ext or ext not in allowed_exts):
            errors.append(
                f"Недопустимый формат файла «{uploaded.name}». "
                "Загрузка веб-скриптов, SVG/HTML и исполняемых файлов запрещена."
            )
        if uploaded.size > max_bytes:
            errors.append(f"Файл «{uploaded.name}» превышает максимальный размер {max_mb} МБ.")
        total_bytes += max(0, uploaded.size)

    if total_bytes > max_total_bytes:
        total_mb = total_bytes / (1024 * 1024)
        errors.append(
            f"Суммарный размер загружаемых файлов ({total_mb:.1f} МБ) "
            f"превышает лимит {max_total_mb} МБ за один запрос."
        )
    return errors


def is_inline_safe_extension(filename: str) -> bool:
    """Разрешать inline-просмотр в браузере только для безопасных изображений и PDF."""
    ext = Path(filename).suffix.lower()
    inline_exts = getattr(settings, "INLINE_VIEWABLE_EXTENSIONS", frozenset())
    return ext in inline_exts


def apply_download_security_headers(response, filename: str, *, as_attachment: bool):
    """Добавить защитные заголовки при выдаче прикреплённого файла."""
    ext = Path(filename).suffix.lower()
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    if not as_attachment and ext == ".pdf":
        response["Content-Security-Policy"] = "default-src 'none'; object-src 'self'"
    else:
        response["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return response
