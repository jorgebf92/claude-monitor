# Conector Monitor IA & Reparto (`claude-monitor`) para Antigravity

Este plugin integra `claude-monitor` de forma nativa en Google Antigravity y Antigravity IDE mediante el servidor MCP `claude-monitor_monitor` y su interfaz interactiva (`ui://monitor/app.html`).

## Uso de herramientas del Monitor

- **Abrir el panel Monitor (`/monitor-antigravity` o consultas sobre cuotas, PC o VPS)**: llama a `monitor_panel` (`vista: "datos"`). Renderiza el panel interactivo en el panel lateral (`aux_pane`) o en el chat y se actualiza solo cada 5 segundos sin gastar tokens.
- **Configuración y diagnóstico (`/monitor setup` o configurar)**: llama a `monitor_panel` con `vista: "setup"` para abrir el asistente visual interactivo, o sigue `CONFIGURAR.md` / `monitor-antigravity` para guiar al usuario paso a paso.
- **Widget flotante de escritorio (`/widget`)**: llama a `monitor_widget` (`estado: "toggle"`, `"on"` u `"off"`).
- **Alcance del reparto (`/monitor reglas`)**: llama a `monitor_reglas` con `alcance` (`"todas"`, `"proyecto"`, `"sesion"`, `"off"` o `"estado"`).
- **Cuentas extra (`/monitor cuenta` / `/monitor cuentas`)**: llama a `monitor_cuentas`.
- **Seguimiento obligatorio al delegar**: cuando uses `delegar` o `continuar_trabajo`, mantén la responsabilidad del trabajo hasta revisar `trabajos(id)` y `trabajo_diff(id)` y entregar el resultado; no cierres el turno dejando un trabajo corriendo salvo que el usuario haya pedido expresamente ejecución en segundo plano (usa `schedule` para esperar y volver a consultar sin `sleep` en terminal).
- **Seguridad de credenciales**: nunca pidas claves de API (OpenRouter, NVIDIA) ni contraseñas en el chat. Indica al usuario que las guarde en la vista **Configurar** del panel Monitor (se guardan localmente en `~/monitor-widget/.secrets_agy.json`) o con `opencode auth login -p nvidia` en su terminal.
