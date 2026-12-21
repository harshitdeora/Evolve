FROM node:22-bookworm-slim AS build
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1 NEXT_PUBLIC_API_URL=http://127.0.0.1:8000
COPY package.json package-lock.json ./
RUN npm ci --ignore-scripts
COPY app ./app
COPY tsconfig.json next-env.d.ts ./
RUN npm run build

FROM node:22-bookworm-slim
WORKDIR /app
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1
COPY --from=build --chown=10001:10001 /app /app
USER 10001:10001
