# Web-интерфейс AMORAG: самодостаточный контейнер (OSS-запуск: docker compose up -d)
# python:3.11-slim (linux/arm64), зафиксирован по digest
FROM python@sha256:8f867a1f16776618234a2d0ef41fbb991d0bd0b142c8a95bc37456d8e47104cf

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src

RUN pip install --no-cache-dir ".[web,tg]"

# Рантайм импортирует исходники из /app/src (свежие при каждой сборке),
# а не pip-копию в site-packages — иначе статика рассинхронизируется
ENV PYTHONPATH=/app/src \
    AMORAG_WEB_HOST=0.0.0.0 \
    AMORAG_WEB_PORT=8088

EXPOSE 8088

CMD ["amorag-web"]
