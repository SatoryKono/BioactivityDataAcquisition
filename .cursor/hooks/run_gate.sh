#!/bin/sh
# Cross-platform Cursor hook launcher. Fail-closed: missing interpreters deny.
# Search order: .venv-win, .venv, py -3, python3, python. Stdin is passed through.

set -eu

ROOT=$(CDPATH= cd -- "$(dirname "$0")/../.." && pwd)
GATE="$ROOT/.cursor/hooks/gate.py"

deny() {
    printf '%s\n' '{"permission":"deny"}'
    exit 2
}

run_python() {
    if [ -f "$1" ]; then
        exec "$1" "$GATE"
    fi
}

run_python "$ROOT/.venv-win/Scripts/python.exe"
run_python "$ROOT/.venv/Scripts/python.exe"
run_python "$ROOT/.venv/bin/python"

if command -v py >/dev/null 2>&1; then
    exec py -3 "$GATE"
fi
if command -v python3 >/dev/null 2>&1; then
    exec python3 "$GATE"
fi
if command -v python >/dev/null 2>&1; then
    exec python "$GATE"
fi

deny
