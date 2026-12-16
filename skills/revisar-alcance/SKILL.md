---
name: revisar-alcance
description: Revisa que un cambio (un diff propio o el de un trabajo delegado con el plugin Monitor) haga solo lo pedido, antes de aplicarlo. Úsala antes de aplicar_trabajo y antes de dar por buena cualquier edición de otra IA.
---

# Revisar el alcance antes de aplicar

Con el diff delante (`trabajo_diff(id)` para un trabajo delegado), lista cada archivo y cada cambio y clasifícalo:

| Archivo / cambio | ¿Lo pedía el encargo? | Si no, ¿por qué está? |
|---|---|---|
| … | sí / no | … |

## Reglas

1. Si más del **20 %** del diff es limpieza o mejora no pedida: no apliques. Descarta o vuelve a delegar con «solo lo pedido», o pregunta a la persona.
2. Código muerto encontrado de paso: se menciona, no se borra.
3. Refactor de algo que funciona: va aparte, no en este cambio.
4. Si el estilo del proyecto difiere del que prefiere el agente, manda el del proyecto.
5. Revisa también lo que no se ve a simple vista: BOM o cambio de finales de línea en archivos enteros, archivos generados (`__pycache__`, `dist/`), claves o rutas personales escritas en el código.

**Se aceptan sin preguntar:** imports o variables que el cambio dejó huérfanos, tests que el cambio obliga a actualizar, migraciones que el cambio necesita.

**Regla dura:** cada línea cambiada debe trazar al encargo. Si no puedes trazarla, ese cambio no se aplica.

## Resultado

Una línea: **aplicar**, **aplicar tras quitar X** (vuelve a delegar el ajuste) o **descartar**, con el motivo.
