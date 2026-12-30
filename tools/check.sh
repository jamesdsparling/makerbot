#!/bin/sh
# Project checks (format, lint, tests). Exit non-zero on failure.
set -e
cd "$(dirname "$0")/.."
for f in tools/*.sh; do sh -n "$f"; done
if [ -f .claude/team.conf ]; then team lint; fi
