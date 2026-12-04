#!/bin/zsh
cd "${0:A:h}" || exit 1
if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3.11+ is required. Install Python from https://www.python.org/downloads/"
  read "reply?Press Return to close."
  exit 1
fi
WEATHER_OPEN_BROWSER=1 python3 app.py
read "reply?Press Return to close."
