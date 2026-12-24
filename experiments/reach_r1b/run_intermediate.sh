#!/usr/bin/env bash
# Compatibility wrapper for the historical single-intermediate-rung command.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
exec bash "$SCRIPT_DIR/run_pilot.sh" "${1:?W: campaign root required}" "${2:?run id required}" intermediate
