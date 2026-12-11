#!/bin/bash
set -e
cd "$(dirname "$0")"
TASK_PYTHON="${DASHBOARD_PYTHON:-.venv-cctv/bin/python}"
if [ ! -x "$TASK_PYTHON" ]; then
  echo '먼저 README대로 .venv-cctv 환경을 설치하세요.'
  read -r -p '엔터를 누르면 종료합니다.'
  exit 1
fi
"$TASK_PYTHON" start_all.py
