# Mira web: Next.js standalone build. Build context is the repo root so the build can
# read brand/brand_pack.json (tokens are generated from it; the file is not modified).
FROM node:25-alpine AS deps
WORKDIR /repo/web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund

FROM node:25-alpine AS build
WORKDIR /repo
ENV NEXT_TELEMETRY_DISABLED=1
COPY --from=deps /repo/web/node_modules ./web/node_modules
COPY web ./web
COPY GenAI-Intern-Take-Home-Assignment/ceylon-compass-dataset/brand ./GenAI-Intern-Take-Home-Assignment/ceylon-compass-dataset/brand
WORKDIR /repo/web
RUN npm run build

FROM node:25-alpine AS runtime
WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    COPILOTKIT_TELEMETRY_DISABLED=true \
    PORT=3100 \
    HOSTNAME=0.0.0.0
RUN addgroup -S mira && adduser -S mira -G mira
COPY --from=build --chown=mira:mira /repo/web/.next/standalone ./
COPY --from=build --chown=mira:mira /repo/web/.next/static ./.next/static
COPY --from=build --chown=mira:mira /repo/web/public ./public
USER mira
EXPOSE 3100
HEALTHCHECK --interval=10s --timeout=3s --start-period=20s --retries=5 \
  CMD wget -qO- http://127.0.0.1:3100/ >/dev/null || exit 1
CMD ["node", "server.js"]
