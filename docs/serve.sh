#!/bin/bash
# Serve docs/ locally for testing. PMTiles needs HTTP range requests, which
# Python's http.server does not support, so this uses http-server (Node).
# Usage: docs/serve.sh [port]   (default 8000)

PORT="${1:-8000}"
cd "$(dirname "$0")" || exit 1

echo "Serving $(pwd) on http://localhost:${PORT} (Ctrl+C to stop)"
if command -v http-server &> /dev/null; then
    exec http-server -p "${PORT}" --cors -c-1
elif command -v npx &> /dev/null; then
    # Runs http-server without a global install
    exec npx --yes http-server -p "${PORT}" --cors -c-1
else
    echo "Neither http-server nor npx found. Install Node.js, then: npm install -g http-server" >&2
    exit 1
fi
