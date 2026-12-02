# Контекст збірки: корінь репозиторію (deploy/roles/edge.yml), бо потрібен common/ зі згенерованим
# booking_pb2.py (у git, make proto). Що потрапляє в контекст, задає .dockerignore у корені.
FROM docker.io/library/python:3.14-slim
WORKDIR /srv
COPY services/booking_api/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY common ./common
COPY services/booking_api/app ./app
ENV PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log"]
