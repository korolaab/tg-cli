#!/bin/sh
# Ставит venv в ~/.tg/venv и обёртку ~/.local/bin/tg
set -e
dir=$(cd "$(dirname "$0")" && pwd)
python3 -m venv "$HOME/.tg/venv"
"$HOME/.tg/venv/bin/pip" install -q -r "$dir/requirements.txt"
mkdir -p "$HOME/.local/bin"
printf '#!/bin/sh\nexec "$HOME/.tg/venv/bin/python" -I "%s/tg.py" "$@"\n' "$dir" > "$HOME/.local/bin/tg"
chmod +x "$HOME/.local/bin/tg"
echo "готово: tg login --account main"
