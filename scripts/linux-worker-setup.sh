#!/usr/bin/env bash
# Set up a Shanidar worker on Linux (also works inside WSL2) — no root needed.
#   bash scripts/linux-worker-setup.sh
# Needs: curl, and Docker if this worker should run batch/training jobs.
set -e
REPO="$(cd "$(dirname "$0")/.." && pwd)"
export PATH="$HOME/.local/bin:$PATH"
command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh
uv venv -q --allow-existing --python 3.12 "$HOME/shanidar-venv"
VIRTUAL_ENV="$HOME/shanidar-venv" uv pip install -q httpx psutil nvidia-ml-py
"$HOME/shanidar-venv/bin/python" -c "import httpx, psutil, platform; print('worker venv ok, python', platform.python_version())"
if command -v docker >/dev/null && docker info >/dev/null 2>&1; then
  echo "docker ok: $(docker info --format '{{.ServerVersion}} {{.OSType}}/{{.Architecture}}')"
  docker image inspect shanidar/py-numpy:1 >/dev/null 2>&1 || docker build -q -t shanidar/py-numpy:1 "$REPO/jobs/images/py-numpy"
  echo "image: $(docker images shanidar/py-numpy:1 --format '{{.Repository}}:{{.Tag}} {{.Size}}')"
else
  echo "docker not available: this worker will take echo/chat jobs only"
fi
echo
echo "Start the worker (first run registers it):"
echo "  PYTHONPATH=\"$REPO\" SHANIDAR_URL=https://<coordinator>.ts.net \\"
echo "    $HOME/shanidar-venv/bin/python -m shanidar.worker.agent --name linux-box --api-key <key>"
