# LINE Bot（src/line_bot.py）— Google Cloud Run
# 建置與部署：gcloud run deploy st-analysis-line-bot --source . --region asia-east1
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1

# 只安裝主要依賴：不含 pytest（dev）與 Playwright（social，圖卡在本機產生）
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-default-groups --no-install-project

COPY src ./src
COPY config ./config

RUN useradd --create-home --uid 10001 app
USER app

ENV PATH="/app/.venv/bin:$PATH" \
    PORT=8080
# Cloud Run 以 PORT 環境變數指定埠號
CMD ["sh", "-c", "exec uvicorn src.line_bot:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*'"]
