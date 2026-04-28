FROM node:20-alpine AS builder

WORKDIR /app

COPY package.json package-lock.json ./

RUN npm ci

COPY . .

ARG NEXT_PUBLIC_API_URL=https://chainguard-backend-900016941597.us-central1.run.app
ARG NEXT_PUBLIC_WS_URL=wss://chainguard-backend-900016941597.us-central1.run.app
ARG NEXT_PUBLIC_MAPLIBRE_STYLE=https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json

ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL
ENV NEXT_PUBLIC_WS_URL=$NEXT_PUBLIC_WS_URL
ENV NEXT_PUBLIC_MAPLIBRE_STYLE=$NEXT_PUBLIC_MAPLIBRE_STYLE

RUN npm run build

FROM node:20-alpine AS runner

WORKDIR /app

ENV NODE_ENV=production
ENV PORT=3000
ENV NEXT_PUBLIC_API_URL=https://chainguard-backend-900016941597.us-central1.run.app
ENV NEXT_PUBLIC_WS_URL=wss://chainguard-backend-900016941597.us-central1.run.app

COPY --from=builder /app/.next/standalone ./
COPY --from=builder /app/.next/static ./.next/static

EXPOSE 3000

CMD ["node", "server.js"]
