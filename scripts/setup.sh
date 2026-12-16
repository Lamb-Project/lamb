#!/bin/bash
# Keep the established entry point independent of the caller's working directory.
set -eu
exec python3 "$(cd "$(dirname "$0")" && pwd)/setup_native.py" "$@"
