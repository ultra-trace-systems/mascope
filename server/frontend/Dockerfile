# This image is built from the REPO ROOT (see docker-compose.yaml
# frontend.build.context) so it can reach both server/frontend and the
# docs/ tree. Paths below are therefore relative to the repo root.

# FRONTEND BUILDER
FROM node:22-alpine AS frontend-build

ARG MASCOPE_RUNTIME

# Mirror the repository layout: the legal plugin (scripts/vite-plugin-legal.js)
# bakes the repo-root NOTICE and LICENSE into the bundle, next to the
# third-party notices it generates, and looks for them two levels up.
WORKDIR /src/server/frontend

# Bake the runtime name in before the copy so a build-context .env.production
# (a developer's local override) still wins, matching the previous behaviour.
RUN echo "MASCOPE_RUNTIME='${MASCOPE_RUNTIME}'" >> .env.production

# build frontend
COPY NOTICE LICENSE /src/
COPY server/frontend/ ./
# Install exactly what package-lock.json names, as CI's frontend jobs do. npm
# still drops an optional dependency it fails to fetch without a word, and the
# build needs two that are: the platform's native bindings of rolldown (vite's
# bundler) and of lightningcss (vite's CSS minifier). Without either,
# `npm run build` fails with "Cannot find native binding" or "Cannot find
# module". Loading both packages checks their bindings are there; when one is
# not, install once more, and fail here, with the loader's error naming the
# package, if it is still missing.
RUN npm ci --no-audit --no-fund && \
    if ! node -e "require('rolldown'); require('lightningcss')"; then \
        echo "a native binding is missing after npm ci (error above); installing again" >&2 && \
        npm ci --no-audit --no-fund && \
        node -e "require('rolldown'); require('lightningcss')"; \
    fi
RUN npm run build

# DOCS BUILDER
# Render the user documentation (docs/user) to static HTML. --strict fails the
# build on broken links, so a bad doc link breaks the image, not just CI.
FROM python:3.12-alpine AS docs-build

# Same uv version as CI (.github/workflows/tests.yaml).
COPY --from=ghcr.io/astral-sh/uv:0.13.1 /uv /usr/local/bin/uv

WORKDIR /docs-src

# Install the exact docs toolchain from the lockfile (hash-checked), so the
# image builds the docs with the same mkdocs-material version CI validated.
# The root pyproject + lock are enough: the docs group has no workspace deps.
COPY pyproject.toml uv.lock ./
RUN uv export --frozen --only-group docs --no-emit-project -o requirements.txt && \
    pip install --no-cache-dir -r requirements.txt

COPY mkdocs.yml ./
COPY docs ./docs
COPY tooling/docs/build_help_content.py ./
RUN mkdocs build --strict && \
    # emit help-content.json next to the site so nginx serves it at
    # /docs/help-content.json for the in-app help popovers
    python build_help_content.py

# Attributions for what the site ships that is not ours: the theme, scripts and
# styles the docs packages copy into it, read out of the environment that just
# built it, and the KaTeX, mermaid and font files vendored under
# docs/user/assets, by the licence files kept beside them. Served beside the
# web app's own notices at /legal/, where the About tab reads them.
COPY tooling/third-party-notices.py tooling/check-licenses.py ./tooling/
# And the licence texts kept for what ships none, which the generator looks
# for beside itself.
COPY tooling/licence-texts ./tooling/licence-texts/
RUN python tooling/third-party-notices.py --for docs --vendored docs/user/assets \
    -o DOCS_THIRD_PARTY_NOTICES.txt

# OPENAPI BUILDER
# Render the API's OpenAPI document, which nginx serves next to the docs at
# /docs/openapi.json. The backend serves its schema in dev mode only, so a
# deployment publishes this static copy instead: rendered from the same sources
# and locked dependencies as the backend image, in a throwaway prod runtime with
# placeholder secrets (server/backend/src/mascope_backend/openapi.py), so it is
# the same for every build of a commit and version and carries nothing of the
# build beyond the version it names.
FROM python:3.12-slim-bookworm AS openapi-build

# Same uv version as CI (.github/workflows/tests.yaml), on the image's own
# Python rather than one uv would download.
COPY --from=ghcr.io/astral-sh/uv:0.13.1 /uv /usr/local/bin/uv
ENV UV_PYTHON_DOWNLOADS=never

WORKDIR /src

# Third-party dependencies first, from the lockfile alone, so editing the
# sources below does not reinstall them. Only the backend and what it imports:
# --package leaves the rest of the workspace out. Two of them ship as sdists
# only, but both are pure Python, so no compiler is needed.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --package mascope_backend --no-install-workspace

# Then the workspace members it installs - the backend and the libraries - and
# the config layers the render copies into its throwaway runtime home. With
# --frozen uv reads no other member, so the rest of the workspace stays out.
COPY base.mascope.toml prod.mascope.toml ./
COPY libraries ./libraries
COPY server/backend ./server/backend
RUN uv sync --frozen --no-dev --package mascope_backend

# The version this image is built for (compose passes MASCOPE_VERSION), which
# the document names as its info.version. Declared here rather than at the top
# of the stage, so a new version reruns the render but not the installs above.
ARG MASCOPE_VERSION
RUN MASCOPE_PATH=/src uv run --no-sync python -m mascope_backend openapi \
        --version "${MASCOPE_VERSION}" --output /openapi.json

# RUNTIME
FROM nginx:1.30.9-alpine

# Take the security fixes Alpine has published since the base was built. The
# base pins nginx and its modules to the exact versions it installed, so this
# moves the libraries under them (OpenSSL, musl, zlib) and never nginx itself.
# A rebuild on the same host reuses this layer from Docker's cache and installs
# nothing newer; build with docker's own --no-cache to run it again.
RUN apk upgrade --no-cache

# set timezone
ENV MASCOPE_TIMEZONE=Etc/UTC
RUN ln -snf /usr/share/zoneinfo/$MASCOPE_TIMEZONE /etc/localtime && echo $MASCOPE_TIMEZONE > /etc/timezone

WORKDIR /app

ENV MASCOPE_PATH=/app

# copy build outputs
COPY --from=frontend-build /src/server/frontend/dist /app/frontend/

# the rendered docs site, served by nginx at /docs/, and the API's OpenAPI
# document beside it at /docs/openapi.json
COPY --from=docs-build /docs-src/site /app/docs/
COPY --from=openapi-build /openapi.json /app/docs/openapi.json
COPY --from=docs-build /docs-src/DOCS_THIRD_PARTY_NOTICES.txt /app/frontend/legal/

# stage both nginx configs; the entrypoint picks one based on MASCOPE_TLS
COPY server/frontend/nginx.conf /etc/nginx/mascope/nginx.conf
COPY server/frontend/nginx.http.conf /etc/nginx/mascope/nginx.http.conf
COPY server/frontend/docker-entrypoint.sh /docker-entrypoint.sh
RUN chmod +x /docker-entrypoint.sh
# The entrypoint runs this to trust the Docker gateway's CF-Connecting-IP;
# tooling/validate-nginx-config.sh runs the same file in CI.
COPY server/frontend/realip-gateway.sh /realip-gateway.sh
# And this to turn authenticated origin pulls on or off; the validation script
# runs it in CI in both states.
COPY server/frontend/origin-pull.sh /origin-pull.sh

# Load the njs module (bundled in the image) and stage the rate-limit key
# script. nginx.conf keys the per-client limit zones on a /64-masked client
# address computed by njs; load_module must be in the main context, which the
# conf.d-included site config cannot reach, so add it to the base nginx.conf.
RUN sed -i '1i load_module /etc/nginx/modules/ngx_http_js_module.so;' /etc/nginx/nginx.conf
COPY server/frontend/ratelimit_key.js /etc/nginx/njs/ratelimit_key.js

# SERVE API & FRONTEND (HTTPS by default; MASCOPE_TLS=off serves HTTP on :80)
CMD ["/docker-entrypoint.sh"]
