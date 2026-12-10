#!/usr/bin/env bash
# Fail on unused imports (F401) and unused local variables (F841) in the
# first-party Python projects. CI runs this script; run it locally the same way.
#
# Left out on purpose:
#   - unused imports (F401) in package __init__.py files: they are re-exports; unused
#     variables (F841) are still checked there, LambDatabaseManager's constructor lives in one;
#   - tests/ directories: many test modules import pytest fixtures by name.
# A name that is used only dynamically (glob-loaded connectors, RAG processors)
# should be referenced or marked with "# noqa: F401" and a reason, not deleted.
set -euo pipefail
cd "$(dirname "$0")/.."
RUFF_VERSION=0.17.6
if command -v uvx >/dev/null 2>&1; then
  ruff=(uvx "ruff@${RUFF_VERSION}")
else
  ruff=(python3 -m ruff)
fi
"${ruff[@]}" check --select F401,F841 \
  --extend-exclude '**/tests/**' --per-file-ignores '**/__init__.py:F401' \
  backend lamb-cli/src library-manager/backend lamb-kb-server-stable/backend token-dealer
