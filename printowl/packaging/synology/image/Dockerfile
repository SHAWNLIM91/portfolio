FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY printowl-0.1.10-py3-none-any.whl /tmp/
RUN python -m pip install --no-cache-dir --no-index --no-deps /tmp/printowl-0.1.10-py3-none-any.whl

ENTRYPOINT ["printowl", "serve"]
