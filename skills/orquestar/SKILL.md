---
name: orquestar
description: Orquesta una tarea grande repartiéndola entre tus IAs (Codex, Gemini, Claude en Antigravity) con la herramienta delegar del plugin Monitor, en copias aisladas y sin que se pisen; tú planificas y revisas. Úsala para una épica o una tarea de varios archivos, sola o con /loop para trabajo nocturno.
---

# Orquestar con delegar

Tú coordinas y revisas; el volumen lo hacen otras IAs con **su** cupo, no el tuyo. La tarea a orquestar es el argumento; si no hay argumento, pregunta cuál.

## Antes de empezar

1. Comprueba que existen las herramientas `delegar`, `trabajos`, `trabajo_diff`, `aplicar_trabajo` y `descartar_trabajo` (del plugin Monitor). Si no están, dilo y haz la tarea con subagentes normales, aplicando igual las reglas de abajo.
2. Llama a `opciones_delegar`: te da las IAs instaladas, sus cuentas con el cupo que les queda y sus modelos con el consumo.

### Preguntar cuenta y modelo
Después del diagnóstico, cuando ya sabes qué trabajos vas a lanzar, **pregunta a la persona con qué cuenta y modelo corre cada uno**, en una sola pregunta con opciones (AskUserQuestion), una por trabajo (hasta 4; si son más, agrúpalos por IA):
- En la pregunta, nombra el trabajo y los archivos que tocará.
- Cada opción es una IA, con cuenta y modelo: «Codex · cuenta trabajo · gpt-5.5 (consumo medio) · quedan 80 % 5 h / 60 % semana».
- Pon primero, como recomendada, la de más cupo con el modelo elegido en /monitor setup.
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
- Al terminar: resumen de lo aplicado (trabajo, IA, minutos, archivos) y lo descartado.
