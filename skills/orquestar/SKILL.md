---
name: orquestar
description: Orquesta una tarea grande repartiéndola entre tus IAs (Codex, Gemini, Claude en Antigravity, tus otras cuentas de Claude, opencode con NVIDIA) con la herramienta delegar del plugin Monitor, en copias aisladas y sin que se pisen; tú planificas y revisas. Úsala para una épica o una tarea de varios archivos, sola o con /loop para trabajo nocturno.
---

# Orquestar con delegar

Tú coordinas y revisas; el volumen lo hacen otras IAs con **su** cupo, no el tuyo. La tarea a orquestar es el argumento; si no hay argumento, pregunta cuál.

## Seguimiento obligatorio

El orquestador conserva la responsabilidad de cada encargo hasta revisar y entregar su resultado. Mientras el turno siga activo, consulta periódicamente el estado de los trabajos, comunica avances cuando corresponda y continúa con la revisión y verificación cuando terminen. No cierres el turno con trabajos en ejecución esperando que la persona vuelva a preguntar, salvo que haya pedido expresamente trabajo en segundo plano. Si no puedes mantener el seguimiento o recibir avisos, explica la limitación y el estado real; no prometas una notificación automática que no esté configurada. En un loop, conserva estas obligaciones entre iteraciones y no presentes como terminado un trabajo que siga en ejecución.

## Antes de empezar

1. Comprueba que existen las herramientas `delegar`, `estimar_cupo`, `continuar_trabajo`, `trabajos`, `trabajo_diff`, `aplicar_trabajo` y `descartar_trabajo` (del plugin Monitor). Si no están, dilo y haz la tarea con subagentes normales, aplicando igual las reglas de abajo.
2. Llama a `opciones_delegar`: te da las IAs instaladas, sus cuentas con el cupo que les queda y sus modelos con el consumo.

### ¿Alcanza el cupo?
Después del diagnóstico, cuando ya sabes qué trabajos vas a lanzar, llama a `estimar_cupo` para cada uno con su IA, cuenta, modelo, encargo y archivos **en orden de prioridad**. Devuelve cuánto gastará (probable y alto, en puntos de las ventanas de 5 h y semana), lo que queda y `alcanza`:
- **sí**: sigue.
- **justo** o **no**: divide el trabajo. Delega ahora solo los archivos de `ahora`, con un encargo que diga que el resto se hace aparte. Lo de `despues` va a una cuenta de `el_resto_cabe_en` (otro trabajo, otra IA) o queda para cuando reinicie la ventana que limita (`ventana_que_limita.reinicia`). Si `ahora` está vacío, ni un archivo cabe: parte el encargo en pasos más chicos o usa otra cuenta.
- Varios trabajos en la misma cuenta suman: que la suma de sus estimaciones altas quepa en lo que queda.

La estimación mejora sola: cada trabajo anota lo que gastó de verdad y las siguientes se calculan con eso (`base` dice de dónde sale). Al principio es gruesa: dilo si la decisión depende de ella.

**Plan sin calibrar.** Si la estimación trae `sin_calibrar`, los % salen de valores de arranque medidos en planes de 20 USD, no del plan de esa cuenta: con un plan más chico se queda corta y el trabajo puede cortarse a medias. Antes del trabajo grande, delega uno pequeño (1-2 archivos, una parte real de la tarea) en esa cuenta, espera a que termine y vuelve a estimar. Codex se calibra con el historial de sus sesiones; Antigravity y tus otras cuentas de Claude, sumando lo que bajó el cupo en tus trabajos.

**Otra cuenta de Claude** (ia `claude`): su cupo es aparte del de esta sesión (si estás orquestando desde Antigravity o Codex, también puedes usar `cuenta: "principal"` para delegar a tu cuenta principal de Claude Code `~/.claude`). Su agente solo lee y edita archivos, no corre comandos: dale encargos de código o redacción, no los que necesitan instalar o probar; los tests los corres tú al revisar.

**opencode** (ia `opencode`, modelo `proveedor/modelo`): sin cupo que estimar; los modelos gratis (NVIDIA y los `-free`) no tienen tope de tokens. Como la otra cuenta de Claude, solo lee y edita. Rinde menos que Codex o Claude: dale tareas acotadas con instrucciones precisas y revísalas con más cuidado. NVIDIA limita a unas 40 peticiones por minuto y a veces está saturado (503): el trabajo queda en sin_cupo y se continúa con el mismo modelo en unos minutos o con otro.

### Preguntar cuenta y modelo
Con eso, **pregunta a la persona con qué cuenta y modelo corre cada uno**, en una sola pregunta con opciones (`AskUserQuestion` en Claude Code, `ask_question` en Antigravity), una por trabajo (hasta 4; si son más, agrúpalos por IA):
- En la pregunta, nombra el trabajo y los archivos que tocará.
- Cada opción es una IA, con cuenta, modelo y lo que gastaría: «Codex · cuenta trabajo · gpt-5.5 (consumo medio) · gastaría ~2 % de la semana (hasta 6 %) · quedan 80 % 5 h / 60 % semana».
- Si en esa cuenta no alcanza, dilo en la opción y cómo se dividiría: «solo cabe 60 %: README y trabajos.py ahora, widget.pyw a Gemini».
- Pon primero, como recomendada, una donde alcance entero con el modelo elegido en /monitor setup; entre esas, la de más cupo.
- No ofrezcas una cuenta con 0 % en su ventana de 5 h.

Si la persona ya dijo cuenta y modelo en esta conversación, no vuelvas a preguntar. Con /loop sin nadie que responda, usa lo que eligió la última vez y, si no eligió nada, lo recomendado; dilo en el reporte. Si una responde «usage limit», pasa a la siguiente con cupo y avisa.

## Fases

| Fase | Quién | En paralelo |
|---|---|---|
| 1. Diagnóstico | tú | — |
| 2. Cambios de base (esquema, migraciones, configuración compartida) | 1 trabajo delegado | nunca en paralelo con nada |
| 3. Implementación | 2-3 trabajos delegados | solo si sus archivos no se cruzan |
| 4. Revisión y verificación | tú | — |
| 5. Documentación | 1 trabajo delegado (Gemini sirve bien para redactar) | — |

### 1. Diagnóstico (tú, breve)
Lee lo necesario para entender el cambio. Si hay grafo de conocimiento o memoria disponibles, úsalos antes de leer archivos. Define los contratos (funciones, endpoints, tablas, props) y **la lista de archivos de cada trabajo**. Dos trabajos nunca comparten archivo; si lo hacen, uno espera a la siguiente ola.

### 2 y 3. Delegar
Un `delegar` por trabajo, con la **ia**, la **cuenta** y el **modelo** elegidos, y:
- **encargo** completo: el agente no ve esta conversación. Incluye el contrato, el criterio de éxito, cómo correr los tests, «UTF-8 sin BOM», y que termine con el reporte de abajo.
- **archivos**: los que toca **y los auxiliares** que necesite (`__init__.py`, configuración, fixtures, tipos). Lo que no reserves, el agente no lo crea.
- Máximo 3 trabajos a la vez. Si `delegar` rechaza por choque de reserva, ese trabajo va en la ola siguiente.

### 4. Revisar cada trabajo (de uno en uno)
1. `trabajos(id)`: estado, archivos cambiados y `fuera_de_reserva`. Si tocó algo fuera de su reserva, no lo apliques sin entender por qué.
2. `trabajo_diff(id)` y la skill **monitor:revisar-alcance**: cada línea debe trazar al encargo.
3. Si pasa: `aplicar_trabajo(id)` (pide permiso a la persona) y corre los tests y el typecheck del proyecto. Si fallan, delega el arreglo a la misma IA con el error exacto, o arréglalo tú si es pequeño.
4. Si no pasa: `descartar_trabajo(id)` y vuelve a delegar con un encargo más preciso.
5. Si quedó en **sin_cupo** (se cortó por falta de cupo), no lo descartes: lo hecho sigue en su copia. Estima lo que falta en otra cuenta con `estimar_cupo`, pregunta a la persona con cuál seguir (como al delegar) y llama a `continuar_trabajo(id, ia, cuenta)`. El nuevo agente ve lo hecho y termina lo que falta; después se revisa como cualquier trabajo. Con /loop sin nadie que responda, sigue con la cuenta recomendada y dilo en el reporte.

Nunca apliques dos trabajos sin correr los tests entre uno y otro.

## Reporte que pides a cada agente

```markdown
## Reporte
**Estado**: completado | parcial | bloqueado
### Hecho
- cambio real, con archivo:línea
### Verificado
- comando → resultado; lo que no se pudo verificar y por qué
### Pendiente
- lo que falta o necesita otro archivo fuera de la reserva
### Riesgos
- lo que olió mal
```

## Con /loop

- Cada turno avanza una fase. Los trabajos corren en segundo plano: en el turno siguiente, `trabajos` para ver cuáles terminaron.
- Una decisión real de producto: para el loop y pregunta.
- Una fase que falla dos veces: para el loop y reporta.
- Al terminar: resumen de lo aplicado (trabajo, IA, minutos, archivos, cupo gastado frente a lo estimado) y lo descartado, y lo que quedó para después por falta de cupo, con cuándo reinicia.
