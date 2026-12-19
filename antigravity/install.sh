#!/usr/bin/env bash
set -euo pipefail

AGY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$AGY_DIR/.." && pwd)"
PLUGIN_DST="$HOME/.gemini/config/plugins/claude-monitor"
VSIX_FILE="$AGY_DIR/claude-monitor-antigravity-0.9.0.vsix"
PY_BIN="python"
if ! command -v python >/dev/null 2>&1 && command -v python3 >/dev/null 2>&1; then
  PY_BIN="python3"
fi

echo "==> 1/2 Instalando plugin nativo en Antigravity ($PLUGIN_DST)..."
rm -rf "$PLUGIN_DST"
mkdir -p "$PLUGIN_DST/skills"

for item in plugin.json mcp_config.json hooks.json LICENSE NOTICE ANTIGRAVITY.md CONFIGURAR.md assets rules collector antigravity; do
  if [ -e "$REPO_ROOT/$item" ]; then
    cp -R "$REPO_ROOT/$item" "$PLUGIN_DST/$item"
  fi
done

for sk in monitor-antigravity orquestar revisar-alcance; do
  cp -R "$REPO_ROOT/skills/$sk" "$PLUGIN_DST/skills/$sk"
done

if [ "$PY_BIN" = "python3" ]; then
  python3 -c '
import json, sys
p = sys.argv[1]
d = json.load(open(p, encoding="utf-8"))
d["mcpServers"]["monitor"]["command"] = "python3"
json.dump(d, open(p, "w", encoding="utf-8"), indent=2)
' "$PLUGIN_DST/mcp_config.json"
fi
echo "    [OK] Plugin instalado en $PLUGIN_DST"

echo "==> 2/2 Empaquetando extensión .vsix para Antigravity IDE..."
"$PY_BIN" "$AGY_DIR/ide-extension/build_vsix.py"

if command -v antigravity-ide >/dev/null 2>&1; then
  antigravity-ide --install-extension "$VSIX_FILE" --force
  echo "    [OK] Extensión .vsix instalada en Antigravity IDE"
else
  echo "    [INFO] Si usas Antigravity IDE, instala $VSIX_FILE desde Extensions -> Install from VSIX..."
fi
