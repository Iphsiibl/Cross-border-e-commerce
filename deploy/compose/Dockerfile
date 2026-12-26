# 本机平台镜像。Vue 3 与 Element Plus 分开开发，构建后与 Django 同源部署。
#
# 构建上下文是仓库根目录：docker compose -p m1-t601 -f deploy/compose/compose.yaml build app

# ---- 阶段一：构建前端 ----
FROM node:22-alpine AS web
WORKDIR /build/web
COPY apps/platform/web/package.json apps/platform/web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY apps/platform/web/index.html apps/platform/web/vite.config.js ./
COPY apps/platform/web/src/ ./src/
RUN npm run build

# ---- 阶段二：运行时 ----
FROM python:3.13-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY apps/platform/requirements.txt apps/platform/requirements.lock.txt ./
RUN pip install --no-cache-dir -r requirements.lock.txt
COPY apps/platform/manage.py apps/platform/entrypoint.py ./
COPY apps/platform/config/ ./config/
COPY apps/platform/accounts/ ./accounts/
COPY apps/platform/audit/ ./audit/
COPY apps/platform/workspaces/ ./workspaces/
COPY apps/platform/workbench/ ./workbench/
COPY apps/platform/records/ ./records/
COPY apps/platform/backup/ ./backup/
COPY apps/platform/maintenance/ ./maintenance/
COPY apps/platform/observability/ ./observability/
COPY apps/platform/imports/ ./imports/
COPY apps/platform/erp_client.py ./
COPY apps/platform/syncjobs/ ./syncjobs/
COPY apps/platform/periods/ ./periods/
COPY apps/platform/domains/ ./domains/
COPY apps/platform/sourcing/ ./sourcing/
COPY apps/platform/market/ ./market/
COPY apps/platform/campaigns/ ./campaigns/
COPY apps/platform/care/ ./care/
COPY src/service/ ./src/service/
COPY src/research/ ./src/research/
COPY src/ads/ ./src/ads/
COPY src/supply/ ./src/supply/
COPY src/access/ ./src/access/
COPY src/finance/ ./src/finance/
COPY --from=web /build/web/dist/ ./web/dist/
RUN useradd --create-home --uid 10001 platform && chown -R platform:platform /app \
    && install -d -m 0700 -o platform -g platform /var/lib/platform-backups /var/lib/platform-traces
USER platform
EXPOSE 8000
CMD ["python", "entrypoint.py"]
