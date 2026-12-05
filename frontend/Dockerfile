# syntax=docker/dockerfile:1.7
# AgentOps dashboard: build with Node, serve with unprivileged nginx. Build context: ./frontend
FROM node:26-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-audit --no-fund
COPY . .
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.29-alpine AS runtime
# Rendered to /etc/nginx/conf.d/default.conf at start (see the template). Kubernetes sets the FQDN, because
# nginx's resolver does not use DNS search domains.
COPY nginx/default.conf.template /etc/nginx/templates/default.conf.template
ENV NGINX_ENTRYPOINT_LOCAL_RESOLVERS=1 GATEWAY_UPSTREAM=api-gateway:8000
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
    CMD wget -q -O /dev/null http://127.0.0.1:8080/healthz || exit 1
