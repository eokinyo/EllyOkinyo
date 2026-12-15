#!/bin/sh
# One command from a clean clone: venv, install, live source check + samples, tests.
# The source check calls the official APIs, so output/ and samples/ reflect the day it runs.
set -eu
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  python3 -m venv .venv
fi
.venv/bin/pip install -q -r requirements.txt
.venv/bin/python -m debt_clock.source_check --samples samples
# Sparkline history (schema 1.2.0) from the same run; fails, and writes nothing, if a series
# is missing or its last point differs from the country file just written.
.venv/bin/python -m debt_clock.history
# Comparison file for /debt-clock/compare/ (schema 1.2.0); same gate: fails, writes nothing.
.venv/bin/python -m debt_clock.compare
.venv/bin/python -m pytest -q
