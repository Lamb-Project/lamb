#!/bin/bash
set -eu
exec python3 "$(cd "$(dirname "$0")" && pwd)/native_stack.py" verify "$@"
