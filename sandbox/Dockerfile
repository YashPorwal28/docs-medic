FROM node:24-slim AS node

FROM python:3.12-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends curl git jq make \
 && rm -rf /var/lib/apt/lists/*

COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
 && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
 && useradd --uid 10001 --user-group --create-home medic \
 && install -d -o medic -g medic /workspace

COPY --chmod=755 medic-exec medic-shell medic-files /usr/local/bin/

# The root filesystem is read-only at run time, so global installs go to the home tmpfs.
ENV NPM_CONFIG_PREFIX=/home/medic/.npm-global \
    NPM_CONFIG_UPDATE_NOTIFIER=false \
    NPM_CONFIG_FUND=false \
    PIP_DISABLE_PIP_VERSION_CHECK=1

USER 10001:10001
WORKDIR /workspace
