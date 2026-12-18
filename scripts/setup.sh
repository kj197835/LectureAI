#!/usr/bin/env bash
# macOS 개발 환경 설정:  bash scripts/setup.sh
set -euo pipefail
cd "$(dirname "$0")/.."

PY="${PYTHON:-python3}"
"$PY" -c 'import sys; assert sys.version_info >= (3, 11), "Python 3.11 이상이 필요합니다 (brew install python@3.13)"'
"$PY" -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e ".[all,dev]"

echo
echo "== 선택 도구 확인 =="
for tool in ffmpeg ffprobe; do
  if command -v "$tool" >/dev/null 2>&1 || [ -x "/opt/homebrew/bin/$tool" ]; then echo "[OK] $tool"
  else echo "[--] $tool 없음 (권장: brew install ffmpeg)"; fi
done
[ -d "/Applications/Google Chrome.app" ] && echo "[OK] Chrome" || echo "[--] Chrome 없음 (녹화 기능에 필요: brew install --cask google-chrome)"
[ -d "/Applications/OBS.app" ] && echo "[OK] OBS Studio" || echo "[--] OBS Studio 없음 (녹화 기능에만 필요: brew install --cask obs)"

echo
echo "macOS 녹화 시: 시스템 설정 > 개인정보 보호 및 보안 > 화면 기록 에서 OBS 를 허용하세요."
echo "테스트:  .venv/bin/python -m pytest -q"
echo "실행:    .venv/bin/python -m lecture_manager"
