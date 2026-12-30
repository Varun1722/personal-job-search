#!/bin/sh
# For Mac and Linux: gets the newest Job Finder into ~/personal-job-search and opens it. Your data folder in there is never touched.
set -eu

main() {  # a function, so that nothing runs before the whole file has arrived
  app=$HOME/personal-job-search
  page=http://127.0.0.1:8770
  if curl -s "$page" | grep -q "Job Finder"; then
    echo "Job Finder is already running. Open $page"
    exit
  fi
  if [ -e "$app/.git" ]; then
    echo "$app is a git clone. It is not updated here: use git pull."
  elif [ -e "$app" ] && [ ! -e "$app/boards.mjs" ]; then
    echo "$app is already there and is not Job Finder. Rename it, then try again." >&2
    exit 1
  else
    echo "Getting the newest Job Finder"
    code=$(mktemp)
    curl -fsSL -o "$code" https://github.com/Varun1722/personal-job-search/archive/refs/heads/main.tar.gz
    mkdir -p "$app"
    tar -xzf "$code" -C "$app" --strip-components 1
    rm "$code"
  fi
  cd "$app"
  if ! command -v uv >/dev/null && [ ! -x .uv/bin/uv ]; then
    curl -fsSL https://astral.sh/uv/install.sh | env UV_UNMANAGED_INSTALL="$app/.uv/bin" sh -s -- --quiet
  fi
  [ -d .venv ] || echo "Installing what it needs. This takes a minute or two, only the first time."
  exec ./start.sh
}

main
