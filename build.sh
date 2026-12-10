#!/usr/bin/env bash
set -o errexit

pip install -r requirements.txt
python manage.py collectstatic --noinput

if [ -n "${DATABASE_URL:-}" ]; then
    python manage.py migrate --noinput
    python manage.py load_mai_groups --if-empty || echo "[WARN] Не удалось загрузить группы МАИ на этапе сборки"
fi
