FROM node:22-alpine AS build

WORKDIR /app
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci
COPY apps/web/ ./
RUN npm run build

FROM nginx:stable-alpine

ENV PORT=8080 \
    NGINX_ENVSUBST_FILTER="^(API_UPSTREAM|PORT)$"

COPY apps/web/nginx.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /app/dist /usr/share/nginx/html

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s \
  CMD-SHELL wget -q -O /dev/null "http://127.0.0.1:${PORT}/healthz" || exit 1
