# syntax=docker/dockerfile:1
#
# The operations dashboard: a static React build served by unprivileged nginx,
# which also proxies the API gateway (HTTP and the live WebSocket) so the
# browser talks to one origin and needs no CORS.
#
# Build (from this directory):
#   docker build -t dfps/dashboard .
#
# Behind a TLS-intercepting corporate proxy, pass its CA bundle as a BuildKit
# secret (it is never written into an image layer):
#   docker build --secret id=extra_ca,src=/path/to/ca-bundle.pem ...

FROM node:22-alpine AS build
WORKDIR /app

# Dependencies first: this layer is reused until the lockfile changes.
COPY package.json package-lock.json ./
RUN --mount=type=secret,id=extra_ca \
    --mount=type=cache,target=/root/.npm \
    if [ -s /run/secrets/extra_ca ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/extra_ca; fi; \
    PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm ci --no-audit --no-fund

COPY index.html tsconfig.json vite.config.ts ./
COPY public ./public
COPY src ./src
# No source maps in the image: the bundle is what ships.
RUN DFTPS_SOURCEMAP=false npm run build

FROM nginxinc/nginx-unprivileged:1.27-alpine

# Only DFTPS_* variables are substituted into the config template, so nginx's
# own $variables are left alone.
ENV NGINX_ENVSUBST_FILTER=^DFTPS_ \
    DFTPS_GATEWAY_URL=http://api-gateway:8000 \
    DFTPS_RESOLVER=127.0.0.11

COPY nginx/default.conf.template /etc/nginx/templates/default.conf.template
COPY nginx/security-headers.conf /etc/nginx/snippets/security-headers.conf
COPY --from=build /app/dist /usr/share/nginx/html

EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=3s --start-period=5s --retries=3 \
    CMD wget -qO- http://127.0.0.1:8080/healthz >/dev/null || exit 1
