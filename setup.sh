#!/usr/bin/env bash
# Installs PyYAML and builds the sandbox image. Needs internet; asks nothing.
set -euo pipefail
cd "$(dirname "$0")"

if ! python3 -c 'import yaml' 2>/dev/null; then
  if command -v apt-get >/dev/null; then
    sudo -n apt-get update -qq
    sudo -n env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3 python3-yaml
  else
    python3 -m venv .venv
    .venv/bin/pip install --quiet pyyaml
  fi
fi

if docker info >/dev/null 2>&1; then
  docker build --tag agentbox-sandbox:1 sandbox
else
  sudo -n docker build --tag agentbox-sandbox:1 sandbox
fi
echo "AgentBox is ready."
