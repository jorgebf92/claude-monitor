# Configurar el Monitor con Claude

Para la persona: después de instalar el plugin, escribe esto a Claude en una sesión nueva:

> Configura el plugin Monitor siguiendo su CONFIGURAR.md

Claude hará el resto contigo, paso a paso. Lo que es tuyo (iniciar sesión en cada servicio, escribir claves o contraseñas) lo harás tú; Claude te dirá cuándo y dónde.

---

## Instrucciones para Claude

Sigue estos pasos en orden. Habla en el idioma de la persona, con palabras sencillas: puede que no sepa programar. Un paso a la vez; espera su respuesta cuando haga falta.

### Reglas

- Nunca pidas, escribas ni repitas una contraseña, clave de API o token. Los inicios de sesión los hace la persona en su terminal o navegador; las claves de OpenRouter y de NVIDIA se escriben en las opciones del plugin (paso 6), nunca en el chat.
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
- NVIDIA (modelos gratis, con opencode)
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

### 6. Claves de OpenRouter y de NVIDIA (solo si las usa)

No la pidas en el chat. La clave se escribe en la pantalla de opciones que muestra Claude Code al instalar el plugin («Clave de OpenRouter»); se guarda cifrada y el recolector se reinicia solo con ella. Si la persona la dejó vacía al instalar, dile que abra `/plugin` en una terminal con Claude Code, elija **monitor** y busque la opción para configurarlo; si su versión no la ofrece, que desinstale y vuelva a instalar el plugin con la línea del README, y la escriba en esa pantalla.

La de NVIDIA: si no tiene, ofrécela siempre: es gratis y da modelos sin tope de tokens. Se crea en build.nvidia.com/settings/api-keys (inicia sesión con una cuenta de NVIDIA). Para delegarle trabajo hace falta opencode: `npm i -g opencode-ai` (pide permiso antes de instalarlo). La forma más simple de guardar la clave: que la persona corra en su terminal `opencode auth login -p nvidia` y la pegue ahí. Sirve para opencode y el Monitor la lee de ahí sin reiniciar. También vale la opción del plugin «Clave de NVIDIA». Con la clave puesta, el diagnóstico muestra «NVIDIA · N modelos» y una vez al día el recolector prueba qué modelos responden. Sin opencode solo verá la fila, sin poder delegarle. Con la clave también funcionan las herramientas `transcribir` (audio o video a texto, sin instalar nada; para mp4 y otros formatos hace falta `ffmpeg`) y `hablar` (texto a voz). `hablar` necesita «Voz con NVIDIA» en el diagnóstico: su botón Instalar crea `~/tools/riva-tts` con `nvidia-riva-client` (pide permiso antes: es una descarga). Va aparte porque trae protobuf y grpcio nuevos que pueden romper otros paquetes del Python de la persona.

### 7. Otras cuentas de Claude y de ChatGPT

Aunque en el paso 2 no lo haya dicho, pregunta siempre, en una pregunta con opciones (Sí / No / Más tarde):

> ¿Tienes otra cuenta de Claude con plan de pago (Pro, Max o superior: por ejemplo, la del trabajo o una segunda suscripción) que quieras vincular? El panel te mostrará su cupo y podrás mandarle trabajo: lo hará con sus propios tokens, sin gastar los de esta cuenta. Una cuenta gratuita no sirve: Claude Code no la deja iniciar sesión.

Si dice que no (o solo tiene una cuenta gratuita), no insistas y ofrécele lo que ya tiene para ahorrar su cupo de Claude, según lo que usa (paso 2):

- **Claude en Antigravity** (si tiene el plan de Google): son modelos de Claude (Sonnet, Opus) que gastan el cupo de Google, no el de su cuenta de Claude. Es lo más parecido a una segunda cuenta de Claude. Se le pide a Claude «mándalo a Claude de Antigravity».
- **Codex** (si tiene ChatGPT) y **Gemini en Antigravity**: «mándalo a Codex», «mándalo a Gemini».
- **NVIDIA con opencode** (gratis, paso 6): «mándalo a NVIDIA». Sin tope de tokens, pero rinden menos que Claude: para tareas acotadas.
- Con el reparto activo (paso 8), Claude los usa solo cuando a su cuenta le quede poco, pidiendo permiso en cada envío.

Si más adelante consigue otra cuenta de pago, le basta con escribir `/monitor cuenta <Nombre>`.

Si dice que sí, guíala:

1. Avísale que esa otra cuenta necesita un plan de pago de Claude (Pro, Max o superior): con una cuenta gratuita, al iniciar sesión Claude Code muestra «Elige un plan para usar Claude Code» y no se puede vincular. Elige con ella un nombre de una palabra (por ejemplo `Trabajo`).
2. Dile que escriba `/monitor cuenta <Nombre>` (ej.: `/monitor cuenta Trabajo`). Se abre una ventana de terminal con Claude Code para esa cuenta (carpeta `~/.claude-<nombre>`): que siga sus pasos e inicie sesión con su OTRA cuenta (si no se lo pide, que escriba `/login`) y cierre la ventana. El Monitor la vincula solo y avisa «Cuenta <Nombre> vinculada». Tú no ves ni escribes su contraseña.
   - Si no se abrió la ventana, el comando muestra la línea para pegar en una terminal; el resto funciona igual.
   - Sin el comando (o si prefiere hacerlo a mano): que inicie sesión con `$env:CLAUDE_CONFIG_DIR = "$HOME\.claude-trabajo"; claude` (PowerShell) o `CLAUDE_CONFIG_DIR=~/.claude-trabajo claude` (macOS / Linux), y vincúlala tú con `PY WIDGET --ctl cuenta-add claude "<Nombre>" "<carpeta>"`.
3. Comprueba: `/monitor cuentas` debe listarla con su cupo, o `PY WIDGET --ctl diagnostico` mostrar «Claude · <Nombre>» en ✅ (espera un minuto tras vincularla). Si sale «sin datos», la sesión no quedó iniciada: que repita `/monitor cuenta <Nombre>`.
4. Explícale en dos líneas cómo usarla: en el chat basta con «mándalo a mi otra cuenta de Claude» (o «a mi cuenta <Nombre>»); el agente trabaja en una copia aislada del proyecto con los tokens de esa cuenta, solo lee y edita archivos (no corre comandos), y Claude revisa y pide permiso antes de aplicar los cambios.

Pregunta lo mismo por otra cuenta de ChatGPT si usa Codex: se inicia sesión con `CODEX_HOME=<carpeta> codex login` (en PowerShell: `$env:CODEX_HOME="<carpeta>"; codex login`) y se vincula con `PY WIDGET --ctl cuenta-add codex "<Nombre>" "<carpeta>"`.

Quitar una cuenta: `/monitor cuenta quitar <Nombre>`, o `PY WIDGET --ctl cuenta-del claude "<Nombre>"` (o `codex`).

### 8. Reparto de trabajo entre IAs (solo si tiene más de un servicio de IA)

Explica en dos líneas: cuando a su cuenta de Claude le quede poco, Claude solo planifica y revisa y manda el resto a sus otras IAs (también a las otras cuentas de Claude que vinculó en el paso 7), cada una gastando su propio cupo; cada envío pide permiso.

1. `PY WIDGET --ctl modelos --refrescar` devuelve los modelos de cada servicio con su `consumo` (muy bajo … muy alto) y el `reparto` actual. Muestra los relevantes y pregunta si quiere cambiar alguno; los valores por defecto sirven.
2. Para cambiar: `PY WIDGET --ctl reparto-set <clave> <valor>` con `orquestador` (Opus 5.5 o superior, Fable o Mythos), `umbral_pct` (por defecto 30), `codex`, `gemini`, `agy_claude`, `claude` (el modelo para sus otras cuentas de Claude), `opencode` (`proveedor/modelo`; vacío = el modelo gratis más rápido, NVIDIA primero), `subagente`. Los modelos de opencode que cobran por uso vienen apagados: se encienden con `PY WIDGET --ctl config-set opencode_pago true`, solo si la persona lo pide.
3. Pregunta dónde lo quiere: en todas sus sesiones (recomendado), solo en un proyecto, o no. Dile que lo active con `/monitor reglas todas` o `/monitor reglas proyecto` (este último dentro del proyecto), o desde el panel. Si prefiere que lo hagas tú: `PY WIDGET --ctl reparto-set alcance todas`, o `reparto-set alcance proyecto` más `reparto-proyecto-add "<carpeta del proyecto>"`.

### 9. Terminar

1. Corre `--ctl diagnostico` una última vez y muestra qué quedó en ✅, ❌ y ➖.
2. Dile a la persona que escriba `/monitor` para abrir el panel y `/widget` si quiere el widget flotante en el escritorio.
3. Si algo quedó en ❌, deja el paso exacto que falta, en una línea.
4. Si vinculó otra cuenta de Claude, recuérdale en una línea cómo mandarle trabajo («mándalo a mi otra cuenta de Claude»). Si dijo «Más tarde» en el paso 7, dile que cuando quiera escriba `/monitor cuenta <Nombre>`.
5. Déjale esta chuleta de comandos, solo con las filas que le sirven según lo que usa (paso 2):

   | Comando o frase | Para qué |
   |---|---|
   | `/monitor` | Abrir o cerrar el panel con el PC, las cuotas de IA y el VPS |
   | `/monitor setup` | Revisar qué falta (✅ / ❌ / ➖), elegir modelos y cuentas |
   | `/widget` | Encender o apagar el widget flotante de escritorio |
   | `/monitor reglas todas` · `proyecto` · `sesion` · `off` | Dónde vale el reparto de trabajo entre IAs |
   | `/monitor cuenta <Nombre>` | Vincular otra cuenta de Claude con plan de pago |
   | `/monitor cuentas` | Ver las cuentas extra y lo que les queda |
   | `/monitor cuenta quitar <Nombre>` | Desvincular una cuenta extra |
   | `/monitor:orquestar <tarea>` | Repartir una tarea grande entre sus IAs (también de noche, con `/loop`) |
   | «mándalo a Codex / Gemini / Claude de Antigravity / mi cuenta <Nombre> / NVIDIA» | Delegar un trabajo a esa IA con su propio cupo |
   | `claude plugin update monitor@claude-monitor` (en una terminal) | Actualizar el plugin a mano |
6. Si abrió el widget, explícale en pocas líneas cómo manejarlo: arrastrar para moverlo; **doble clic para minimizarlo** a una línea (o clic derecho → Minimizar) y doble clic para expandirlo; clic en el título de una sección para plegarla; 🔅 para la transparencia; ◐ para día/noche; clic derecho → Salir para cerrarlo (o `/widget`).
