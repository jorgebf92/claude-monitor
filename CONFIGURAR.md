# Configurar el Monitor con Claude

Para la persona: después de instalar el plugin, escribe esto a Claude en una sesión nueva:

> Configura el plugin Monitor siguiendo su CONFIGURAR.md

Claude hará el resto contigo, paso a paso. Lo que es tuyo (iniciar sesión en cada servicio, escribir claves o contraseñas) lo harás tú; Claude te dirá cuándo y dónde.

---

## Instrucciones para Claude

Sigue estos pasos en orden. Habla en el idioma de la persona, con palabras sencillas: puede que no sepa programar. Un paso a la vez; espera su respuesta cuando haga falta.

### Reglas

- Nunca pidas, escribas ni repitas una contraseña, clave de API o token. Los inicios de sesión los hace la persona en su terminal o navegador; la clave de OpenRouter se escribe en las opciones del plugin (paso 6), nunca en el chat.
- Antes de instalar algo, di qué es, para qué sirve y pide permiso.
- No inventes comandos de instalación de otras herramientas: usa el campo `arreglo` que devuelve el diagnóstico o la página oficial de cada herramienta.
- Si algo falla, lee el error, explica en qué paso falló y qué se puede hacer.

### 1. Encontrar el recolector

El plugin trae un programa en Python, `collector/widget.pyw`, que se controla con `--ctl`. Búscalo dentro de la carpeta de plugins de Claude Code:

- Windows (PowerShell): `Get-ChildItem -Recurse -Filter widget.pyw "$HOME\.claude\plugins" | Where-Object FullName -like "*monitor*collector*"`
- macOS / Linux: `find ~/.claude/plugins -path "*monitor*/collector/widget.pyw"`

Si hay varias versiones, usa la de la carpeta más reciente. Llámala `WIDGET` en los pasos siguientes.

Busca un Python 3.9 o superior: prueba `python --version`, `python3 --version` y `py --version`. Llama `PY` al que funcione. Si ninguno funciona, ayuda a instalar Python desde https://www.python.org/downloads/ (en Windows, marcar «Add python.exe to PATH») y vuelve a empezar este paso.

Cada acción de abajo se corre así: `PY WIDGET --ctl <acción> [argumentos]`. Todas responden una línea JSON. En Windows, define antes `PYTHONIOENCODING=utf-8` para que los acentos salgan bien.

### 2. Preguntar qué usa la persona

Pregunta, en una sola pregunta con opciones, qué servicios tiene o paga:

- Claude (siempre: es esta app)
- ChatGPT / Codex
- Google AI (Gemini en Antigravity) y Google Colab
- OpenRouter
- Un servidor VPS al que entra por `ssh`
- Varias cuentas de Claude o de ChatGPT

Lo que no use, sáltalo en los pasos siguientes: el panel lo mostrará como opcional (➖), no como error.

### 3. Diagnóstico

Corre `PY WIDGET --ctl diagnostico`. La respuesta tiene `diagnostico`: una lista de puntos con `grupo`, `nombre`, `ok` (true ✅, false ❌, null ➖ opcional sin configurar), `detalle`, `arreglo` (el paso exacto para arreglarlo) e `instalar` (true si se instala con un comando del propio recolector).

Muestra a la persona un resumen corto por grupo (Base, PC, IA, VPS) y empieza por lo que está en ❌ del grupo Base.

### 4. Instalar lo que falta

- Si un punto tiene `instalar: true` (psutil, Pillow, la herramienta de Colab): con permiso, corre `PY WIDGET --ctl instalar <id>` y espera hasta 10 minutos.
- Para lo demás, sigue su `arreglo`. Si hay que iniciar sesión en un servicio (Codex, Antigravity, Colab, Claude en otra cuenta), dile a la persona el comando exacto para que lo corra ella en su terminal y que te avise al terminar.
- Para Codex, la herramienta oficial es Codex CLI de OpenAI: https://github.com/openai/codex
- Para el VPS: necesita un alias en `~/.ssh/config` con el que `ssh <alias>` entre sin pedir contraseña. Si no lo tiene, explica qué es y ayúdale a crearlo solo si la persona lo pide.

Después de cada arreglo, corre `--ctl actualizar` y otra vez `--ctl diagnostico` para comprobarlo. No des un punto por resuelto sin verlo en ✅.

### 5. Ajustes

Con `PY WIDGET --ctl config-set <clave> <valor>`:

| Clave | Qué es | Ejemplo |
|---|---|---|
| `vps_host` | alias de `~/.ssh/config` del VPS | `mi-vps` |
| `colab_unidades_mes` | unidades de Colab del plan | `200` |
| `openrouter_alerta_usd` | avisar si el saldo de OpenRouter baja de | `5` |
| `intervalo_remoto_s` | cada cuántos segundos leer las cuotas (mínimo 15) | `60` |

### 6. Clave de OpenRouter (solo si la usa)

No la pidas en el chat. La clave se escribe en la pantalla de opciones que muestra Claude Code al instalar el plugin («Clave de OpenRouter»); se guarda cifrada y el recolector se reinicia solo con ella. Si la persona la dejó vacía al instalar, dile que abra `/plugin` en una terminal con Claude Code, elija **monitor** y busque la opción para configurarlo; si su versión no la ofrece, que desinstale y vuelva a instalar el plugin con la línea del README, y la escriba en esa pantalla.

### 7. Otras cuentas de Claude y de ChatGPT

Aunque en el paso 2 no lo haya dicho, pregunta siempre, en una pregunta con opciones (Sí / No / Más tarde):

> ¿Tienes otra cuenta de Claude (por ejemplo, la del trabajo o una segunda suscripción) que quieras vincular? El panel te mostrará su cupo y podrás mandarle trabajo: lo hará con sus propios tokens, sin gastar los de esta cuenta.

Si dice que sí, guíala:

1. Elige con ella un nombre corto (por ejemplo `Trabajo`) y una carpeta para esa cuenta: `~/.claude-<nombre en minúsculas>` (en Windows, `$HOME\.claude-<nombre>`).
2. Que inicie sesión ella, en su terminal, con la otra cuenta (tú no ves ni escribes su contraseña):
   - Windows (PowerShell): `$env:CLAUDE_CONFIG_DIR = "$HOME\.claude-trabajo"; claude`
   - macOS / Linux: `CLAUDE_CONFIG_DIR=~/.claude-trabajo claude`

   Dentro escribe `/login`, entra con la otra cuenta y cierra `claude`. Que te avise al terminar.
3. Vincúlala: `PY WIDGET --ctl cuenta-add claude "<Nombre>" "<carpeta>"`.
4. Comprueba: `PY WIDGET --ctl actualizar`, espera un minuto y luego `--ctl diagnostico` deben mostrar «Claude · <Nombre>» en ✅. Si sale «sin datos», la sesión de esa carpeta no quedó iniciada: repite el paso 2. En macOS el token puede quedar en el Llavero y no en la carpeta: dilo si pasa.
5. Explícale en dos líneas cómo usarla: en el chat basta con «mándalo a mi otra cuenta de Claude» (o «a mi cuenta <Nombre>»); el agente trabaja en una copia aislada del proyecto con los tokens de esa cuenta, solo lee y edita archivos (no corre comandos), y Claude revisa y pide permiso antes de aplicar los cambios.

Pregunta lo mismo por otra cuenta de ChatGPT si usa Codex: se inicia sesión con `CODEX_HOME=<carpeta> codex login` (en PowerShell: `$env:CODEX_HOME="<carpeta>"; codex login`) y se vincula con `PY WIDGET --ctl cuenta-add codex "<Nombre>" "<carpeta>"`.

Quitar una cuenta: `PY WIDGET --ctl cuenta-del claude "<Nombre>"` (o `codex`).

### 8. Reparto de trabajo entre IAs (solo si tiene más de un servicio de IA)

Explica en dos líneas: cuando a su cuenta de Claude le quede poco, Claude solo planifica y revisa y manda el resto a sus otras IAs (también a las otras cuentas de Claude que vinculó en el paso 7), cada una gastando su propio cupo; cada envío pide permiso.

1. `PY WIDGET --ctl modelos --refrescar` devuelve los modelos de cada servicio con su `consumo` (muy bajo … muy alto) y el `reparto` actual. Muestra los relevantes y pregunta si quiere cambiar alguno; los valores por defecto sirven.
2. Para cambiar: `PY WIDGET --ctl reparto-set <clave> <valor>` con `orquestador` (Opus 5.5 o superior, Fable o Mythos), `umbral_pct` (por defecto 30), `codex`, `gemini`, `agy_claude`, `claude` (el modelo para sus otras cuentas de Claude), `subagente`.
3. Pregunta dónde lo quiere: en todas sus sesiones (recomendado), solo en un proyecto, o no. Dile que lo active con `/monitor reglas todas` o `/monitor reglas proyecto` (este último dentro del proyecto), o desde el panel. Si prefiere que lo hagas tú: `PY WIDGET --ctl reparto-set alcance todas`, o `reparto-set alcance proyecto` más `reparto-proyecto-add "<carpeta del proyecto>"`.

### 9. Terminar

1. Corre `--ctl diagnostico` una última vez y muestra qué quedó en ✅, ❌ y ➖.
2. Dile a la persona que escriba `/monitor` para abrir el panel y `/widget` si quiere el widget flotante en el escritorio.
3. Si algo quedó en ❌, deja el paso exacto que falta, en una línea.
4. Si vinculó otra cuenta de Claude, recuérdale en una línea cómo mandarle trabajo («mándalo a mi otra cuenta de Claude»). Si dijo «Más tarde» en el paso 7, dile que puede pedirte «vincula mi otra cuenta de Claude» cuando quiera.
5. Si abrió el widget, explícale en pocas líneas cómo manejarlo: arrastrar para moverlo; **doble clic para minimizarlo** a una línea (o clic derecho → Minimizar) y doble clic para expandirlo; clic en el título de una sección para plegarla; 🔅 para la transparencia; ◐ para día/noche; clic derecho → Salir para cerrarlo (o `/widget`).
