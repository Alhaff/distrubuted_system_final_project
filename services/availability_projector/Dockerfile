# Контекст збірки: корінь репозиторію (deploy/roles/events.yml), бо потрібен common/booking_pb2.py
# для подій у Protobuf. Що потрапляє в контекст, задає .dockerignore у корені.
FROM docker.io/library/python:3.14-slim
WORKDIR /srv
COPY services/availability_projector/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY common ./common
COPY services/availability_projector/app ./app
ENV PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log"]
