# syntax=docker/dockerfile:1

FROM golang:1.23-bookworm AS tesla-control-builder
WORKDIR /src
# `go install module@version` rejects this module because its go.mod uses replace
# directives. Clone the current default branch and build tesla-control from source.
RUN git clone --depth 1 https://github.com/teslamotors/vehicle-command.git . \
    && go build -o /go/bin/tesla-control ./cmd/tesla-control

FROM python:3.12-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TESLA_TOKEN_FILE=/home/assistant/.config/tesla-fleet-assistant/tokens.json \
    TESLA_PRIVATE_KEY_PATH=/home/assistant/secrets/private-key.pem \
    TESLA_CACHE_FILE=/home/assistant/.config/tesla-fleet-assistant/session-cache.json \
    HOME=/home/assistant

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --home-dir /home/assistant --shell /usr/sbin/nologin --uid 10001 assistant \
    && mkdir -p /home/assistant/.config/tesla-fleet-assistant /home/assistant/secrets \
    && chown -R assistant:assistant /home/assistant

COPY --from=tesla-control-builder /go/bin/tesla-control /usr/local/bin/tesla-control

WORKDIR /app
COPY pyproject.toml README.md ./
COPY tesla_assistant ./tesla_assistant
RUN pip install --no-cache-dir . \
    && command -v tesla-control \
    && tesla-assistant --help >/dev/null

USER assistant
WORKDIR /home/assistant

ENTRYPOINT ["tesla-assistant"]
CMD ["--help"]
