FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --upgrade pip && pip install -r /app/requirements.txt

COPY app /app/app
COPY tests /app/tests

# Tidak ada EXPOSE ke publik di host; hanya komunikasi internal antar-kontainer
EXPOSE 8000

# Wajib --workers 1 agar graf NetworkX & APScheduler di memori tetap tunggal dan konsisten
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers"]
