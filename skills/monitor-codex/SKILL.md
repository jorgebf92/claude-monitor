---
name: monitor-codex
description: Solo en Codex y con las herramientas MCP de Monitor disponibles: consulta cuotas, controla el widget flotante y revisa trabajos.
---

# Monitor para Codex

Esta skill es exclusivamente para Codex. En Claude Code utiliza el plugin y sus instrucciones originales. En Codex usa las herramientas MCP `monitor_consultar`, `monitor_control` y `monitor_trabajos` según la solicitud. Consulta sus descripciones y parámetros antes de llamarlas. Si no están disponibles, comunica que el servidor MCP no se cargó y pide revisar la instalación en una sesión local nueva; no inventes resultados.

Para mostrar cuotas o estado, consulta Monitor y distingue los datos disponibles de los que no pudieron leerse. Si los datos no están disponibles o están desactualizados, informa del error y explica cómo actualizar el recolector. No presentes estimaciones ni fuentes ausentes como datos reales.

El widget es una ventana flotante independiente; el panel y los comandos `/monitor` y `/widget` del plugin de Claude no son parte de la interfaz de Codex. Para abrir, cerrar o actualizar el widget utiliza `monitor_control` con la acción que describa la herramienta. Aclara cualquier error de dependencias o de entorno gráfico.

Para listar y revisar trabajos y sus diffs, usa `monitor_consultar`; para estimar o modificar trabajos, usa `monitor_trabajos` según los parámetros que exponga. Antes de delegar trabajo, aplicar cambios o descartar copias, comprueba que el usuario haya autorizado esa operación concreta; si ya lo hizo, no vuelvas a pedir confirmación. Si la herramienta requerida no está disponible, dilo sin simular la operación. No ejecutes comandos destructivos para sustituir funciones ausentes.

No pidas que el usuario pegue contraseñas, claves API ni tokens en el chat. Nunca imprimas ni transmitas credenciales; indica que use los mecanismos locales de configuración de cada proveedor. Antes de instalar dependencias, iniciar sesión o cambiar la configuración, explica la acción; respeta la autorización ya dada.
