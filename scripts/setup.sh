#!/usr/bin/env bash
# macOS 개발 환경 설정:  bash scripts/setup.sh
#
# 가상환경(.venv)을 만들지 않고 Mac 에 설치된 Python 에 바로 설치한다 (사용자 영역 --user).
# 설치 뒤에는 어느 터미널에서든 `python3 -m lecture_manager` 로 실행할 수 있다.
#
# Python 3.11 이상을 다음 순서로 찾는다 (macOS 기본 /usr/bin/python3 는 3.9 라 쓸 수 없다):
#   1) 환경변수 PYTHON   2) python3.14 → python3.11, python3   3) uv 로 관리되는 Python (없으면 uv 가 설치)
set -euo pipefail
cd "$(dirname "$0")/.."

PY_VERSION=3.14  # 권장 버전 (uv 로 새로 설치할 때)

is_supported() {
  "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1
}

# 가상환경 안의 python(예: 활성화된 .venv)이 아니라 PC 에 설치된 python 만 쓴다
is_base_python() {
  is_supported "$1" && "$1" -c 'import sys; sys.exit(0 if sys.prefix == sys.base_prefix else 1)' >/dev/null 2>&1
}

find_python() {
  local candidate
  for candidate in ${PYTHON:-} python3.14 python3.13 python3.12 python3.11 python3; do
    if command -v "$candidate" >/dev/null 2>&1 && is_base_python "$candidate"; then
      command -v "$candidate"
      return 0
    fi
  done
  if command -v uv >/dev/null 2>&1; then
    candidate="$(uv python find --system ">=3.11" 2>/dev/null || true)"
    if [ -z "$candidate" ]; then
      echo "Python 3.11 이상이 없어 uv 로 Python $PY_VERSION 을 설치합니다…" >&2
      uv python install "$PY_VERSION" >&2
      candidate="$(uv python find --system "$PY_VERSION")"
    fi
    if [ -n "$candidate" ] && is_base_python "$candidate"; then
      echo "$candidate"
      return 0
    fi
  fi
  return 1
}

if ! PY="$(find_python)"; then
  echo "Python 3.11 이상을 찾지 못했습니다. 다음 중 하나로 설치한 뒤 다시 실행하세요." >&2
  echo "  uv:       curl -LsSf https://astral.sh/uv/install.sh | sh   (설치 후 이 스크립트가 Python 을 받습니다)" >&2
  echo "  Homebrew: brew install python@$PY_VERSION" >&2
  exit 1
fi
echo "Python: $PY ($("$PY" -c 'import platform; print(platform.python_version())'))"

macos_major="$(sw_vers -productVersion 2>/dev/null | cut -d. -f1 || echo 0)"
if [ "${macos_major:-0}" -lt 13 ] 2>/dev/null; then
  echo "[주의] macOS 13 이상을 지원합니다. 현재: $(sw_vers -productVersion)" >&2
fi

# Homebrew·uv 의 Python 은 '외부 관리'(PEP 668) 표시가 있어 pip 설치를 막는다.
# 가상환경 없이 쓰기로 했으므로 사용자 영역(--user)에만 설치하고 이 표시를 넘긴다 (시스템 파일은 건드리지 않음).
PIP_ARGS=(--user)
if "$PY" -c 'import sys, sysconfig, pathlib; sys.exit(0 if (pathlib.Path(sysconfig.get_path("stdlib")) / "EXTERNALLY-MANAGED").exists() else 1)'; then
  PIP_ARGS+=(--break-system-packages)
fi
"$PY" -m pip install "${PIP_ARGS[@]}" --upgrade pip
"$PY" -m pip install "${PIP_ARGS[@]}" -e ".[all,dev,build]"

# `python3` 가 위에서 찾은 Python 을 가리키도록 (다르면 안내만)
if [ "$(command -v python3 2>/dev/null)" != "$PY" ] && ! python3 -c 'import lecture_manager' >/dev/null 2>&1; then
  echo
  echo "[안내] 터미널의 python3 가 다른 Python 입니다. 아래처럼 실행하거나 PATH 에서 $(dirname "$PY") 를 앞에 두세요:"
  echo "       $PY -m lecture_manager"
fi

echo
echo "== 선택 도구 확인 =="
for tool in ffmpeg ffprobe; do
  if command -v "$tool" >/dev/null 2>&1 || [ -x "/opt/homebrew/bin/$tool" ] || [ -x "/usr/local/bin/$tool" ]; then echo "[OK] $tool"
  else echo "[--] $tool 없음 (권장: brew install ffmpeg). 없으면 단일 파일로 받고 길이 검증을 건너뜁니다"; fi
done
[ -d "/Applications/Google Chrome.app" ] && echo "[OK] Chrome" || echo "[--] Chrome 없음 (녹화 기능에 필요: brew install --cask google-chrome)"
[ -d "/Applications/OBS.app" ] && echo "[OK] OBS Studio" || echo "[--] OBS Studio 없음 (녹화 기능에만 필요: brew install --cask obs)"

echo
echo "macOS 녹화 시: 시스템 설정 > 개인정보 보호 및 보안 > 화면 기록 에서 OBS 를 허용하세요."
[ -d .venv ] && echo "이전 가상환경 .venv 는 더 이상 쓰지 않습니다. 지워도 됩니다:  rm -rf .venv"
echo "테스트:  python3 -m pytest -q"
echo "실행:    python3 -m lecture_manager"
echo "앱 번들: python3 scripts/build_exe.py"
