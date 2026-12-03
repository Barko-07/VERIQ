# Builds one of the Next.js apps: docker build -f apps/web.Dockerfile --build-arg APP=verify .
FROM node:22-alpine AS build
ARG APP
ARG VERIQ_API_URL=http://api:8000
ENV VERIQ_API_URL=$VERIQ_API_URL NEXT_TELEMETRY_DISABLED=1
WORKDIR /repo
COPY package.json package-lock.json ./
COPY apps/verify/package.json apps/verify/
COPY apps/console/package.json apps/console/
RUN npm ci --no-audit --no-fund
COPY apps/$APP apps/$APP
RUN npm run build -w apps/$APP

FROM node:22-alpine
ARG APP
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 APP=$APP
WORKDIR /repo
COPY --from=build /repo /repo
USER node
CMD ["sh", "-c", "npm run start -w apps/$APP"]
