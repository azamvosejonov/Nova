# NOVA frontend — built with Vite, served by nginx.
#
# Two stages so the runtime image carries static files and nothing else: no
# node_modules, no toolchain, no source.

FROM node:22-alpine AS build

WORKDIR /app

# Dependencies first, so a source-only change reuses this layer.
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci

COPY frontend/ ./
# The i18n catalogs live outside the frontend root and are imported through the
# @i18n alias, so they must be present at the path vite.config.ts expects.
COPY shared/ ../shared/

RUN npm run build


FROM nginx:1.27-alpine AS runtime

COPY frontend/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html

# Port 5173 deliberately: it is what the Google OAuth client registers as an
# authorised JavaScript origin, so containers and `npm run dev` are
# interchangeable without touching Google Cloud Console.
EXPOSE 5173

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
  CMD wget -qO- http://127.0.0.1:5173/ >/dev/null || exit 1

CMD ["nginx", "-g", "daemon off;"]
