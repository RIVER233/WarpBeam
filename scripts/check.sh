#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
export PYTHONPATH="$PWD/src"
exec "${PYTHON:-python3}" -B scripts/check.py
