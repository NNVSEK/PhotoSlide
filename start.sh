#!/usr/bin/env bash
# Run PhotoSlide in the foreground (Ctrl+C to stop).
cd "$(dirname "$0")"
exec .venv/bin/python -m app.main
