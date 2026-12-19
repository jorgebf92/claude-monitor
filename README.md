# Monitor: tus cuotas de IA y un reparto de trabajo que no se pisa

Un plugin para **Claude Code**, **Codex** y **Google Antigravity / Antigravity IDE** (los tres arneses principales). Pone junto al chat un panel con lo que te queda en cada servicio de IA que pagas (Claude, Codex/ChatGPT, Gemini y Claude en Antigravity, Google Colab, OpenRouter, NVIDIA), el estado de tu PC y de tu VPS. Y da al agente herramientas para **repartir el trabajo entre esas IAs sin que se pisen**, gastando el cupo de cada cuenta en vez del tuyo.

## Usar según tu arnés

- **Claude Code:** sigue las secciones de abajo en este mismo documento y [CONFIGURAR.md](CONFIGURAR.md).
- **Codex:** consulta [CODEX.md](CODEX.md) para instalarlo desde el marketplace de plugins de Codex y usar su servidor MCP y la skill `monitor-codex`.
- **Google Antigravity y Antigravity IDE:** consulta [ANTIGRAVITY.md](ANTIGRAVITY.md) para instalar el plugin nativo con MCP App interactiva (`ui://monitor/app.html`), hooks de modo ahorro, delegación también a tu cuenta principal de Claude Code y la extensión visual `.vsix` (barra de estado y panel lateral) para Antigravity IDE.

## Qué hace en Claude Code

- **Panel Monitor** (`/monitor`): cuotas de 5 horas y semanales de cada servicio, con cuándo se renuevan; CPU, RAM, GPU y discos; salud del VPS. Se actualiza solo y no gasta tokens: los datos los recoge un pequeño programa en Python en tu equipo.
- **Widget flotante** (`/widget`): el mismo monitor en una ventana siempre visible en el escritorio, con modo día y noche.
- **Configuración guiada** (`/monitor setup`): revisa cada fuente con ✅ / ❌, dice el paso exacto para arreglar lo que falta e instala con un botón lo que se puede instalar.
- **Reparto entre IAs**: eliges el modelo de cada servicio (con su consumo: muy bajo, bajo, medio, alto, muy alto) y desde qué porcentaje de cupo restante Claude pasa a modo ahorro. En ahorro, Claude solo planifica y revisa; el resto lo delega.
- **Delegar sin pisarse**: cada encargo corre en su propia copia del proyecto (un worktree de git con rama propia, o una copia de la carpeta) y reserva los archivos que va a tocar. Monitor comprueba las reservas de los trabajos activos para reducir conflictos; al terminar, Claude revisa el diff antes de aplicarlo. Cada delegación y cada cambio aplicado te piden permiso.
- **Varias cuentas** de Codex y de Claude, cada una con su carpeta.

## Requisitos para Claude Code

- Claude Code.
- Python 3.9 o superior en el PATH (`python`, `python3` o `py`).
- Paquetes de Python: `psutil` (obligatorio) y `Pillow` (para iconos y widget). El panel de configuración los instala con un botón.
- Opcionales, según lo que uses: [Codex CLI](https://github.com/openai/codex), Antigravity CLI (`agy`), `google-colab-cli`, una clave de OpenRouter, una clave de NVIDIA ([build.nvidia.com](https://build.nvidia.com/settings/api-keys), gratis) con [opencode](https://opencode.ai) (`npm i -g opencode-ai`), un VPS accesible por `ssh`, y `git` para delegar.

## Instalación en Claude Code

En una sesión de Claude Code en la terminal:

```
/plugin install monitor --marketplace jorgebf92/claude-monitor
```

Responde `y` para añadir el marketplace y elige el alcance (usuario, recomendado). Desde una terminal normal:

```
claude plugin install monitor --marketplace jorgebf92/claude-monitor
```

En la app de escritorio: botón **+** junto al cuadro de mensaje → **Plugins** → **Add marketplace** con `jorgebf92/claude-monitor` → **Add plugin**.

Al instalar te pide, opcionalmente, tus claves de OpenRouter y de NVIDIA: se guardan cifradas y solo las usa el recolector local.

## Actualizar en Claude Code

Lo que ya instalaste es una copia de cuando lo instalaste. Para que se actualice solo, actívalo una vez: escribe `/plugin`, ve a la pestaña **Marketplaces**, elige `claude-monitor` y activa la actualización automática. Claude Code la revisa unos minutos después de tu primer mensaje de cada sesión y la versión nueva carga al abrir la siguiente sesión (o con `/reload-plugins`).

Para actualizar a mano, en una terminal:

```
claude plugin update monitor@claude-monitor
```

Luego reinicia Claude Code (o abre una sesión nueva) y, si usas el widget de escritorio, ciérralo y ábrelo con `/widget` dos veces: es un programa aparte y sigue con el código viejo mientras esté abierto. La versión instalada se ve con `claude plugin list`.

## Primeros pasos en Claude Code

**La forma fácil:** después de instalar, escribe a Claude:

> Configura el plugin Monitor siguiendo su CONFIGURAR.md

Claude revisará tu equipo, te dirá qué falta y te guiará paso a paso ([CONFIGURAR.md](CONFIGURAR.md)). Hay también una guía en PDF: [Guia-Monitor.pdf](Guia-Monitor.pdf).

**A mano:**

1. Escribe `/monitor` para abrir el panel.
2. Pulsa **Configurar** (o `/monitor setup`) y arregla lo que salga en ❌.
3. Elige si quieres el reparto entre IAs **en todas tus sesiones**, **solo en este proyecto** o no. También con `/monitor reglas todas | proyecto | sesion | off`.
4. ¿Tienes otra cuenta de Claude con plan de pago? Vincúlala con `/monitor cuenta <Nombre>` (ej.: `/monitor cuenta Trabajo`): se abre una terminal para iniciar sesión con ella y el Monitor la vincula solo. Verás su cupo y podrás mandarle trabajo. `/monitor cuentas` las lista y `/monitor cuenta quitar <Nombre>` la desvincula.
5. ¿Quieres modelos gratis sin tope de tokens? Crea una clave en [build.nvidia.com](https://build.nvidia.com/settings/api-keys), instala opencode (`npm i -g opencode-ai`) y guarda la clave en una terminal con `opencode auth login -p nvidia` (o en la opción del plugin «Clave de NVIDIA»). El Monitor la lee de ahí en menos de un minuto, sin reiniciar. El panel muestra qué modelos de NVIDIA responden y Claude puede mandarles trabajo: «mándalo a NVIDIA» o «mándalo a opencode».

## Manejar el widget

- **Mover:** arrastrar desde cualquier parte; recuerda la posición.
- **Minimizar:** doble clic (o clic derecho → Minimizar) deja una sola línea con iconos y valores; doble clic otra vez para expandir.
- **Plegar una sección:** clic en su título.
- **Transparencia:** control 🔅 (30–100 %). **Día/noche:** botón ◐ o clic derecho.
- **Actualizar ya / Salir:** clic derecho. `/widget` también lo enciende y apaga.

El panel dentro de Claude se abre y cierra con `/monitor`.

## Cómo se usa el reparto

Con el reparto activo, Claude recibe unas reglas con tus modelos elegidos y el orden en que delegar, y usa estas herramientas:

| Herramienta | Para qué |
|---|---|
| `opciones_delegar` | Lista tus cuentas con el cupo que les queda y los modelos con su consumo. Claude la usa para preguntarte con qué cuenta y modelo lanzar cada agente |
| `estimar_cupo` | Antes de delegar, calcula cuánto cupo gastará el trabajo en esa cuenta y si alcanza. Si no alcanza, dice qué archivos caben ahora y en qué otra cuenta cabe el resto, para dividir el trabajo. Aprende de lo que gastó cada trabajo anterior. Se calibra con el plan de cada cuenta: Codex con el historial de sus sesiones y Antigravity con tus trabajos. Mientras no hay datos, lo avisa y Claude manda primero un trabajo pequeño para medir |
| `delegar` | Manda un encargo a Codex, Gemini, Claude de Antigravity, otra cuenta tuya de Claude u opencode, con la cuenta, el modelo y los archivos reservados |
| `continuar_trabajo` | Si un trabajo se corta por falta de cupo, lo continúa con otra IA o cuenta sobre la misma copia, sin perder lo que ya hizo |
| `trabajos` | Lista los trabajos o muestra uno: qué cambió y si tocó algo fuera de su reserva |
| `trabajo_diff` | El diff de un trabajo, para revisarlo |
| `aplicar_trabajo` | Lleva los cambios a tu proyecto, uno por uno |
| `descartar_trabajo` | Detiene un trabajo y borra su copia |

### Voz y transcripción gratis (NVIDIA)

Con la clave de NVIDIA, Claude tiene además dos herramientas que no gastan cupo de ninguna IA de pago:

| Herramienta | Para qué |
|---|---|
| `hablar` | Convierte texto en voz (WAV) con NVIDIA Magpie TTS. En español: Diego, Isabela, Sofia, Mia y otras; Diego e Isabela con emoción (`Diego.Happy`, `Isabela.Calm`…). También inglés, francés, alemán, italiano, portugués, chino, japonés, coreano, hindi, vietnamita y árabe. Guarda en `~/monitor-widget/multimedia/` si no le das ruta |
| `transcribir` | Pasa a texto un audio o el audio de un video con NVIDIA Nemotron Omni. `.wav` y `.mp3` directo; mp4, m4a, ogg y otros con `ffmpeg` instalado. Hasta unos 20 MB de audio por llamada |

`hablar` necesita el paquete `nvidia-riva-client`. En `/monitor setup`, el botón **Instalar** de «Voz con NVIDIA» lo instala en un entorno aparte (`~/tools/riva-tts`), para no tocar los paquetes de tu Python. Pídelo así: «léeme esto en voz alta con Isabela» o «transcribe esta nota de voz».

Al reservar, incluye también los archivos auxiliares que la tarea necesite (`__init__.py`, configuración). La reserva se comunica al agente y Monitor revisa los cambios en la copia antes de aplicarlos; no impide por sí sola que el agente actúe fuera de ella.

**Seguridad al delegar:** un worktree o una copia facilita revisar los cambios, pero no es una barrera de seguridad. Según el proveedor y sus permisos, un agente externo puede ejecutar comandos o actuar fuera de la copia. En particular, Monitor lanza Antigravity con `--dangerously-skip-permissions`, que omite sus confirmaciones de permisos. Esto puede afectar archivos, servicios o recursos accesibles desde la cuenta que ejecuta el agente, incluso antes de aplicar el diff. Delega solo tareas y proyectos de confianza y revisa los permisos del proveedor.

El plugin trae además dos skills, que se instalan con él:

| Skill | Para qué |
|---|---|
| `/monitor:orquestar <tarea>` | Reparte una tarea grande entre tus IAs por fases (diagnóstico, cambios de base, implementación en paralelo, revisión, documentación). Con `/loop`, trabaja de noche gastando el cupo de las otras IAs |
| `/monitor:revisar-alcance` | Antes de aplicar un trabajo, comprueba que el diff haga solo lo pedido. Claude la usa por su cuenta antes de cada `aplicar_trabajo` |

## Dónde guarda cosas

Todo en `~/monitor-widget/` (o la carpeta de la variable `MONITOR_DATOS`): `config.json` con tus ajustes, `estado.json` y `cuotas.json` con las lecturas, y `trabajos/` con las copias de los trabajos delegados. Las otras herramientas o sesiones pueden leer `cuotas.json` (`queda_pct` = lo que queda).

## Sistemas

| | Panel | Widget flotante |
|---|---|---|
| Windows | probado | probado |
| Linux | sin probar (el código lo contempla) | necesita `python3-tk`; sin probar |
| macOS | sin probar | sin probar |

En macOS, Claude guarda su sesión en el Llavero, así que la cuota de Claude puede no leerse.

## Límites conocidos

- Las cuotas se leen de servicios que pueden cambiar sin aviso (el uso de Claude, `agy usage`, el catálogo de Codex). Si algo deja de leerse, el panel lo marca.
- Gemini y Antigravity muestran solo la cuenta con sesión iniciada.
- NVIDIA no tiene tope de tokens ni dice cuánto te queda: limita a unas 40 peticiones por minuto. Por eso su fila muestra los modelos que responden con tu clave (se prueban una vez al día con 1 token cada uno) y los tokens que gastaron tus trabajos, no una barra. A veces NVIDIA está saturado (error 503): el trabajo queda «sin cupo», lo hecho se conserva y se continúa.
- La fila de opencode muestra cuántos modelos gratis tienes y los tokens y el costo de todo lo que usaste con opencode (tú o los trabajos), hoy y en 30 días, leídos de `opencode stats`.
- opencode usa los proveedores que tenga configurados. Los modelos gratis (NVIDIA y los `-free` de opencode) vienen encendidos; los que cobran por uso con una clave de API vienen apagados y se activan en `/monitor setup`.
- Los precios de Gemini usados para comparar consumo vienen de guías públicas, no de la página oficial de Google; Codex no publica precios y su consumo se estima por la descripción de cada modelo.

## Licencia

Apache 2.0: ver [LICENSE](LICENSE) y [NOTICE](NOTICE). Los logos de cada servicio pertenecen a sus dueños y se usan solo para identificar el servicio.
