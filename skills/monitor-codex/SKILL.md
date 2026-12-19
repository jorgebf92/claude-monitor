---
name: monitor-codex
description: Solo en Codex y con las herramientas MCP de Monitor disponibles: consulta cuotas, controla el widget flotante y revisa trabajos.
---

# Monitor para Codex

Esta skill es exclusivamente para Codex. En Claude Code utiliza el plugin y sus instrucciones originales. En Codex usa las herramientas MCP `monitor_consultar`, `monitor_control` y `monitor_trabajos` según la solicitud. Consulta sus descripciones y parámetros antes de llamarlas. Si no están disponibles, comunica que el servidor MCP no se cargó y pide revisar la instalación en una sesión local nueva; no inventes resultados.

Para mostrar cuotas o estado, consulta Monitor y distingue los datos disponibles de los que no pudieron leerse. Si los datos no están disponibles o están desactualizados, informa del error y explica cómo actualizar el recolector. No presentes estimaciones ni fuentes ausentes como datos reales.

El widget es una ventana flotante independiente; el panel y los comandos `/monitor` y `/widget` del plugin de Claude no son parte de la interfaz de Codex. Para abrir, cerrar o actualizar el widget utiliza `monitor_control` con la acción que describa la herramienta. Aclara cualquier error de dependencias o de entorno gráfico.

Para listar y revisar trabajos y sus diffs, usa `monitor_consultar`; para estimar o modificar trabajos, usa `monitor_trabajos` según los parámetros que exponga. Antes de delegar trabajo, aplicar cambios o descartar copias, comprueba que el usuario haya autorizado esa operación concreta; si ya lo hizo, no vuelvas a pedir confirmación. Si la herramienta requerida no está disponible, dilo sin simular la operación. No ejecutes comandos destructivos para sustituir funciones ausentes.

Al delegar, mantén la responsabilidad del trabajo hasta entregar el resultado: consulta periódicamente su estado mientras el turno siga activo, comunica avances cuando corresponda y, al terminar, revisa los archivos y verifica el resultado antes de presentarlo. No cierres el turno dejando un trabajo en ejecución solo para que la persona tenga que preguntar después, salvo que haya pedido expresamente trabajo en segundo plano. Si no puedes mantener el seguimiento o recibir avisos, explica la limitación y el estado real; no prometas una notificación automática que no esté configurada.

No pidas que el usuario pegue contraseñas, claves API ni tokens en el chat. Nunca imprimas ni transmitas credenciales; indica que use los mecanismos locales de configuración de cada proveedor. Antes de instalar dependencias, iniciar sesión o cambiar la configuración, explica la acción; respeta la autorización ya dada.
