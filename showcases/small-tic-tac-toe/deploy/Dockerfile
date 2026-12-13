# Static tic-tac-toe web app, served by the dependency-free Node.js server in src/.
# Build context is the project root (see deploy/docker-compose.yml).
FROM node:22-slim

WORKDIR /app

# Install dependencies first so this layer is cached independently of the sources.
# The project has no runtime dependencies, but this keeps the build correct if
# any are added later.
COPY package.json ./
RUN npm install --omit=dev --ignore-scripts

# Application sources (server + browser modules, type-stripped by Node on the fly).
COPY src ./src

# Writable data directory for the unprivileged "node" user; backed by a named volume.
RUN mkdir -p /data && chown -R node:node /data

USER node

# The program listens on a fixed container port on all interfaces.
# PORT/HOST are read by src/server.js.
ENV HOST=0.0.0.0 \
    PORT=8000 \
    DATA_DIR=/data

EXPOSE 8000

# The server is the runnable part of the program (main.ts is browser-only).
CMD ["node", "src/server.js"]
