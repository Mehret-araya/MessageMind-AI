FROM node:22-alpine AS build

WORKDIR /web
COPY package.json package-lock.json ./
RUN npm ci

COPY . .
ARG VITE_API_BASE_URL=/api
ARG VITE_OAUTH_START_URL=/api/oauth/google/start
ENV VITE_API_BASE_URL=${VITE_API_BASE_URL} \
    VITE_OAUTH_START_URL=${VITE_OAUTH_START_URL}
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /web/dist /usr/share/nginx/html

EXPOSE 8080
