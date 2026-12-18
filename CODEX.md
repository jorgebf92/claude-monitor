# Usar Monitor con Codex

Monitor también incluye una integración para Codex: el recolector Python y el widget flotante son los mismos que usa Claude Code. Codex accede a ellos mediante un servidor MCP y la skill `monitor-codex`.

## Requisitos

- Codex con soporte para plugins y servidores MCP locales.
- Python 3.9 o superior disponible como `python` y el paquete `psutil`. Para la ventana flotante también hacen falta `Pillow` y `tkinter`.
- Windows es el sistema previsto para el widget; en Linux puede requerir `python3-tk`. La compatibilidad de la integración Codex en otras plataformas depende de las herramientas instaladas y del entorno local.
- Para consultar un servicio o delegar a él, hacen falta su sesión y, cuando corresponda, su CLI y configuración. Git se utiliza para aislar trabajos en repositorios Git.

Por ejemplo, en PowerShell, instala los paquetes para el Python que utilizará el plugin:

```powershell
python -m pip install psutil Pillow
```

## Instalación

Una vez que esta versión esté publicada en el repositorio, añade el marketplace e instala el plugin desde una terminal:

```powershell
codex plugin marketplace add jorgebf92/claude-monitor
codex plugin add monitor@monitor-codex
```

También puedes abrir `codex`, escribir `/plugins` y seleccionar Monitor en el marketplace `monitor-codex`. Abre una sesión nueva para que se carguen la skill y el servidor MCP. La disponibilidad de plugins locales depende de la versión y configuración de Codex.

Para probar cambios de una copia local antes de publicarlos, añade como origen la carpeta raíz del repositorio con `codex plugin marketplace add <ruta-al-repositorio>` y selecciona el mismo plugin en ese marketplace. Los cambios locales no estarán disponibles con la URL de GitHub hasta que se publiquen.

## Uso

En una sesión nueva, pide por ejemplo:

- «Usa Monitor para mostrar mis cuotas y el estado del equipo».
- «Diagnostica qué necesita Monitor».
- «Abre el widget flotante de Monitor» o «cierra el widget».
- «Muéstrame las opciones para delegar y los trabajos existentes».

El servidor MCP usa la biblioteca estándar de Python y expone las herramientas `monitor_consultar`, `monitor_control` y `monitor_trabajos`; la skill guía su uso. El recolector necesita los paquetes indicados arriba. El widget es una ventana independiente del escritorio. El panel integrado en el chat de Claude, sus botones y los comandos de Claude `/monitor` y `/widget` no se trasladan a Codex.

Antes de enviar trabajo a otra IA, aplicar o descartar cambios, revisa el alcance y los efectos de la operación; las acciones de trabajo con efectos requieren confirmación explícita. Los controles del widget pueden afectar a otras copias de Monitor que ya estén ejecutándose. Aplicar o descartar puede modificar archivos o borrar copias de trabajo. Las herramientas y servicios usados para delegar pueden requerir autenticación y consumir cuotas o generar costes según la cuenta y el modelo.

**Seguridad al delegar:** el worktree o la copia facilita revisar cambios, pero no es una barrera de seguridad. Según el proveedor y sus permisos, un agente externo puede ejecutar comandos o actuar fuera de la copia. En particular, Monitor lanza Antigravity con `--dangerously-skip-permissions`, que omite sus confirmaciones de permisos. Esto puede afectar archivos, servicios o recursos accesibles desde la cuenta que ejecuta el agente antes de aplicar el diff. Delega solo tareas y proyectos de confianza y revisa los permisos del proveedor.

## Datos y privacidad

Por defecto Monitor guarda su configuración, estado y trabajos en `~/monitor-widget/`. Puedes cambiar la carpeta con `MONITOR_DATOS` en el entorno del proceso que inicia Codex. El recolector consulta información del equipo, de los servicios configurados y, si corresponde, del VPS; la cuota de Codex se obtiene de los límites guardados en sus archivos de sesiones. Puede indicar «sin datos» si todavía no hay registros compatibles o los límites no están disponibles.

No pegues tokens ni contraseñas en el chat. Inicia sesión en cada proveedor por sus mecanismos habituales; las opciones de claves cifradas de Claude Code no se trasladan automáticamente a Codex. Revisa qué procesos y servicios habilitas antes de compartir resultados o registros.

## Diagnóstico

Pide «diagnostica Monitor» para revisar dependencias y fuentes disponibles. Si el servidor MCP no aparece, comprueba que el plugin esté instalado y habilitado, que `python --version` funcione en el entorno de Codex y abre una sesión nueva. Si falta `psutil` o `Pillow`, instálalos con el mismo intérprete que usa el servidor. Para consultar el estado y controlar el recolector directamente, el programa también acepta `python collector/widget.pyw --ctl diagnostico` desde la raíz del repositorio.

La documentación de instalación y uso de Claude Code permanece en [README.md](README.md) y [CONFIGURAR.md](CONFIGURAR.md).
