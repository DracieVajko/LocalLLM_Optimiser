#!/bin/sh
# Adds LLMOptimiser to the application menu of the current user.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
entry="${XDG_DATA_HOME:-$HOME/.local/share}/applications/llmoptimiser.desktop"
if [ "${1:-}" = "--remove" ]; then
  rm -f "$entry"
  echo "Removed from the application menu."
  exit 0
fi
mkdir -p "$(dirname "$entry")"
cat > "$entry" <<EOF
[Desktop Entry]
Type=Application
Name=LLMOptimiser
Comment=Find the best settings for local AI models
Exec="$here/llmoptimiser"
Icon=$here/llmoptimiser.png
Terminal=false
Categories=Development;Utility;
StartupWMClass=llmoptimiser
EOF
echo "LLMOptimiser is now in the application menu."
