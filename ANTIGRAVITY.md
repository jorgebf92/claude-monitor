# Usar Monitor con Google Antigravity y Antigravity IDE

Monitor incluye integración nativa para **Google Antigravity** (App de escritorio 2.0 y CLI `agy`) y para **Antigravity IDE**, compartiendo el mismo recolector Python, widget flotante y carpeta de datos (`~/monitor-widget/`) que Claude Code y Codex.

## Qué incluye en Antigravity y Antigravity IDE

1. **Plugin nativo de Antigravity** (`plugin.json`, `mcp_config.json`, `hooks.json`, `rules/AGENTS.md`, `antigravity/`):
   - **Panel interactivo (MCP App `ui://monitor/app.html`)**: se abre en el **Panel Lateral (`+` → Monitor)**, en la **Barra Lateral Global** o en el chat mediante `monitor_panel`. Muestra cuotas de 5 h y semanales, métricas de PC, salud de VPS y trabajos delegados, actualizándose solo cada **5 segundos sin gastar tokens**.
   - **Vista Configurar (`monitor_panel` con `vista: "setup"`)**: diagnóstico con ✅ / ❌ / ➖, instalación en un clic (`psutil`, `Pillow`, `google-colab-cli`, `nvidia-riva-client`), guardado local de claves opcionales de OpenRouter y NVIDIA (`~/monitor-widget/.secrets_agy.json`), selector de modelos/reparto y cuentas extra.
   - **Las 10 herramientas de reparto y multimedia** (`opciones_delegar`, `estimar_cupo`, `delegar`, `continuar_trabajo`, `trabajos`, `trabajo_diff`, `aplicar_trabajo`, `descartar_trabajo`, `hablar`, `transcribir`) más herramientas de control (`monitor_panel`, `monitor_widget`, `monitor_reglas`, `monitor_cuentas`, `monitor_config`).
   - **Delegación a tu cuenta principal de Claude Code (`~/.claude`)**: como tu sesión en Antigravity consume cuota de Google, puedes delegar también a `ia: "claude"` con `cuenta: "principal"` además de tus cuentas extra.
   - **Hooks `SessionStart` y `PreInvocation`**: arrancan el recolector en segundo plano e inyectan las reglas de reparto y el paso automático a modo **AHORRO** cuando tu cuota en Antigravity (`Gemini Models` o `Claude and GPT models`) baja del umbral elegido, con *debounce* por conversación para preservar la caché del prompt.
   - **Skills**: `monitor-antigravity`, `orquestar` y `revisar-alcance`.

2. **Extensión visual para Antigravity IDE** (`antigravity/ide-extension/` → `.vsix`):
   - **Barra de estado inferior en vivo** (`Gemini XX% · Claude XX% · Codex XX% · VPS …`), actualizada cada 5 s leyendo `estado.json` con 0 tokens.
   - **Icono en la Activity Bar + panel Webview lateral** con Monitor y Configurar.
   - **Comandos en la Paleta (`Ctrl+Shift+P`)**: `Monitor: Abrir Panel junto al Editor`, `Monitor: Configurar`, `Monitor: Encender / Apagar Widget Flotante`, `Monitor: Actualizar Cuotas Ahora` y `Monitor: Reglas de Reparto entre IAs`.

## Requisitos

- Google Antigravity (App / CLI `agy`) y/o Antigravity IDE.
- Python 3.9 o superior en el PATH (`python` o `python3`) con `psutil` y `Pillow` (`python -m pip install psutil Pillow`).
- Opcionales según lo que uses: Claude Code (`claude`), Codex CLI (`codex`), `google-colab-cli`, `opencode`, claves de OpenRouter y NVIDIA, cliente `ssh` y `git`.

## Instalación

Clona el repositorio y ejecuta el instalador de tu sistema (instala el plugin en `~/.gemini/config/plugins/claude-monitor` y empaqueta e instala la extensión `.vsix` en Antigravity IDE):

### Windows (PowerShell)

```powershell
git clone https://github.com/jorgebf92/claude-monitor.git
cd claude-monitor
powershell -ExecutionPolicy Bypass -File .\antigravity\install.ps1
```

### Linux / macOS

```bash
git clone https://github.com/jorgebf92/claude-monitor.git
cd claude-monitor
chmod +x ./antigravity/install.sh
./antigravity/install.sh
```

Si usas solo el plugin de agente sin la extensión visual del IDE, puedes pasar `-SkipIdeExtension` en PowerShell o instalar directamente la carpeta del repositorio en `~/.gemini/config/plugins/claude-monitor`.

## Primeros pasos

- En el chat de Antigravity o Antigravity IDE escribe `/monitor-antigravity` o pide: *«Abre el panel Monitor»* o *«Configura el plugin Monitor siguiendo CONFIGURAR.md»*.
- En Antigravity IDE pulsa el indicador `Monitor` en la barra de estado inferior o el icono de barras en la barra de actividad izquierda (si ya tenías el IDE abierto al instalar el `.vsix`, ejecuta `Developer: Reload Window` una vez).
- Para el widget flotante de escritorio, pulsa **🪟 Widget flotante** en el panel o pídelo en el chat.

## Seguridad y privacidad

- **Nunca pegues contraseñas, claves de API ni tokens en el chat.** Las claves opcionales de OpenRouter y NVIDIA se introducen directamente en la pestaña **⚙ Configurar** del panel (se guardan solo en tu equipo en `~/monitor-widget/.secrets_agy.json`) o con `opencode auth login -p nvidia` en tu terminal.
- **Seguridad al delegar:** un worktree o copia aislada facilita revisar el diff antes de aplicarlo, pero no constituye una frontera de seguridad del sistema operativo. Monitor lanza Antigravity con `--dangerously-skip-permissions` en los trabajos delegados a `gemini` / `agy_claude`; delega únicamente en proyectos e instrucciones de confianza.
