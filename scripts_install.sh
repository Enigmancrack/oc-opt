#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
python3 -m pip install --user --break-system-packages -e "$ROOT" 2>/dev/null || \
  python3 -m pip install --user -e "$ROOT"
mkdir -p "$HOME/.config/opencode/plugins" "$HOME/.config/systemd/user"
cp "$ROOT/plugin/oc-opt.ts" "$HOME/.config/opencode/plugins/oc-opt.ts"
cp "$ROOT/systemd/oc-optd.service" "$HOME/.config/systemd/user/oc-optd.service"
systemctl --user daemon-reload
systemctl --user enable --now oc-optd.service
echo "installed: $(command -v oc-opt)"
