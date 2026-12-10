"""Загрузчик .env и проверка конфигурационных переменных на стандартной библиотеке."""
import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

INSECURE_SECRET_PREFIX = 'django-insecure-'
DEFAULT_DEV_SECRET_KEY = 'django-insecure-^=kdxd)$+4#6ilbkai^4#6h(h_1kz5%p^sqpkfowuc!=t!zbtn'


def _strip_matching_quotes(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
        return value[1:-1]
    return value


def load_env(env_path: Path) -> None:
    """Загрузить пары KEY=VALUE из .env в os.environ без перезаписи системных переменных."""
    if not env_path.is_file():
        return

    for raw_line in env_path.read_text(encoding='utf-8').splitlines():
        line = raw_line.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('export '):
            line = line[len('export '):].lstrip()
        if '=' not in line:
            continue

        key, value = line.split('=', 1)
        key = key.strip()
        if not key:
            continue
        # Не отрезаем '#' внутри значения, чтобы не ломать секретные ключи с символом '#'.
        os.environ.setdefault(key, _strip_matching_quotes(value.strip()))


def get_env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    val = raw.strip().lower()
    if val in ('1', 'true', 'yes', 'on'):
        return True
    if val in ('0', 'false', 'no', 'off'):
        return False
    return default


def get_env_list(name: str, default: list[str]) -> list[str]:
    raw = os.environ.get(name)
    if raw is None:
        return default
    items = [item.strip() for item in raw.split(',') if item.strip()]
    return items or default


def get_env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, '').strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def resolve_secret_key(*, debug: bool) -> str:
    """Вернуть SECRET_KEY; в продакшене (debug=False) запретить пустой или insecure-ключ."""
    raw = (os.environ.get('DJANGO_SECRET_KEY') or '').strip()
    if debug:
        return raw or DEFAULT_DEV_SECRET_KEY

    if not raw or raw.startswith(INSECURE_SECRET_PREFIX) or len(raw) < 32:
        raise ImproperlyConfigured(
            "При DJANGO_DEBUG=False задайте надёжный DJANGO_SECRET_KEY "
            "(от 32 символов, без префикса 'django-insecure-')."
        )
    return raw
