#!/usr/bin/env bash
# Create (or refresh) the local development virtual environment in ./.venv.
#
# One venv at the repository root serves every service during local development,
# because the services share the `shared/` package and one pinned requirements file.
# Inside Docker each service runs in its own isolated image instead.
#
# Usage:  scripts/setup_venv.sh            # uses python3 from PATH
#         PYTHON=python3.13 scripts/setup_venv.sh
set -euo pipefail

cd "$(dirname "$0")/.."

PYTHON="${PYTHON:-python3}"
VENV_DIR="${VENV_DIR:-.venv}"

if ! "$PYTHON" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)'; then
  echo "error: Python >= 3.12 is required (found $("$PYTHON" --version 2>&1))" >&2
  exit 1
fi

if [ ! -d "$VENV_DIR" ]; then
  echo "Creating virtual environment in $VENV_DIR with $("$PYTHON" --version)"
  "$PYTHON" -m venv "$VENV_DIR"
fi

"$VENV_DIR/bin/python" -m pip install --quiet --upgrade pip
"$VENV_DIR/bin/python" -m pip install --quiet -r requirements-dev.txt

echo
echo "Virtual environment ready. Activate it with:"
echo "  source $VENV_DIR/bin/activate"
