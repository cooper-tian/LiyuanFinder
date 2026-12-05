FROM node:22-bookworm-slim AS frontend
WORKDIR /src
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim-bookworm AS app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 MPLCONFIGDIR=/app/.cache/matplotlib
WORKDIR /app
RUN groupadd --gid 10001 finder && useradd --uid 10001 --gid 10001 --no-create-home finder
COPY backend/requirements-api.txt /tmp/requirements-api.txt
RUN pip install --no-cache-dir -r /tmp/requirements-api.txt
COPY --chown=10001:10001 backend/ backend/
COPY --chown=10001:10001 scripts/ scripts/
COPY --chown=10001:10001 knowledge/ knowledge/
RUN mkdir -p data images .cache reports && chown 10001:10001 data images .cache reports
COPY --chown=10001:10001 reports/experiment_results.json reports/
COPY --from=frontend /src/dist/ frontend/dist/
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8000/api/health',timeout=4).close()"]
CMD ["python","-m","uvicorn","backend.main:app","--host","0.0.0.0","--port","8000","--no-proxy-headers","--no-access-log"]
