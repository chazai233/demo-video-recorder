#!/bin/bash
# demo-video-recorder: one command to record + render (+ optional voiceover/music) from a scenario file.
#   scripts/demo.sh <scenario.json> [--out DIR] [--only record|render|audio] [--voice|--no-voice] [--music|--no-music]
set -eo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
if [ $# -lt 1 ]; then sed -n 2,3p "$0"; exit 2; fi
for c in node ffmpeg ffprobe Xvfb python3; do
  command -v "$c" >/dev/null 2>&1 || { echo "missing dependency: $c  (see SKILL.md > 依赖安装)"; exit 1; }
done
# Playwright (ESM) is resolved relative to scripts/, so it must live in scripts/node_modules.
if [ ! -e "$HERE/node_modules/playwright" ]; then
  if [ -n "$PLAYWRIGHT_DIR" ] && [ -d "$PLAYWRIGHT_DIR/node_modules/playwright" ]; then
    mkdir -p "$HERE/node_modules"
    ln -s "$(cd "$PLAYWRIGHT_DIR/node_modules/playwright" && pwd)" "$HERE/node_modules/playwright"
    [ -d "$PLAYWRIGHT_DIR/node_modules/playwright-core" ] && ln -sfn "$(cd "$PLAYWRIGHT_DIR/node_modules/playwright-core" && pwd)" "$HERE/node_modules/playwright-core"
  else
    echo "playwright not found: run  (cd $HERE && npm install && npx playwright install chromium)   or set PLAYWRIGHT_DIR=<dir containing node_modules/playwright>"
    exit 1
  fi
fi
exec python3 "$HERE/pipeline.py" "$@"
