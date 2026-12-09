# One image for every container: control, the launcher, egress, and the job container of each stage run.
# Build context is the repo root; Dockerfile.dockerignore limits what goes in.
# PYTHON_VERSION and NODE_VERSION build a job image at a project's CI pins (`factory check` names the command).
ARG PYTHON_VERSION=3.14
ARG NODE_VERSION=24
FROM node:${NODE_VERSION}-bookworm-slim AS node
FROM docker:29-cli AS docker

FROM python:${PYTHON_VERSION}-slim-bookworm

# Node and npm for the projects the factory builds.
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
 && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx

# git, lsof (proc.py), openssh-client (ssh-keygen signs and verifies evidence bundles), and gh and Claude Code from their signed apt repositories.
# Empty CLAUDE_VERSION takes the current stable release; to pin, give the apt version (e.g. 2.1.323-1).
ARG CLAUDE_VERSION=
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates curl gnupg git lsof openssh-client; \
    install -d -m 0755 /etc/apt/keyrings; \
    curl -fsSL https://downloads.claude.ai/keys/claude-code.asc -o /etc/apt/keyrings/claude-code.asc; \
    gpg --show-keys --with-colons /etc/apt/keyrings/claude-code.asc \
      | grep -q '^fpr:::::::::31DDDE24DDFAB679F42D7BD2BAA929FF1A7ECACE:'; \
    echo "deb [signed-by=/etc/apt/keyrings/claude-code.asc] https://downloads.claude.ai/claude-code/apt/stable stable main" \
      > /etc/apt/sources.list.d/claude-code.list; \
    curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg -o /etc/apt/keyrings/githubcli.gpg; \
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/githubcli.gpg] https://cli.github.com/packages stable main" \
      > /etc/apt/sources.list.d/github-cli.list; \
    apt-get update; \
    apt-get install -y --no-install-recommends gh "claude-code${CLAUDE_VERSION:+=$CLAUDE_VERSION}"; \
    rm -rf /var/lib/apt/lists/*; \
    claude --version; gh --version

# Chromium, for projects with pages. Must match the project's @playwright/test version.
ARG PLAYWRIGHT_VERSION=
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN if [ -n "$PLAYWRIGHT_VERSION" ]; then \
      npx -y "playwright@$PLAYWRIGHT_VERSION" install --with-deps chromium && chmod -R a+rX /ms-playwright; \
    fi

# git: commit identity, and HTTPS auth from GH_TOKEN with nothing written to disk.
RUN git config --system user.name "Software Factory" \
 && git config --system user.email "factory@localhost" \
 && git config --system credential.https://github.com.helper '!gh auth git-credential'

# The docker command, for the launcher. Without the socket, which only the launcher has, it can do nothing.
COPY --from=docker /usr/local/bin/docker /usr/local/bin/docker

# The factory's own Python requirements, root-owned in the system site-packages, so its checks run in a job container.
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt && rm /tmp/requirements.txt

# Named volumes mounted on these folders take their owner, so the factory user can write in them.
RUN groupadd -g 10001 factory \
 && useradd -u 10001 -g 10001 -m -s /bin/bash factory \
 && install -d -o factory -g factory /home/factory/factory-home /home/factory/factory-home/work /home/factory/.claude \
      /run/launcher /run/quota

# The engine: root-owned, so the factory user cannot change it.
# factory/ and .claude/agents/ must stay siblings.
COPY factory /opt/factory/factory
COPY .claude/agents /opt/factory/.claude/agents
COPY deploy /opt/factory/deploy
RUN chmod -R u=rwX,go=rX /opt/factory \
 && chmod a+x /opt/factory/factory/bin/* \
 && ln -s /opt/factory/factory/bin/factory /usr/local/bin/factory

# Claude Code's managed settings: disable project hooks, disable bypass-permissions mode, and deny
# credential files. Root-owned: the factory user cannot change them.
RUN install -D -o root -g root -m 0644 /opt/factory/deploy/managed-settings.json /etc/claude-code/managed-settings.json

ENV FACTORY_HOME=/home/factory/factory-home \
    CLAUDE_CONFIG_DIR=/home/factory/.claude \
    LANG=C.UTF-8 \
    PYTHONUTF8=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DISABLE_UPDATES=1 \
    CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 \
    NEXT_TELEMETRY_DISABLED=1
# pip installs a project's tools here (the system is read-only). Appended, so they cannot shadow git or gh.
ENV PATH=$PATH:/home/factory/.local/bin

# The version and commit (RM-108), last so a new commit rebuilds only these layers. The labels are for
# `docker inspect`; HSF_REVISION is the commit `factory --version` reports, since the image has no .git.
# A version other than factory/VERSION fails the build, so a label never names another version.
ARG HSF_VERSION=
ARG HSF_REVISION=
LABEL org.opencontainers.image.title="software-factory" \
      org.opencontainers.image.source="https://github.com/harry738/HyperSoftwareFactory" \
      org.opencontainers.image.version="${HSF_VERSION}" \
      org.opencontainers.image.revision="${HSF_REVISION}"
RUN if [ -n "$HSF_VERSION" ] && [ "$HSF_VERSION" != "$(cat /opt/factory/factory/VERSION)" ]; then \
      echo "HSF_VERSION $HSF_VERSION is not factory/VERSION $(cat /opt/factory/factory/VERSION)" >&2; exit 1; \
    fi
ENV HSF_REVISION=${HSF_REVISION}

USER factory
WORKDIR /home/factory
CMD ["sleep", "infinity"]
