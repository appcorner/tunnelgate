FROM rust:1.85-alpine AS builder
RUN apk add --no-cache musl-dev
WORKDIR /build
COPY Cargo.toml ./
COPY src ./src
RUN cargo build --release

FROM alpine:3.21
ARG FRP_VERSION=v0.61.1
RUN apk add --no-cache ca-certificates curl tar && \
    ARCH="$(uname -m)" && \
    case "$ARCH" in x86_64) FRP_ARCH=amd64;; aarch64) FRP_ARCH=arm64;; *) echo "Unsupported arch: $ARCH"; exit 1;; esac && \
    curl -fsSL "https://github.com/fatedier/frp/releases/download/${FRP_VERSION}/frp_${FRP_VERSION#v}_linux_${FRP_ARCH}.tar.gz" -o /tmp/frp.tgz && \
    tar -xzf /tmp/frp.tgz -C /tmp && \
    cp "/tmp/frp_${FRP_VERSION#v}_linux_${FRP_ARCH}/frpc" /usr/local/bin/frpc && \
    chmod +x /usr/local/bin/frpc && \
    rm -rf /tmp/* && \
    mkdir -p /run/frp

COPY --from=builder /build/target/release/tunnelgate-agent /usr/local/bin/tunnelgate-agent
ENTRYPOINT ["/usr/local/bin/tunnelgate-agent"]
