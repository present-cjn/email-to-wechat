#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${ENV_FILE:-.env}"

cd "$ROOT_DIR"

PYTHONPATH=src python3 -m email_to_wechat --env-file "$ENV_FILE" check-config
PYTHONPATH=src python3 -m email_to_wechat --env-file "$ENV_FILE" check-wechat
