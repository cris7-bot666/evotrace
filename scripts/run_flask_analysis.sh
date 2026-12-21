#!/usr/bin/env bash
# 一键复现 Flask 实证分析：克隆 Flask -> 安装 evotrace -> run-all
set -euo pipefail
cd "$(dirname "$0")/.."

FLASK_REPO="${1:-work/flask}"
WORKDIR="${2:-work/flask-evotrace}"

python -m pip install -e ".[dev]"
if [ ! -d "$FLASK_REPO/.git" ]; then
  mkdir -p "$(dirname "$FLASK_REPO")"
  git clone https://github.com/pallets/flask.git "$FLASK_REPO"
fi
evotrace run-all --repo "$FLASK_REPO" --package flask --workdir "$WORKDIR" --force
evotrace info --db "$WORKDIR/evotrace.db"
