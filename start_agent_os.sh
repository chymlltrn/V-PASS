#!/bin/sh
set -eu
cd "$(dirname "$0")"
export PYTHONUTF8=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 OMP_NUM_THREADS=1
export PYTHONPATH="$PWD/vendor"
if [ -x .venv/bin/python ]; then exec .venv/bin/python -B -m vpass.cli serve --mode demo --open; fi
exec python3 -B -m vpass.cli serve --mode demo --open
