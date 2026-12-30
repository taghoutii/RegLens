# syntax=docker/dockerfile:1.7
# Front image for RegLens. Multi-stage, non-root, serving Next's standalone output.
#
# Build (from the frontend/ directory, which is the build context):
#   docker build --build-arg NEXT_PUBLIC_API_URL=http://127.0.0.1:8001 -t reglens-front .
# Run:
#   docker run --rm --name reglens-front -p 3000:3000 reglens-front
#
# NEXT_PUBLIC_API_URL is a BUILD argument, not a runtime one. Next inlines every
# NEXT_PUBLIC_* value into the JavaScript it sends to the browser (frontend/lib/api.ts:5),
# so it is fixed when `next build` runs; setting it with `docker run -e` changes nothing.
# Point it at the address the BROWSER will use to reach the API, not at a Docker service
# name: the requests come from the user's machine, not from this container.
#
# The build needs network: app/layout.tsx imports IBM Plex from next/font/google, and
# `next build` downloads those files to self-host them.

ARG NODE_IMAGE=node:22-alpine

# ---------------------------------------------------------------- dependencies
FROM ${NODE_IMAGE} AS deps
WORKDIR /app
# Only the manifests, so this layer is reused whenever application code changes but the
# dependency set does not. `npm ci` installs exactly what package-lock.json pins.
COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci

# ---------------------------------------------------------------- builder
FROM ${NODE_IMAGE} AS builder
WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY . .
ARG NEXT_PUBLIC_API_URL
ENV NEXT_PUBLIC_API_URL=${NEXT_PUBLIC_API_URL} \
    NEXT_TELEMETRY_DISABLED=1
RUN npm run build

# ---------------------------------------------------------------- runtime
FROM ${NODE_IMAGE} AS runtime
WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0

# The node image already ships an unprivileged `node` user (uid 1000).
# .next/standalone carries server.js and the node_modules it genuinely imports; the static
# assets are not included in it and have to be copied separately.
COPY --from=builder --chown=node:node /app/.next/standalone ./
COPY --from=builder --chown=node:node /app/.next/static ./.next/static
# No public/ directory in this project, so there is nothing else to copy.

USER node
EXPOSE 3000

# busybox wget, already in the alpine image. `/` is the only route the app serves.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD wget -q --spider http://127.0.0.1:3000/ || exit 1

# Not `npm start`: package.json runs `next start -H localhost`, which binds the loopback
# interface inside the container and would be unreachable through a published port. The
# standalone server reads HOSTNAME and PORT from the environment, set above.
CMD ["node", "server.js"]
