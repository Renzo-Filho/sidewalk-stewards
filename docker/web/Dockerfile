# Stewards page: build with Node, serve with Caddy.
FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY index.html vite.config.js ./
COPY public public
COPY src src
# Optional. The key ends up in the page's JavaScript: restrict it to the
# site's address in Google Cloud.
ARG VITE_GOOGLE_MAPS_KEY=
RUN npm run build

FROM caddy:2-alpine
COPY docker/web/Caddyfile /etc/caddy/Caddyfile
COPY --from=build /app/dist /srv
USER nobody
EXPOSE 8080
