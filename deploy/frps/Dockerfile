FROM alpine:3.21
ARG FRP_VERSION=v0.61.1
RUN apk add --no-cache ca-certificates curl tar
RUN ARCH="$(uname -m)" && \
    case "$ARCH" in x86_64) FRP_ARCH=amd64;; aarch64) FRP_ARCH=arm64;; *) echo "Unsupported arch: $ARCH"; exit 1;; esac && \
    curl -fsSL "https://github.com/fatedier/frp/releases/download/${FRP_VERSION}/frp_${FRP_VERSION#v}_linux_${FRP_ARCH}.tar.gz" -o /tmp/frp.tgz && \
    tar -xzf /tmp/frp.tgz -C /tmp && \
    cp "/tmp/frp_${FRP_VERSION#v}_linux_${FRP_ARCH}/frps" /usr/local/bin/frps && \
    chmod +x /usr/local/bin/frps && rm -rf /tmp/*
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
ENTRYPOINT ["/entrypoint.sh"]
