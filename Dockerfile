# The daily job (no GUI) as a container image.
#   docker build -t porssisahko-apuri .
#   docker run --rm -e PORSSI_SMTP_HOST=... porssisahko-apuri --prices
# Easiest is docker compose, see docker-compose.yml and docs/PILVI.md.

FROM python:3.13-slim

WORKDIR /app

# Dependencies first: this layer is cached until requirements.txt changes.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY *.py ./

# Don't run as root inside the container.
RUN useradd --create-home app && mkdir /data && chown app /data
USER app

ENV PORSSI_DATA_DIR=/data \
    PYTHONUNBUFFERED=1

ENTRYPOINT ["python", "main.py"]
CMD ["--send-now"]
