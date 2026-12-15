release: python manage.py migrate
web: DATABASE_POOL_MAX_SIZE=${WEB_DATABASE_POOL_MAX_SIZE:-4} gunicorn ridehub.asgi:application -k uvicorn_worker.UvicornWorker
worker: celery -A ridehub worker -B -S django_celery_beat.schedulers:DatabaseScheduler --concurrency=2 -l INFO
