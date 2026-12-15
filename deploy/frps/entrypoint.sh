#!/bin/sh
set -eu
: "${TG_FRP_TOKEN:?TG_FRP_TOKEN is required}"
sed "s|{{TG_FRP_TOKEN}}|${TG_FRP_TOKEN}|g" /etc/frp/frps.template.toml > /tmp/frps.toml
exec frps -c /tmp/frps.toml
