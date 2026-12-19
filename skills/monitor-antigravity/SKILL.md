---
name: monitor-antigravity
description: Solo en Google Antigravity y Antigravity IDE con el plugin Monitor activo: abre el panel interactivo (monitor_panel), configura diagnósticos y modelos (vista setup / CONFIGURAR.md), controla el widget flotante (monitor_widget), ajusta reglas de reparto (monitor_reglas) y gestiona cuentas (monitor_cuentas).
---

# Monitor para Google Antigravity y Antigravity IDE

Esta skill es exclusivamente para **Google Antigravity** (App de escritorio, CLI `agy`) y **Antigravity IDE**. En Claude Code utiliza el mod original (`/monitor`, `/widget`) y en Codex utiliza `monitor-codex`.

## Herramientas MCP principales (`claude-monitor_monitor`)

1. **Panel interactivo (`monitor_panel`)**:
   - Para abrir el Monitor en vivo (`vista: "datos"`): renderiza la MCP App `ui://monitor/app.html` en el panel lateral (`aux_pane`) o en el chat, actualizándose sola cada 5 segundos sin gastar tokens.
   - Para abrir la configuración y el diagnóstico (`vista: "setup"`): muestra cada fuente con ✅ / ❌ / ➖, botones para instalar paquetes (`psutil`, `Pillow`, `colab`, `riva`), campos para guardar localmente claves opcionales de OpenRouter y NVIDIA (`~/monitor-widget/.secrets_agy.json`), selector de modelos/reparto y cuentas extra.

2. **Widget flotante de escritorio (`monitor_widget`)**:
   - Pasa `estado: "on"`, `"off"` o `"toggle"` para controlar la ventana siempre visible en el escritorio.

3. **Alcance del reparto (`monitor_reglas`) y cuentas (`monitor_cuentas`, `monitor_config`)**:
   - Ajusta el alcance (`"todas"`, `"proyecto"`, `"sesion"`, `"off"` o `"estado"`), lista o vincula cuentas extra de Claude y Codex, o guía paso a paso la puesta a punto siguiendo `CONFIGURAR.md`.
   - En Antigravity tu sesión anfitriona consume cuota de Google Antigravity, por lo que **también puedes delegar a la cuenta `principal` de Claude Code (`~/.claude`)** además de las cuentas extra.

## Seguimiento obligatorio y seguridad

- **Seguimiento obligatorio**: al usar `delegar` o `continuar_trabajo`, mantén la responsabilidad del encargo hasta entregar el resultado. Consulta su avance con `trabajos(id)` (usando la herramienta `schedule` si necesitas esperar unos segundos sin correr `sleep` en terminal), revisa `trabajo_diff(id)` con la skill `revisar-alcance` y no cierres el turno con trabajos en ejecución salvo petición expresa de segundo plano.
- **Privacidad de credenciales**: nunca pidas ni imprimas contraseñas, tokens o claves API en el chat. Indica al usuario que las escriba directamente en la pestaña **Configurar** del panel Monitor o mediante el inicio de sesión oficial de cada proveedor (`opencode auth login -p nvidia`, `claude`, `codex login`, `agy`).
