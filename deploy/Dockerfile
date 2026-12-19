# One image for every container: control, the launcher, egress, and the job container of each stage run.
# Build context is the repo root; Dockerfile.dockerignore limits what goes in.
# PYTHON_VERSION and NODE_VERSION build a job image at a project's CI pins (`factory check` names the command).
# Each base is pinned by digest. PYTHON_DIGEST and NODE_DIGEST are the digests of the default tags, so a build at
# another version clears them (`--build-arg PYTHON_DIGEST=`), and the version checks below fail a build that does not.
ARG PYTHON_VERSION=3.14
ARG PYTHON_DIGEST=@sha256:4d84f2ac464feeb211ba2fdc3e8766446938404b01ab71b16171404119d20b85
ARG NODE_VERSION=24
ARG NODE_DIGEST=@sha256:57701ab7c5e907b8a28c043c4ae5dad66156fc2016bc05602f07d688cf2c0202
FROM node:${NODE_VERSION}-bookworm-slim${NODE_DIGEST} AS node
FROM docker:29-cli@sha256:cc8dfc3346c62e18fef4a763004e6a4a09edbe23c2796b5a531bc416fea27439 AS docker

FROM python:${PYTHON_VERSION}-slim-bookworm${PYTHON_DIGEST}
ARG PYTHON_VERSION
ARG NODE_VERSION

# Node and npm for the projects the factory builds.
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
 && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
 && case "$(python -c 'import platform; print(platform.python_version())')." in "$PYTHON_VERSION".*) ;; \
      *) echo "python is not $PYTHON_VERSION: clear PYTHON_DIGEST to build another version" >&2; exit 1;; esac \
 && case "$(node --version)." in "v$NODE_VERSION".*) ;; \
      *) echo "node is not $NODE_VERSION: clear NODE_DIGEST to build another version" >&2; exit 1;; esac

# git, lsof (proc.py), procps (ps: test suites that signal process groups), openssh-client (ssh-keygen signs and verifies evidence bundles), and gh and Claude Code from their signed apt repositories.
# CLAUDE_VERSION is the apt version of Claude Code. An empty one takes the current stable release, unpinned.
ARG CLAUDE_VERSION=2.1.352-1
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates curl gnupg git lsof openssh-client procps; \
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

# The codex and gemini CLIs (RM-088), off by default. A version installs exactly that npm release, and only when the
# fetched tarball's sha512 equals the integrity given in SRI form (`npm view <package>@<version> dist.integrity`);
# a version without an integrity fails the build. The package names are unconfirmed until the operator spike.
# ponytail: the integrity covers the CLI's own tarball only; npm resolves its dependencies at build time, unpinned.
ARG CODEX_CLI_VERSION=
ARG CODEX_CLI_INTEGRITY=
ARG GEMINI_CLI_VERSION=
ARG GEMINI_CLI_INTEGRITY=
RUN if [ -n "$CODEX_CLI_VERSION" ]; then \
      set -eu; \
      if [ -z "$CODEX_CLI_INTEGRITY" ]; then echo "CODEX_CLI_VERSION needs CODEX_CLI_INTEGRITY" >&2; exit 1; fi; \
      pkg=@openai/codex; tmp=$(mktemp -d); \
      npm pack --silent --pack-destination "$tmp" "$pkg@$CODEX_CLI_VERSION" >/dev/null; \
      set -- "$tmp"/*.tgz; tarball=$1; \
      actual=$(python -c 'import base64, hashlib, sys; print("sha512-" + base64.b64encode(hashlib.sha512(open(sys.argv[1], "rb").read()).digest()).decode())' "$tarball"); \
      if [ "$actual" != "$CODEX_CLI_INTEGRITY" ]; then echo "$pkg@$CODEX_CLI_VERSION is $actual, not CODEX_CLI_INTEGRITY" >&2; exit 1; fi; \
      npm install -g "$tarball"; \
      rm -rf "$tmp"; \
    fi
RUN if [ -n "$GEMINI_CLI_VERSION" ]; then \
      set -eu; \
      if [ -z "$GEMINI_CLI_INTEGRITY" ]; then echo "GEMINI_CLI_VERSION needs GEMINI_CLI_INTEGRITY" >&2; exit 1; fi; \
      pkg=@google/gemini-cli; tmp=$(mktemp -d); \
      npm pack --silent --pack-destination "$tmp" "$pkg@$GEMINI_CLI_VERSION" >/dev/null; \
      set -- "$tmp"/*.tgz; tarball=$1; \
      actual=$(python -c 'import base64, hashlib, sys; print("sha512-" + base64.b64encode(hashlib.sha512(open(sys.argv[1], "rb").read()).digest()).decode())' "$tarball"); \
      if [ "$actual" != "$GEMINI_CLI_INTEGRITY" ]; then echo "$pkg@$GEMINI_CLI_VERSION is $actual, not GEMINI_CLI_INTEGRITY" >&2; exit 1; fi; \
      npm install -g "$tarball"; \
      rm -rf "$tmp"; \
    fi

# git: commit identity, and HTTPS auth from GH_TOKEN with nothing written to disk.
RUN git config --system user.name "Software Factory" \
 && git config --system user.email "factory@localhost" \
 && git config --system credential.https://github.com.helper '!gh auth git-credential'

# The docker command, for the launcher. Without the socket, which only the launcher has, it can do nothing.
COPY --from=docker /usr/local/bin/docker /usr/local/bin/docker

# The factory's own Python requirements, root-owned in the system site-packages, so its checks run in a job container.
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --require-hashes -r /tmp/requirements.txt && rm /tmp/requirements.txt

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
