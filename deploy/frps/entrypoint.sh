#!/bin/sh
set -eu
exec frps -c /etc/frp/frps.template.toml
