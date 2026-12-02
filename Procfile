web: cd backend && gunicorn config.wsgi:application --bind 0.0.0.0:$PORT --access-logfile - --error-logfile -
worker: cd backend && python manage.py run_news_scheduler
