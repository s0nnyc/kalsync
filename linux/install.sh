#!/usr/bin/env bash
# Nainštaluje kalsync pre aktuálneho používateľa a zapne časovač každých 30 minút.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
venv="$HOME/.local/share/kalsync/venv"
python3 -m venv "$venv"
"$venv/bin/pip" install -q --upgrade pip
"$venv/bin/pip" install -q "$here"
mkdir -p "$HOME/.config/kalsync" "$HOME/.config/systemd/user"
if [ ! -f "$HOME/.config/kalsync/config.toml" ]; then
  cp "$here/config.example.toml" "$HOME/.config/kalsync/config.toml"
  echo "Vytvorená konfigurácia: ~/.config/kalsync/config.toml (uprav ju pred zapnutím časovača)."
fi
cp "$here/linux/kalsync.service" "$here/linux/kalsync.timer" "$HOME/.config/systemd/user/"
systemctl --user daemon-reload
echo
echo "Hotovo. Ďalší krok:"
echo "  1) uprav ~/.config/kalsync/config.toml"
echo "  2) skús:  $venv/bin/kalsync check"
echo "  3) skús:  $venv/bin/kalsync run --dry-run /tmp/kalsync-skuska"
echo "  4) zapni: systemctl --user enable --now kalsync.timer"
