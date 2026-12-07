ARG ALMA_VERSION=9
FROM golang:1.24-alpine AS quic-build

WORKDIR /src
COPY transport/go.mod transport/go.sum ./
RUN go mod download
COPY transport/cmd ./cmd
RUN CGO_ENABLED=0 go build -trimpath -o /out/log-tap-quic-receiver ./cmd/receiver

FROM almalinux:${ALMA_VERSION}

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHON_VERSION=3.11

RUN dnf -y install \
      python3.11 \
      python3.11-pip \
      ca-certificates \
    && dnf clean all

WORKDIR /app

COPY receiver/requirements.txt .
RUN python3.11 -m pip install --no-cache-dir -r requirements.txt

COPY receiver/ .
COPY --from=quic-build /out/log-tap-quic-receiver /usr/local/bin/
RUN chmod +x /app/entrypoint.sh

EXPOSE 8787
EXPOSE 8788/udp

CMD ["/app/entrypoint.sh"]
