import { atom, read, update } from 'claude-code'
import type { Color, EngineInterface, Register, Timer } from 'claude-code'

import type { Catalogo, Chequeo, Diagnostico, Estado, Fila, Modelo, Reparto, TrabajoBreve } from '../types'

// El recolector (collector/widget.pyw, Python) consulta PC, cuotas y VPS y escribe estado.json cada 5 s
// en la carpeta de datos del usuario. Este mod solo lo lee y lo controla con `widget.pyw --ctl`: no gasta tokens.
const PANE = 'monitor'
const VIEJO_MS = 30_000 // estado.json más viejo que esto: no hay recolector corriendo
const PYTHONS = ['python', 'python3', 'py'] // el primero que responda se recuerda

const estado = atom({ plugin: 'monitor', key: 'estado' } as const, null, { shape: 'estado-1' })
const colapsadas = atom({ plugin: 'monitor', key: 'colapsadas' } as const, [], { shape: 'colapsadas-1' })
const widgetEncendido = atom({ plugin: 'monitor', key: 'widgetEncendido' } as const, false, {
  shape: 'widget-1',
})
const vista = atom({ plugin: 'monitor', key: 'vista' } as const, 'datos', { shape: 'vista-1' })
const diag = atom({ plugin: 'monitor', key: 'diag' } as const, null, { shape: 'diag-1' })
const aviso = atom({ plugin: 'monitor', key: 'aviso' } as const, '', { shape: 'aviso-1' })
const catalogo = atom({ plugin: 'monitor', key: 'catalogo' } as const, null, { shape: 'catalogo-1' })
// Reglas activadas en ESTA sesión (alcance 'sesion'): vive en el estado de la sesión, no pasa a las demás.
const reglasAqui = atom({ plugin: 'monitor', key: 'reglasAqui' } as const, false, { shape: 'reglas-aqui-1' })
// Las reglas que el modelo ya tiene en esta conversación. El prompt de sistema se graba al empezar la conversación y
// no se reenvía, así que un cambio a mitad de sesión (activar, apagar, pasar a AHORRO) va como contexto del siguiente
// mensaje. null: la conversación aún no grabó su prompt (o se compactó / limpió y lo grabará de nuevo).
const reglasVistas = atom({ plugin: 'monitor', key: 'reglasVistas' } as const, null, { shape: 'reglas-vistas-1' })

const COLOR: Record<Fila['nivel'], Color> = {
  ok: 'success',
  warn: 'warning',
  bad: 'error',
  dim: 'inactive',
  fg: 'text',
  acc: 'suggestion',
}

/** Lo que responde `widget.pyw --ctl <acción>`. */
type Ctl = {
  plataforma: string
  python: string
  datos: string
  config: string
  estado: string
  logos: string
  faltan: string[]
  ventana?: boolean
  recolector?: boolean
  error?: string
}

const logos = new Map<string, string>() // nombre -> png en base64
let iniciando = 0 // cuándo se lanzó el último recolector: evita lanzar dos seguidos
let python: string | null = null
let rutas: Ctl | null = null
let reiniciado = 0 // último reinicio por cambio de opciones: no repetir en bucle
// Opciones del plugin para el recolector, por variables de entorno (la clave no se escribe en ningún archivo).
let entorno: Record<string, string> = {}
let firma = '' // huella de las opciones: si el recolector corre con otra, se reinicia
let ultimo: Estado | null = null // último estado leído (para las reglas de reparto)
let reparto: Reparto | null = null // modelos elegidos por el usuario (config.json → reparto)
let modeloSesion = '' // modelo con que corre esta sesión (lo informa prompt.compose)
let raizSesion = '' // carpeta del proyecto de esta sesión (alcance «proyecto»)
let esperaCuenta: Timer | null = null // /monitor cuenta: espera a que la persona inicie sesión en la otra cuenta

/** Huella corta (djb2) de un texto: sirve para comparar sin exponer la clave. */
function huella(texto: string) {
  let h = 5381
  for (let i = 0; i < texto.length; i++) h = ((h * 33) ^ texto.charCodeAt(i)) >>> 0
  return texto ? h.toString(36) : ''
}

/** Corre el control del recolector con el primer Python que funcione. null: no hay Python usable. */
async function ctl($: EngineInterface, accion: string, extra: string[] = [], timeoutMs = 30_000): Promise<Ctl | null> {
  const script = `${$.plugin.root}/collector/widget.pyw`
  for (const exe of python ? [python] : PYTHONS) {
    try {
      const r = await $.process.run([exe, script, '--ctl', accion, ...extra], { timeoutMs, env: entorno })
      const linea = r.stdout.trim().split(/\r?\n/).pop() ?? ''
      if (r.exitCode !== 0 || !linea.startsWith('{')) continue
      const info = JSON.parse(linea) as Ctl
      python = exe
      rutas = info
      return info
    } catch {
      continue
    }
  }
  return null
}

async function panelAbierto($: EngineInterface) {
  return (await $.ui.panes()).some(p => p.id === PANE)
}

/** Lee estado.json; si está viejo y el panel está abierto sin nada corriendo, arranca el recolector. */
async function refrescar($: EngineInterface) {
  const info = rutas ?? (await ctl($, 'status'))
  let dato: Estado | null = null
  try {
    if (!info) throw new Error('sin Python')
    dato = JSON.parse(await $.fs.read(info.estado)) as Estado
  } catch {
    dato = null
  }
  await update($, estado, () => dato)
  ultimo = dato
  const ahora = await $.clock.now()
  const viejo = !dato || ahora - dato.epoch * 1000 > VIEJO_MS
  if (viejo && (await panelAbierto($)) && ahora - iniciando > 60_000) {
    iniciando = ahora
    await ctl($, 'datos-on')
  } else if (dato && !viejo && (dato.firma ?? '') !== firma && ahora - reiniciado > 60_000) {
    reiniciado = ahora // la clave de OpenRouter o de NVIDIA cambió: relanzar el recolector con la nueva
    await ctl($, 'reiniciar')
  }
  if (dato) {
    const filas = dato.secciones.flatMap(s => s.filas)
    const v = (k: string) => filas.find(f => f.clave === k)?.txt.replace('queda ', '') ?? '…'
    const ahorro = activasAqui(await read($, reglasAqui)) && enAhorro() ? ' · ahorro' : ''
    $.ui.status(`Claude ${v('claude5')} · Codex ${v('codex5')} · Gemini ${v('gemini7')} · VPS ${v('vhealth')}${ahorro}`)
  }
}

/** Enciende o apaga el widget flotante; sin argumento, alterna. Devuelve el estado o null si falló. */
async function widget($: EngineInterface, encender?: boolean) {
  const antes = await ctl($, 'status')
  if (!antes) return null
  const quiere = encender ?? !antes.ventana
  const extra = (await panelAbierto($)) ? ['--mantener-datos'] : [] // el panel sigue necesitando datos
  const info = await ctl($, quiere ? 'ventana-on' : 'ventana-off', extra)
  if (info) await update($, widgetEncendido, () => info.ventana === true)
  return info
}

/** Icono estilo E que el recolector exporta en <datos>/iconos/<nombre>.png. '' si no está. */
async function logo($: EngineInterface, nombre: string) {
  if (!logos.has(nombre)) {
    try {
      if (!rutas) throw new Error('sin rutas')
      const { base64 } = await $.fs.read(`${rutas.datos}/iconos/${nombre}.png`, { as: 'bytes' })
      logos.set(nombre, base64)
    } catch {
      logos.set(nombre, '')
    }
  }
  return logos.get(nombre) ?? ''
}

/** Corre el diagnóstico y lo guarda para el panel. */
async function revisar($: EngineInterface) {
  const r = (await ctl($, 'diagnostico')) as (Ctl & Partial<Diagnostico>) | null
  if (!r || !r.diagnostico || !r.valores || !r.cuentas) {
    await update($, aviso, () => 'No encontré Python (probé python, python3 y py). Instálalo y vuelve a abrir /monitor setup.')
    return
  }
  const d: Diagnostico = { diagnostico: r.diagnostico, valores: r.valores, cuentas: r.cuentas }
  await update($, diag, () => d)
}

/** Una acción de la configuración: la corre, muestra el resultado, pide datos nuevos y revisa otra vez. */
async function accion($: EngineInterface, nombre: string, args: string[], hecho: string, timeoutMs = 30_000) {
  await update($, aviso, () => `${hecho.split(':')[0]}…`)
  const r = (await ctl($, nombre, args, timeoutMs)) as (Ctl & { ok?: boolean; salida?: string }) | null
  const texto = !r ? 'No encontré Python.' : r.ok === false || r.error ? `No se pudo: ${r.error ?? r.salida ?? '?'}` : hecho
  await update($, aviso, () => texto)
  await ctl($, 'actualizar')
  await revisar($)
}

/** Lista de modelos por empresa y el reparto elegido. refrescar: volver a preguntar a cada empresa. */
async function cargarCatalogo($: EngineInterface, refrescarLista = false) {
  const r = (await ctl($, 'modelos', refrescarLista ? ['--refrescar'] : [], 120_000)) as (Ctl & Partial<Catalogo>) | null
  if (!r || !r.modelos || !r.reparto) return
  const c: Catalogo = { modelos: r.modelos, reparto: r.reparto }
  reparto = c.reparto
  await update($, catalogo, () => c)
}

/** Nombres de las cuentas extra de Claude que el recolector está leyendo (filas claude5@Nombre). */
function otrasCuentasClaude() {
  const filas = ultimo?.secciones.flatMap(s => s.filas) ?? []
  return filas.filter(f => f.clave.startsWith('claude5@') && typeof f.pct === 'number').map(f => f.clave.slice('claude5@'.length))
}

/** La fila de NVIDIA está en el panel (hay clave en las opciones del plugin). */
function hayNvidia() {
  return ultimo?.secciones.some(s => s.filas.some(f => f.clave === 'nv')) ?? false
}

/** Cuánto le queda a una fila de cuota (pct = % restante), o null si no hay dato. */
function queda(clave: string) {
  const f = ultimo?.secciones.flatMap(s => s.filas).find(x => x.clave === clave)
  return typeof f?.pct === 'number' ? f.pct : null
}

/** « · gastó 1,2 % sem (est. 0,8)»: lo que gastó un trabajo de su cupo semanal, frente a lo estimado. */
function cupoTrabajo(t: TrabajoBreve) {
  const f = (n: number) => n.toLocaleString('es', { maximumFractionDigits: 1 })
  if (typeof t.tokens === 'number') {
    const k = t.tokens >= 1e6 ? `${f(t.tokens / 1e6)} M` : `${f(t.tokens / 1e3)} k`
    return ` · ${k} tokens${t.costo_usd ? ` · $${f(t.costo_usd)}` : ''}`
  }
  const gasto = t.gasto_pct?.semana
  const est = t.estimado_pct?.semana?.probable
  if (typeof gasto === 'number') return ` · gastó ${f(gasto)} % sem${typeof est === 'number' ? ` (est. ${f(est)})` : ''}`
  if (typeof est === 'number') return ` · est. ${f(est)} % sem`
  return ''
}

/** Compara carpetas sin distinguir mayúsculas ni el tipo de barra (Windows). */
function mismaCarpeta(a: string, b: string) {
  const n = (x: string) => x.replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase()
  return n(a) === n(b) || n(a).startsWith(`${n(b)}/`)
}

function proyectoActivo() {
  return !!reparto && raizSesion !== '' && reparto.proyectos.some(p => mismaCarpeta(raizSesion, p))
}

/** ¿Valen las reglas en esta sesión? aqui: se activaron con /monitor reglas sesion. */
function activasAqui(aqui: boolean) {
  if (!reparto) return false
  const a = reparto.alcance
  return a === 'todas' || (a === 'sesion' && aqui) || (a === 'proyecto' && proyectoActivo())
}

/** A la cuenta principal de Claude le queda menos del umbral (5 h o semanal). */
function enAhorro() {
  if (!reparto) return false
  const c5 = queda('claude5')
  const c7 = queda('claude7')
  return (c5 !== null && c5 < reparto.umbral_pct) || (c7 !== null && c7 < reparto.umbral_pct)
}

/**
 * Reglas de reparto para el prompt de sistema. Solo cambian cuando cambia el modo o los modelos elegidos
 * (no con cada %), para no romper la caché del prompt; las cifras al día están en cuotas.json.
 */
function reglas(aqui: boolean) {
  if (!reparto || !rutas) return ''
  const r = reparto
  if (!activasAqui(aqui)) return ''
  const ahorro = enAhorro()
  // Solo las IAs que responden (el recolector tiene su cuota): no mandar trabajo a una que no está instalada.
  const ias = [
    queda('codex5') !== null && `Codex (cuenta de ChatGPT, modelo ${r.codex || 'el predeterminado'}): herramienta delegar con ia "codex".`,
    queda('gemini5') !== null && `Gemini en Antigravity (${r.gemini}): delegar con ia "gemini".`,
    queda('agy3p5') !== null && `Claude en Antigravity (${r.agy_claude}, cupo de Google, no el tuyo): delegar con ia "agy_claude".`,
    ...otrasCuentasClaude().map(n => `Tu otra cuenta de Claude «${n}» (${r.claude}, su propio cupo, no el de esta sesión; solo lee y edita, no corre comandos): delegar con ia "claude" y cuenta "${n}".`),
    ultimo?.opencode === true &&
      `opencode (${r.opencode || 'el primer modelo gratis, NVIDIA primero'}; los modelos gratis no tienen tope de tokens${hayNvidia() ? ' y NVIDIA permite unas 40 peticiones por minuto' : ''}; solo lee y edita, no corre comandos; rinde menos que los anteriores: dale tareas acotadas y revisa bien): delegar con ia "opencode" y modelo "proveedor/modelo" de opciones_delegar.`,
  ].filter((x): x is string => typeof x === 'string')
  const cuotas = `${rutas.datos}/cuotas.json`.replace(/\\/g, '/')
  const codex = `codex exec --skip-git-repo-check -s workspace-write${r.codex ? ` -m ${r.codex}` : ''} "<encargo>"`
  const agy = (m: string) => `agy -p "<encargo>" --model ${m} --dangerously-skip-permissions --print-timeout 45m`
  const lineas = [
    '# Reparto de trabajo entre IAs (mod Monitor)',
    `Modo actual: ${ahorro ? `AHORRO: a la cuenta principal de Claude le queda menos del ${r.umbral_pct} % (5 h o semanal)` : 'NORMAL'}.`,
    `Cuotas al día (campo queda_pct = lo que queda): ${cuotas}. Léelo antes de delegar; si una IA responde "usage limit", pasa a la siguiente.`,
    `Orquestador elegido por el usuario: ${r.orquestador}${modeloSesion && !modeloSesion.startsWith(r.orquestador) ? ` (esta sesión usa ${modeloSesion}; si gasta más que lo elegido, díselo una vez)` : ''}.`,
    ahorro
      ? 'En AHORRO tú solo orquestas y revisas: planear, escribir encargos, revisar diffs, correr tests. Todo lo demás (escribir código, investigar, redactar) se delega en este orden:'
      : 'En NORMAL haz tú las tareas cortas; delega el volumen (mucho código, investigación, redacción larga) en este orden:',
    ...ias.map((t, n) => `${n + 1}. ${t}`),
    `${ias.length + 1}. Subagente Claude ${r.subagente} (gasta tu cupo: último recurso${ahorro ? ', evítalo en AHORRO' : ''}).`,
    ...(ias.length === 0
      ? ['Ahora no hay otras IAs disponibles (sin instalar o sin sesión iniciada): haz tú el trabajo, con respuestas breves, y para leer mucho usa un subagente barato (Haiku).']
      : []),
    'Antes de lanzar agentes, pregunta a la persona con qué cuenta y qué modelo corre cada uno (salvo que ya lo haya dicho en esta conversación): llama a opciones_delegar y haz una sola pregunta con opciones (AskUserQuestion), una por agente, con el cupo que le queda a cada cuenta y el consumo de cada modelo; marca como recomendada la que tenga más cupo y el modelo elegido en /monitor setup. Después pasa a delegar la cuenta y el modelo elegidos.',
    'Antes de delegar cada trabajo, llama a estimar_cupo con su cuenta, modelo y archivos, y pon en la pregunta cuánto gastará (probable y alto) frente a lo que queda. Si no alcanza o alcanza justo, divide el trabajo: delega ahora solo los archivos de «ahora» (ordénalos antes por prioridad) con un encargo que diga que el resto va aparte, y lo de «despues» mándalo a una cuenta de «el_resto_cabe_en» o déjalo para cuando reinicie la ventana que limita; díselo a la persona. Si aun así un trabajo queda en estado sin_cupo (se cortó por falta de cupo), no lo descartes: lo que hizo sigue en su copia; estima lo que falta en otra cuenta y llama a continuar_trabajo con ella (pregunta antes a la persona qué cuenta, como al delegar). Si la estimación trae sin_calibrar (el plan de esa cuenta aún no está medido), no confíes en sus %: delega primero un trabajo pequeño de 1-2 archivos para medir y vuelve a estimar antes del grande.',
    'Para que no se pisen: usa siempre la herramienta delegar (no lances codex/agy a mano en el proyecto). Cada trabajo corre en su propia copia y reserva sus archivos; manda en paralelo solo tareas cuyos archivos no se crucen y que no dependan una de otra.',
    'Al terminar un trabajo: trabajos (id) para ver qué cambió y si tocó algo fuera de su reserva, trabajo_diff para revisarlo y la skill monitor:revisar-alcance (cada línea debe trazar al encargo; más de un 20 % de cambios no pedidos = no se aplica), luego aplicar_trabajo de uno en uno corriendo los tests después de cada uno, o descartar_trabajo. Mientras un trabajo corre, no edites tú sus archivos reservados.',
    'Para una tarea grande (varios archivos, una épica, trabajo nocturno con /loop), sigue la skill monitor:orquestar.',
    'Al reservar, piensa qué archivos auxiliares necesita la tarea además de los principales (__init__.py para que los tests se importen, configuración, fixtures, archivos de tipos) e inclúyelos: el agente respeta la reserva y no los crea por su cuenta. Si su respuesta dice que le faltó permiso para un archivo, créalo tú o vuelve a delegar con la reserva ampliada.',
    `Si delegar no está disponible: ${codex} o ${agy(r.gemini)}, siempre en una carpeta aparte.`,
    'Consumo relativo por token: Haiku muy bajo · Gemini Hydrogen bajo · Sonnet y Gemini Neon medio · Opus y Gemini Carbon alto · Fable y Mythos muy alto (el doble de Opus). Más esfuerzo (low→xhigh) = más tokens.',
  ]
  return lineas.join('\n')
}

/** Herramientas que el modelo llama para delegar sin pisarse (collector/trabajos.py hace el trabajo). */
const HERRAMIENTAS = [
  {
    name: 'delegar',
    description:
      'Delega una tarea a otra IA (Codex, Gemini, Claude de Antigravity, otra cuenta tuya de Claude u opencode con modelos gratis de NVIDIA y otros) en una copia aislada del proyecto: un worktree de git con rama propia, o una copia de la carpeta si no usa git. Reserva los archivos que va a tocar: si otro trabajo ya reservó alguno, se rechaza. Corre en segundo plano y gasta el cupo de esa cuenta, no el tuyo. Revisa el resultado con trabajos y trabajo_diff, y luego aplicar_trabajo o descartar_trabajo.',
    whenToUse: 'Para mandar código, investigación o redacción larga a otra IA; varias en paralelo solo si sus archivos no se cruzan.',
    inputSchema: {
      type: 'object',
      properties: {
        ia: { type: 'string', enum: ['codex', 'gemini', 'agy_claude', 'claude', 'opencode'], description: 'codex, gemini (Antigravity), agy_claude (Claude en Antigravity), claude (otra cuenta tuya de Claude) u opencode (modelo proveedor/modelo, p. ej. nvidia/qwen/qwen4-35b-a3b; sin tope de tokens en los gratis). claude y opencode solo leen y editan, no corren comandos' },
        encargo: { type: 'string', description: 'Qué hacer, con todo el contexto: el agente no ve esta conversación.' },
        archivos: {
          type: 'array',
          items: { type: 'string' },
          description:
            'Archivos o carpetas (terminadas en /) que puede crear o cambiar, relativos al proyecto. Solo eso se le reserva: incluye también los auxiliares que la tarea necesita (__init__.py, configuración, fixtures), o el agente no podrá crearlos.',
        },
        proyecto: { type: 'string', description: 'Ruta absoluta de la carpeta del proyecto.' },
        modelo: { type: 'string', description: 'El que eligió la persona (ver opciones_delegar). Vacío: el elegido en /monitor setup.' },
        cuenta: { type: 'string', description: 'Codex o claude: la cuenta que eligió la persona (ver opciones_delegar). Vacío: la principal de Codex; en claude, la única cuenta extra si hay una.' },
      },
      required: ['ia', 'encargo', 'archivos', 'proyecto'],
    },
    isDeferred: false,
  },
  {
    name: 'estimar_cupo',
    description:
      'Antes de delegar: cuánto cupo gastará un trabajo en esa cuenta (5 h y semana, probable y alto), lo que queda, si alcanza (sí / justo / no) y, si no, qué archivos caben ahora, cuáles quedan para después y en qué otras cuentas cabría el resto. Aprende de lo que gastaron los trabajos anteriores.',
    inputSchema: {
      type: 'object',
      properties: {
        ia: { type: 'string', enum: ['codex', 'gemini', 'agy_claude', 'claude', 'opencode'] },
        encargo: { type: 'string', description: 'El encargo que vas a mandar (su tamaño cuenta).' },
        archivos: { type: 'array', items: { type: 'string' }, description: 'Los archivos o carpetas que reservará, en orden de prioridad.' },
        proyecto: { type: 'string', description: 'Ruta absoluta de la carpeta del proyecto.' },
        modelo: { type: 'string', description: 'Vacío: el elegido en /monitor setup.' },
        cuenta: { type: 'string', description: 'Codex o claude. Vacío: la principal de Codex; en claude, la única cuenta extra si hay una.' },
      },
      required: ['ia', 'encargo', 'archivos', 'proyecto'],
    },
    isReadOnly: true,
    isDeferred: false,
  },
  {
    name: 'opciones_delegar',
    description:
      'Antes de delegar: las IAs instaladas, sus cuentas con el cupo que queda (5 h y semana) y sus modelos con el nivel de consumo. Úsalo para preguntar a la persona con qué cuenta y modelo lanzar cada agente.',
    inputSchema: { type: 'object', properties: {} },
    isReadOnly: true,
    isDeferred: false,
  },
  {
    name: 'trabajos',
    description:
      'Estado de los trabajos delegados. Sin id: la lista (los 30 más recientes). Con id: el detalle, con los archivos que cambió, los que tocó fuera de su reserva y el final de su respuesta.',
    inputSchema: { type: 'object', properties: { id: { type: 'string' } } },
    isReadOnly: true,
    isDeferred: false,
  },
  {
    name: 'trabajo_diff',
    description: 'El diff de un trabajo delegado contra el proyecto tal como estaba al empezar. Revísalo antes de aplicarlo.',
    inputSchema: { type: 'object', properties: { id: { type: 'string' } }, required: ['id'] },
    isReadOnly: true,
  },
  {
    name: 'aplicar_trabajo',
    description:
      'Lleva al proyecto los cambios de un trabajo terminado y borra su copia. Antes revisa el diff con la skill monitor:revisar-alcance (solo lo pedido). Se niega si tocó archivos fuera de su reserva (salvo forzar) o si esos archivos cambiaron en el proyecto mientras trabajaba. Después corre los tests.',
    inputSchema: {
      type: 'object',
      properties: { id: { type: 'string' }, forzar: { type: 'boolean', description: 'Aplicar aunque haya tocado archivos fuera de la reserva o haya fallado.' } },
      required: ['id'],
    },
    isDestructive: true,
  },
  {
    name: 'continuar_trabajo',
    description:
      'Continúa un trabajo que se cortó (estado sin_cupo o fallido) con otra IA o cuenta, sobre la misma copia: lo que ya hizo se conserva y el nuevo agente termina lo que falta. Usa la misma reserva de archivos. Antes estima lo que falta con estimar_cupo.',
    inputSchema: {
      type: 'object',
      properties: {
        id: { type: 'string' },
        ia: { type: 'string', enum: ['codex', 'gemini', 'agy_claude', 'claude', 'opencode'] },
        modelo: { type: 'string', description: 'Vacío: el elegido en /monitor setup.' },
        cuenta: { type: 'string', description: 'Codex o claude. Vacío: la principal de Codex; en claude, la única cuenta extra si hay una.' },
      },
      required: ['id', 'ia'],
    },
  },
  {
    name: 'descartar_trabajo',
    description: 'Detiene un trabajo delegado si sigue corriendo, borra su copia y libera su reserva. El proyecto no cambia.',
    inputSchema: { type: 'object', properties: { id: { type: 'string' } }, required: ['id'] },
    isDestructive: true,
  },
  {
    name: 'hablar',
    description:
      'Convierte texto en voz con NVIDIA Magpie TTS (gratis, con la clave de NVIDIA del usuario) y guarda un WAV mono de 44,1 kHz. Voces en español (es-US): Diego, Isabela, Sofia, Mia, Aria, Louise, Ray, Jason, Leo, Pascal; Diego e Isabela con emoción (Diego.Happy, Isabela.Calm, .Neutral, .Angry, .Sad). Otros idiomas: en-US, fr-FR, de-DE, it-IT, pt-BR, zh-CN, ja-JP, ko-KR, hi-IN, vi-VN, ar-XA. Necesita el paquete nvidia-riva-client.',
    whenToUse: 'Para locuciones, avisos hablados o la voz de un video.',
    inputSchema: {
      type: 'object',
      properties: {
        texto: { type: 'string', description: 'Lo que debe decir.' },
        voz: { type: 'string', description: 'Vacío: Diego. Ej.: Isabela, Diego.Happy, Sofia.' },
        idioma: { type: 'string', description: 'Código de idioma. Vacío: es-US.' },
        salida: { type: 'string', description: 'Ruta absoluta del .wav. Vacío: carpeta multimedia de los datos del Monitor.' },
      },
      required: ['texto'],
    },
  },
  {
    name: 'transcribir',
    description:
      'Pasa a texto un audio o el audio de un video con NVIDIA Nemotron 3 Nano Omni (gratis, con la clave de NVIDIA del usuario). Lee .wav y .mp3 directo; otros formatos (mp4, m4a, ogg…) necesitan ffmpeg. Hasta unos 20 MB de audio por llamada.',
    whenToUse: 'Para transcribir notas de voz, reuniones o revisar qué se dice en un video.',
    inputSchema: {
      type: 'object',
      properties: {
        archivo: { type: 'string', description: 'Ruta absoluta del audio o video.' },
        indicacion: { type: 'string', description: 'Opcional: algo más que pedir (p. ej. «marca quién habla»).' },
      },
      required: ['archivo'],
    },
    isReadOnly: true,
  },
] as const

/** Atiende una llamada a una de las herramientas de trabajos. */
async function atenderHerramienta($: EngineInterface, nombre: string, i: Record<string, unknown>) {
  const texto = (v: unknown) => (typeof v === 'string' ? v : '')
  const id = texto(i.id)
  let r: (Ctl & Record<string, unknown>) | null = null
  if (nombre === 'delegar') {
    const archivos = Array.isArray(i.archivos) ? i.archivos.map(texto).filter(a => a !== '') : []
    r = await ctl($, 'trabajo-delegar', [texto(i.ia), texto(i.modelo), texto(i.proyecto), archivos.join('|'), texto(i.encargo), texto(i.cuenta)], 180_000)
  } else if (nombre === 'estimar_cupo') {
    const archivos = Array.isArray(i.archivos) ? i.archivos.map(texto).filter(a => a !== '') : []
    r = await ctl($, 'estimar-cupo', [texto(i.ia), texto(i.modelo), texto(i.proyecto), archivos.join('|'), texto(i.encargo), texto(i.cuenta)], 120_000)
  } else if (nombre === 'opciones_delegar') {
    r = await ctl($, 'opciones-delegar', [], 120_000)
  } else if (nombre === 'trabajos') {
    r = await ctl($, id ? 'trabajo' : 'trabajos', id ? [id] : [])
  } else if (nombre === 'trabajo_diff') {
    r = await ctl($, 'trabajo-diff', [id], 60_000)
  } else if (nombre === 'aplicar_trabajo') {
    r = await ctl($, 'trabajo-aplicar', i.forzar === true ? [id, 'forzar'] : [id], 60_000)
  } else if (nombre === 'continuar_trabajo') {
    r = await ctl($, 'trabajo-continuar', [id, texto(i.ia), texto(i.modelo), texto(i.cuenta)], 60_000)
  } else if (nombre === 'descartar_trabajo') {
    r = await ctl($, 'trabajo-descartar', [id], 60_000)
  } else if (nombre === 'hablar') {
    r = await ctl($, 'voz', [texto(i.texto), texto(i.voz), texto(i.idioma), texto(i.salida)], 120_000)
  } else if (nombre === 'transcribir') {
    r = await ctl($, 'transcribir', [texto(i.archivo), texto(i.indicacion)], 600_000) // tope de $.process.run: 10 min
  }
  if (!r) return { deny: 'No encontré Python para correr el recolector del Monitor.' }
  if (r.ok !== true) return { deny: r.error ?? 'falló sin decir por qué' }
  const { plataforma, python: _py, datos, config, estado: _e, logos: _l, faltan, ok, ...util } = r
  void plataforma; void datos; void config; void faltan; void ok
  const cuerpo = typeof util.diff === 'string' ? util.diff || '(sin cambios)' : JSON.stringify(util, null, 1)
  await ctl($, 'actualizar') // que el panel lo muestre ya
  return { result: cuerpo } // el resultado de una herramienta de mod es texto
}

/** Cambia dónde valen las reglas. proyecto: añade la carpeta de esta sesión. Devuelve el texto para el usuario. */
async function elegirAlcance($: EngineInterface, alcance: Reparto['alcance']) {
  await update($, reglasAqui, () => alcance === 'sesion')
  const r = await ctl($, 'reparto-set', ['alcance', alcance])
  if (!r || r.error) return `No se pudo: ${r?.error ?? 'no encontré Python'}`
  if (alcance === 'proyecto') {
    if (!raizSesion) return 'No sé en qué carpeta está esta sesión.'
    await ctl($, 'reparto-proyecto-add', [raizSesion])
  }
  await cargarCatalogo($)
  const texto: Record<Reparto['alcance'], string> = {
    todas: 'Reparto entre IAs activo en todas tus sesiones.',
    proyecto: `Reparto entre IAs activo en este proyecto (${raizSesion}).`,
    sesion: 'Reparto entre IAs activo solo en esta sesión.',
    ninguna: 'Reparto entre IAs apagado.',
    '': '',
  }
  await update($, aviso, () => texto[alcance])
  return `${texto[alcance]} Se aplica desde tu siguiente mensaje.`
}

async function quitarProyecto($: EngineInterface, carpeta: string) {
  await ctl($, 'reparto-proyecto-del', [carpeta])
  await cargarCatalogo($)
}

/**
 * /monitor cuenta <Nombre>: abre una terminal con `claude` en la carpeta de esa cuenta para que la persona inicie
 * sesión, y la vincula sola en cuanto hay sesión. /monitor cuenta quitar <Nombre>. /monitor cuentas: la lista.
 */
async function comandoCuenta($: EngineInterface, args: string[]) {
  const [primero = '', segundo = ''] = args
  if (primero.toLowerCase() === 'quitar') {
    if (!segundo) return 'Di cuál: /monitor cuenta quitar <Nombre>'
    const r = (await ctl($, 'cuenta-del', ['claude', segundo])) as (Ctl & { ok?: boolean }) | null
    if (!r) return 'No encontré Python.'
    if (r.error) return `No se pudo: ${r.error}`
    await ctl($, 'actualizar')
    return `Cuenta ${segundo} desvinculada del Monitor. Su carpeta y su sesión siguen ahí; para borrarlas, borra la carpeta ~/.claude-${segundo.toLowerCase()}.`
  }
  if (!primero) return 'Uso: /monitor cuenta <Nombre> (ej.: /monitor cuenta Trabajo) vincula otra cuenta de Claude; /monitor cuenta quitar <Nombre>; /monitor cuentas las lista.'
  const r = (await ctl($, 'cuenta-preparar', [primero], 60_000)) as
    | (Ctl & { nombre?: string; carpeta?: string; comando?: string; abierta?: boolean; vinculada?: boolean })
    | null
  if (!r) return 'No encontré Python (probé python, python3 y py).'
  if (r.error) return `No se pudo: ${r.error}`
  const nombre = r.nombre ?? primero
  if (r.vinculada) {
    await ctl($, 'actualizar')
    return `Cuenta ${nombre} vinculada: ya tenía la sesión iniciada en ${r.carpeta}. Para mandarle trabajo, pídelo en el chat («mándalo a mi cuenta ${nombre}»).`
  }
  esperaCuenta?.cancel()
  const desde = Date.now()
  esperaCuenta = $.clock.every(10_000, async () => {
    if (Date.now() - desde > 15 * 60_000) {
      esperaCuenta?.cancel()
      esperaCuenta = null
      $.ui.toast(`Cuenta ${nombre}: no vi la sesión iniciada en 15 min. Vuelve a escribir /monitor cuenta ${nombre} cuando quieras.`)
      return
    }
    const e = (await ctl($, 'cuenta-esperar', [nombre, r.carpeta ?? ''], 45_000)) as (Ctl & { vinculada?: boolean }) | null
    if (!e?.vinculada) return
    esperaCuenta?.cancel()
    esperaCuenta = null
    await ctl($, 'actualizar')
    $.ui.toast(`Cuenta ${nombre} vinculada al Monitor`)
  })
  return r.abierta
    ? `Abrí una ventana de terminal con Claude Code para la cuenta ${nombre}. Sigue sus pasos, inicia sesión con tu OTRA cuenta de Claude y cierra la ventana: el Monitor la vincula solo (te aviso).`
    : `No pude abrir una terminal. Copia esto en una terminal, inicia sesión con tu OTRA cuenta (si no te lo pide, escribe /login) y ciérrala; el Monitor la vincula solo:\n${r.comando ?? ''}`
}

/** /monitor cuentas: las cuentas extra con lo que les queda. */
async function comandoCuentas($: EngineInterface) {
  const r = (await ctl($, 'diagnostico')) as (Ctl & Partial<Diagnostico>) | null
  if (!r?.cuentas) return 'No encontré Python.'
  const pct = (k: string) => {
    const v = queda(k)
    return v === null ? 'sin datos' : `${Math.round(v)} %`
  }
  const filas = [
    ...r.cuentas.claude.map(c => `Claude · ${c.nombre}: queda ${pct(`claude5@${c.nombre}`)} (5 h) · ${pct(`claude7@${c.nombre}`)} (semana)`),
    ...r.cuentas.codex.map(c => `Codex · ${c.nombre}: queda ${pct(`codex5@${c.nombre}`)} (5 h) · ${pct(`codex7@${c.nombre}`)} (semana)`),
  ]
  return filas.length
    ? `Cuentas extra:\n${filas.join('\n')}`
    : 'No tienes cuentas extra. Vincula otra cuenta de Claude con /monitor cuenta <Nombre>.'
}

async function comandoReglas($: EngineInterface, opcion: string) {
  const mapa: Record<string, Reparto['alcance']> = { todas: 'todas', proyecto: 'proyecto', sesion: 'sesion', off: 'ninguna', ninguna: 'ninguna' }
  const alcance = mapa[opcion]
  if (alcance) return elegirAlcance($, alcance)
  if (!reparto) await cargarCatalogo($)
  if (!reparto) return 'No encontré Python para leer la configuración.'
  const aqui = activasAqui(await read($, reglasAqui))
  const donde: Record<Reparto['alcance'], string> = {
    todas: 'en todas tus sesiones',
    proyecto: `solo en ${reparto.proyectos.length} proyecto(s)`,
    sesion: 'solo en las sesiones donde lo actives',
    ninguna: 'apagado',
    '': 'sin elegir todavía',
  }
  return `Reparto entre IAs: ${donde[reparto.alcance]}; en esta sesión ${aqui ? 'está activo' : 'no está activo'}${aqui && enAhorro() ? ' (modo ahorro)' : ''}. Opciones: /monitor reglas todas | proyecto | sesion | off`
}

async function abrirSetup($: EngineInterface) {
  await update($, vista, () => 'setup')
  await update($, aviso, () => '')
  if (!(await panelAbierto($))) await $.ui.open({ id: PANE, title: 'Monitor' })
  await revisar($)
  await cargarCatalogo($)
}

export const register: Register = (on, options) => {
  const clave = typeof options.openrouter_key === 'string' ? options.openrouter_key.trim() : ''
  const claveNv = typeof options.nvidia_key === 'string' ? options.nvidia_key.trim() : ''
  // Firma de las claves (sin exponerlas): si cambian, se relanza el recolector con las nuevas.
  firma = clave || claveNv ? huella(`${clave}|${claveNv}`) : ''
  // UTF-8 siempre: en Windows Python escribiría en cp1252 y los acentos llegarían rotos.
  entorno = {
    PYTHONIOENCODING: 'utf-8',
    PYTHONUTF8: '1',
    ...(clave ? { MONITOR_OPENROUTER_KEY: clave } : {}),
    ...(claveNv ? { MONITOR_NVIDIA_KEY: claveNv } : {}),
    ...(firma ? { MONITOR_FIRMA: firma } : {}),
  }

  on('session.start', async ($, e, next) => {
    await $.command.register({
      name: 'monitor',
      description: 'Abre o cierra el panel Monitor (PC, cuotas de IA, VPS). /monitor setup: configurarlo. /monitor reglas todas|proyecto|sesion|off: reparto entre IAs. /monitor cuenta <Nombre>: vincular otra cuenta de Claude; /monitor cuentas: verlas',
    })
    await $.command.register({
      name: 'widget',
      description: 'Enciende o apaga el widget flotante de escritorio (on / off / vacío = alternar)',
    })
    const started = await next(e)
    try {
      const info = await ctl($, 'status')
      await update($, widgetEncendido, () => info?.ventana === true)
    } catch {
      // sin $.process en esta superficie: el panel igual lee estado.json
    }
    await refrescar($)
    $.clock.every(5000, () => refrescar($))
    try {
      raizSesion = await $.session.root()
    } catch {
      raizSesion = ''
    }
    void cargarCatalogo($)
    for (const h of HERRAMIENTAS) await $.tool.register({ ...h, inputSchema: { ...h.inputSchema } })
    return started
  })

  on('command.run', { command: 'monitor' }, async ($, e) => {
    const [sub = '', opcion = ''] = e.args.trim().toLowerCase().split(/\s+/)
    if (sub === 'reglas') return { text: await comandoReglas($, opcion) }
    if (sub === 'cuenta') return { text: await comandoCuenta($, e.args.trim().split(/\s+/).slice(1)) }
    if (sub === 'cuentas') return { text: await comandoCuentas($) }
    if (sub === 'setup') {
      await abrirSetup($)
      return { text: 'Configuración del Monitor abierta en el panel.' }
    }
    await update($, vista, () => 'datos')
    if (await panelAbierto($)) {
      await $.ui.close({ id: PANE })
      return { text: 'Panel Monitor cerrado.' }
    }
    await $.ui.open({ id: PANE, title: 'Monitor' })
    iniciando = 0
    await refrescar($)
    return { text: 'Panel Monitor abierto.' }
  })

  on('command.run', { command: 'widget' }, async ($, e) => {
    const a = e.args.trim().toLowerCase()
    const pedido = a === 'on' ? true : a === 'off' ? false : undefined
    const info = await widget($, pedido)
    if (!info) return { text: 'No encontré Python (probé python, python3 y py). Instálalo y vuelve a intentar.' }
    if (info.error) return { text: `No se pudo: ${info.error}` }
    return { text: info.ventana ? 'Widget flotante encendido.' : 'Widget flotante apagado.' }
  })

  for (const h of HERRAMIENTAS) {
    on('tool.run', { tool: `mcp__monitor__${h.name}` }, async ($, e) =>
      atenderHerramienta($, h.name, e as unknown as Record<string, unknown>),
    )
  }

  on('prompt.compose', async ($, e, next) => {
    const r = await next(e)
    modeloSesion = e.model
    const texto = reglas(await read($, reglasAqui))
    if ((await read($, reglasVistas)) === null) await update($, reglasVistas, () => texto) // lo que se graba
    return texto ? { sections: [...r.sections, { id: 'monitor-reparto', text: texto, scope: 'session' }] } : r
  })

  // Un cambio de reglas a mitad de conversación no entra al prompt de sistema ya grabado: va adjunto al mensaje.
  on('prompt.submit', async ($, e, next) => {
    const vistas = await read($, reglasVistas)
    if (vistas === null) return next(e) // la conversación aún no grabó su prompt: lo grabará con las reglas de ahora
    const ahora = reglas(await read($, reglasAqui))
    if (ahora === vistas) return next(e)
    await update($, reglasVistas, () => ahora)
    const aviso = ahora
      ? `[Monitor] Las reglas de reparto cambiaron en esta sesión. Desde ahora valen estas y reemplazan cualquier sección «Reparto de trabajo entre IAs» de tu prompt de sistema:\n\n${ahora}`
      : '[Monitor] El reparto entre IAs se apagó en esta sesión: ignora la sección «Reparto de trabajo entre IAs» de tu prompt de sistema y no delegues salvo que la persona lo pida.'
    return next({ ...e, context: [...(e.context ?? []), aviso] })
  })

  // Tras compactar o limpiar, la conversación graba de nuevo su prompt de sistema con las reglas de ese momento.
  on('session.compact', async ($, e, next) => {
    const r = await next(e)
    await update($, reglasVistas, () => null)
    return r
  })
  on('session.end', async ($, e, next) => {
    if (e.reason === 'clear') await update($, reglasVistas, () => null)
    return next(e)
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Text, Button, Image, Progress, Input, Select } = $.ui.resolve(e)
    const dato = await read($, estado)
    const cerradas = await read($, colapsadas)
    const flotante = await read($, widgetEncendido)

    if ((await read($, vista)) === 'setup') {
      const d = await read($, diag)
      const msg = await read($, aviso)
      const marca = (c: Chequeo) => (c.ok === true ? '✅' : c.ok === false ? '❌' : '➖')
      const color = (c: Chequeo): Color => (c.ok === true ? 'success' : c.ok === false ? 'error' : 'inactive')
      const cabecera = (
        <Box flexDirection="row" gap={1}>
          <Button key="volver" label="← Volver al monitor" onPress={() => void update($, vista, () => 'datos')} />
          <Button key="revisar" label="Revisar otra vez" onPress={() => void accion($, 'actualizar', [], 'Revisado')} />
        </Box>
      )
      if (!d) {
        return (
          <Box flexDirection="column" gap={1}>
            {cabecera}
            <Text dimColor>{msg || 'Revisando cada fuente…'}</Text>
          </Box>
        )
      }
      const grupos = [...new Set(d.diagnostico.map(c => c.grupo))]
      const pendientes = d.diagnostico.filter(c => c.ok === false).length
      const campo = (clave: string, etiqueta: string, ayuda: string) => (
        <Box key={`cfg-${clave}`} flexDirection="column">
          <Input
            key={`in-${clave}`}
            label={etiqueta}
            placeholder={ayuda}
            value={String(d.valores[clave] ?? '')}
            submitLabel="Guardar"
            onSubmit={v => void accion($, 'config-set', [clave, v], `Guardado: ${etiqueta}`)}
          />
        </Box>
      )
      const cuentas = (tipo: 'claude' | 'codex', nombre: string, variable: string) => (
        <Box key={`cu-${tipo}`} flexDirection="column">
          <Text weight="semibold">Cuentas extra de {nombre}</Text>
          {d.cuentas[tipo].length === 0 && <Text dimColor size="caption">Ninguna: se usa solo la cuenta principal.</Text>}
          {d.cuentas[tipo].map(c => (
            <Box key={`cu-${tipo}-${c.nombre}`} flexDirection="row" gap={1}>
              <Text>{c.nombre}</Text>
              <Text dimColor size="caption">{c.dir}</Text>
              <Button
                key={`del-${tipo}-${c.nombre}`}
                label="Quitar"
                onPress={() => void accion($, 'cuenta-del', [tipo, c.nombre], `Quitada: ${c.nombre}`)}
              />
            </Box>
          ))}
          <Input
            key={`add-${tipo}`}
            label={`Añadir cuenta de ${nombre}`}
            placeholder="Nombre = carpeta   (ej.: Trabajo = ~/.codex-trabajo)"
            submitLabel="Añadir"
            onSubmit={v => {
              const [n, ...resto] = v.split('=')
              void accion($, 'cuenta-add', [tipo, (n ?? '').trim(), resto.join('=').trim()], `Añadida: ${(n ?? '').trim()}`)
            }}
          />
          <Text dimColor size="caption">
            Cada cuenta vive en su carpeta: abre la herramienta con {variable}=esa carpeta e inicia sesión una vez.
          </Text>
        </Box>
      )
      const cat = await read($, catalogo)
      const etiqueta = (m: Modelo) =>
        `${m.nombre} · consumo ${m.consumo}${m.precio ? ` ($${m.precio[0]}/$${m.precio[1]})` : ''}`
      const elegir = (clave: keyof Reparto, titulo: string, lista: Modelo[], extra: { value: string; label: string }[] = []) => {
        const actual = cat ? String(cat.reparto[clave]) : ''
        const opciones = [...extra, ...lista.map(m => ({ value: m.id, label: etiqueta(m) }))]
        if (!opciones.some(o => o.value === actual)) opciones.unshift({ value: actual, label: `${actual} (no disponible)` })
        return (
          <Select
            key={`rep-${clave}`}
            label={titulo}
            value={actual}
            options={opciones}
            onSelect={v => void accion($, 'reparto-set', [clave, v], `Guardado: ${titulo}`).then(() => cargarCatalogo($))}
          />
        )
      }
      const aqui = await read($, reglasAqui)
      const alcance = cat?.reparto.alcance ?? ''
      const activo = activasAqui(aqui)
      const alcanceUI = (
        <Box key="alcance" flexDirection="column">
          <Text weight="semibold" color={alcance === '' ? 'warning' : activo ? 'success' : 'text'}>
            {alcance === ''
              ? '¿Dónde quieres que Claude reparta el trabajo entre tus IAs?'
              : alcance === 'todas'
                ? 'Reparto activo en todas tus sesiones'
                : alcance === 'ninguna'
                  ? 'Reparto apagado'
                  : alcance === 'sesion'
                    ? activo ? 'Reparto activo solo en esta sesión' : 'Reparto solo en sesiones elegidas (aquí no)'
                    : activo ? 'Reparto activo en este proyecto' : 'Reparto solo en proyectos elegidos (aquí no)'}
          </Text>
          <Box flexDirection="row" gap={1}>
            <Button key="al-todas" label="En todas mis sesiones" onPress={() => void elegirAlcance($, 'todas')} />
            <Button key="al-proyecto" label="Solo en este proyecto" onPress={() => void elegirAlcance($, 'proyecto')} />
            <Button key="al-ninguna" label="Apagar" onPress={() => void elegirAlcance($, 'ninguna')} />
          </Box>
          {alcance === 'proyecto' &&
            (cat?.reparto.proyectos ?? []).map(p => (
              <Box key={`pr-${p}`} flexDirection="row" gap={1}>
                <Text dimColor size="caption">{p}</Text>
                <Button key={`pr-del-${p}`} label="Quitar" onPress={() => void quitarProyecto($, p)} />
              </Box>
            ))}
          <Text dimColor size="caption">
            Solo se nombran las IAs que tienes funcionando. Cada delegación y cada cambio que se aplique a tu proyecto te pide permiso. También: /monitor reglas todas | proyecto | sesion | off
          </Text>
        </Box>
      )
      const ultimaVersion = (l: Modelo[]) =>
        l.filter(m => {
          const v = /-(\d+)-(\d+)$/.exec(m.id) // solo 5.5 en adelante
          return v !== null && (Number(v[1]) > 5 || (Number(v[1]) === 5 && Number(v[2]) >= 5))
        })
      const pagoOpencode = d?.valores.opencode_pago === true
      const seccionModelos = (
        <Box key="modelos" flexDirection="column" borderStyle="round" paddingX={1} gap={1}>
          <Text weight="semibold">Modelos y reparto</Text>
          {!cat ? (
            <Text dimColor>Preguntando a cada empresa qué modelos tienes…</Text>
          ) : (
            <Box flexDirection="column" gap={1}>
              {alcanceUI}
              <Text dimColor size="caption">
                Cada cuenta gasta su cupo según el precio de los tokens del modelo: uno «muy alto» agota el cupo unas 4 veces más rápido que uno «medio».
              </Text>
              {elegir('orquestador', 'Orquestador (esta app de Claude)', cat.modelos.claude.filter(m => m.orquestador))}
              <Text dimColor size="caption">
                Opus 5.5 rinde para orquestar y revisar. Fable y Mythos son más capaces pero gastan el doble de cupo que Opus. El modelo de la sesión se cambia en el selector de modelo de la app.
              </Text>
              {elegir('umbral_pct', 'Pasar a modo ahorro cuando a Claude le quede menos de', [], [10, 20, 30, 40, 50].map(n => ({ value: String(n), label: `${n} % (5 h o semanal)` })))}
              {elegir('codex', 'Codex (cuenta de ChatGPT)', cat.modelos.codex, [{ value: '', label: 'El predeterminado de Codex' }])}
              {elegir('gemini', 'Gemini en Antigravity', cat.modelos.agy.filter(m => m.id.startsWith('gemini-4-')))}
              {elegir('agy_claude', 'Claude en Antigravity (cupo de Google)', cat.modelos.agy.filter(m => m.id.startsWith('claude-')))}
              {elegir('claude', 'Tus otras cuentas de Claude (cupo de cada una)', ultimaVersion(cat.modelos.claude))}
              {(cat.modelos.opencode ?? []).length > 0 &&
                elegir('opencode', 'opencode (NVIDIA y otros; los gratis no tienen tope de tokens)',
                  (cat.modelos.opencode ?? []).filter(m => !m.pago || pagoOpencode),
                  [{ value: '', label: 'El primero gratis (NVIDIA primero)' }])}
              {(cat.modelos.opencode ?? []).some(m => m.pago) && (
                <Select
                  key="opencode-pago"
                  label="Modelos de pago en opencode (cobran por uso con tu clave de API, aparte de tus planes)"
                  value={pagoOpencode ? 'true' : 'false'}
                  options={[
                    { value: 'false', label: 'No: solo los gratis (recomendado)' },
                    { value: 'true', label: 'Sí: permitir también los de pago' },
                  ]}
                  onSelect={v => void accion($, 'config-set', ['opencode_pago', v], 'Guardado: modelos de pago en opencode').then(() => revisar($))}
                />
              )}
              {elegir('subagente', 'Subagente Claude (gasta tu cupo)', ultimaVersion(cat.modelos.claude).filter(m => !m.orquestador))}
              {cat.modelos.avisos.map(a => (
                <Text key={`av-${a}`} color="warning" size="caption">
                  {a}
                </Text>
              ))}
              <Text dimColor size="caption">
                Precios de Gemini tomados de guías públicas, no de la página oficial de Google. Codex no publica precios: su consumo se estima por la descripción de cada modelo.
              </Text>
              <Button key="relistar" label="Volver a preguntar qué modelos tengo" onPress={() => void cargarCatalogo($, true)} />
            </Box>
          )}
        </Box>
      )
      return (
        <Box flexDirection="column" gap={1}>
          {cabecera}
          <Text weight="semibold" color={pendientes ? 'warning' : 'success'}>
            {pendientes ? `${pendientes} cosa(s) por arreglar` : 'Todo lo configurado funciona'}
          </Text>
          {msg !== '' && <Text color="suggestion">{msg}</Text>}
          {grupos.map(g => (
            <Box key={`g-${g}`} flexDirection="column" borderStyle="round" paddingX={1}>
              <Text weight="semibold">{g}</Text>
              {d.diagnostico
                .filter(c => c.grupo === g)
                .map(c => (
                  <Box key={`c-${c.id}`} flexDirection="column">
                    <Box flexDirection="row" gap={1}>
                      <Text>{marca(c)}</Text>
                      <Text color={color(c)} weight="semibold">
                        {c.nombre}
                      </Text>
                      <Text dimColor size="caption">
                        {c.detalle}
                      </Text>
                    </Box>
                    {c.arreglo !== '' && (
                      <Box paddingLeft={3} flexDirection="row" gap={1}>
                        <Text color="warning" size="caption">
                          {c.arreglo}
                        </Text>
                        {c.instalar && (
                          <Button
                            key={`inst-${c.id}`}
                            label="Instalar"
                            onPress={() => void accion($, 'instalar', [c.id], `Instalado: ${c.nombre}`, 600_000)}
                          />
                        )}
                      </Box>
                    )}
                  </Box>
                ))}
            </Box>
          ))}
          <Box key="ajustes" flexDirection="column" borderStyle="round" paddingX={1} gap={1}>
            <Text weight="semibold">Ajustes</Text>
            {campo('vps_host', 'Servidor VPS (alias de ~/.ssh/config)', 'ej.: mi-vps')}
            {campo('colab_unidades_mes', 'Unidades de Colab al mes', '200 con Google AI Pro')}
            {campo('openrouter_alerta_usd', 'Avisar si OpenRouter baja de (USD)', '5')}
            <Text dimColor size="caption">
              Las claves de OpenRouter y de NVIDIA van en las opciones del plugin (se guardan cifradas), no aquí.
            </Text>
          </Box>
          {seccionModelos}
          <Box key="cuentas" flexDirection="column" borderStyle="round" paddingX={1} gap={1}>
            {cuentas('codex', 'Codex (ChatGPT)', 'CODEX_HOME')}
            {cuentas('claude', 'Claude', 'CLAUDE_CONFIG_DIR')}
          </Box>
        </Box>
      )
    }

    const barra = (
      <Box flexDirection="row" gap={1}>
        <Text dimColor size="caption">
          {dato ? `actualizado ${dato.actualizado.slice(11)}` : 'sin datos todavía…'}
        </Text>
        <Button key="configurar" label="Configurar" onPress={() => void abrirSetup($)} />
        <Button
          key="flotante"
          label={flotante ? 'Apagar widget flotante' : 'Encender widget flotante'}
          onPress={() => void widget($, !flotante)}
        />
      </Box>
    )

    if (!dato) {
      return (
        <Box flexDirection="column" gap={1}>
          {barra}
          <Text dimColor>
            {!rutas
              ? 'No encontré Python (probé python, python3 y py). Instálalo para ver los datos.'
              : rutas.faltan.includes('psutil')
                ? `Falta el paquete psutil: ${rutas.python} -m pip install psutil`
                : 'Arrancando el recolector de datos…'}
          </Text>
        </Box>
      )
    }

    // Iconos (sistema monocromo, marcas en tono suave): se leen una vez y quedan en memoria.
    const png = new Map<string, string>()
    for (const x of [...dato.secciones, ...dato.secciones.flatMap(s => s.filas)]) {
      if (x.img) png.set(x.img, await logo($, x.img))
    }
    const icono = (img: string | undefined, ic: string) => {
      const src = img ? png.get(img) : undefined
      return src ? <Image source={{ png: src }} columns={2} rows={1} alt={img ?? ' '} /> : <Text>{ic}</Text>
    }

    const secciones = dato.secciones.map(s => {
      const cerrada = cerradas.includes(s.id)
      const resumen = s.filas
        .filter(f => s.resumen.includes(f.clave))
        .map(f => f.txt.replace('queda ', ''))
        .join(' · ')
      return (
        <Box key={`s-${s.id}`} flexDirection="column" borderStyle="round" paddingX={1}>
          <Box flexDirection="row" gap={1}>
            {icono(s.img, s.icono)}
            <Button
              key={`sec-${s.id}`}
              plain
              label={`${cerrada ? '▸' : '▾'} ${s.titulo}`}
              onPress={() =>
                void update($, colapsadas, l => (l.includes(s.id) ? l.filter(x => x !== s.id) : [...l, s.id]))
              }
            />
          </Box>
          {cerrada ? (
            <Text dimColor size="caption">
              {resumen}
            </Text>
          ) : (
            s.filas.map(f => (
              <Box key={`f-${f.clave}`} flexDirection="column">
                <Box flexDirection="row" gap={1}>
                  {icono(f.img, f.icono)}
                  <Box width={18}>
                    <Text dimColor>{f.titulo}</Text>
                  </Box>
                  <Box width={14}>
                    {f.pct === null ? (
                      <Text dimColor> </Text>
                    ) : (
                      <Progress label={f.titulo} value={f.pct} max={100} valueText={f.txt} color={COLOR[f.nivel]} />
                    )}
                  </Box>
                  <Text color={COLOR[f.nivel]} weight="semibold">
                    {f.txt}
                  </Text>
                </Box>
                {f.sub !== '' && (
                  <Box paddingLeft={3}>
                    <Text dimColor size="caption">
                      {f.sub}
                    </Text>
                  </Box>
                )}
              </Box>
            ))
          )}
        </Box>
      )
    })

    const rep = (await read($, catalogo))?.reparto
    const sinElegir = rep?.alcance === ''
    const proyectoApagado = rep?.alcance === 'proyecto' && !proyectoActivo()
    return (
      <Box flexDirection="column" gap={1}>
        {barra}
        {sinElegir && (
          <Box key="bienvenida" flexDirection="column" borderStyle="round" paddingX={1}>
            <Text weight="semibold">¿Quieres que Claude reparta el trabajo entre tus IAs?</Text>
            <Text dimColor size="caption">
              Cuando a tu cuenta de Claude le quede poco, Claude solo planifica y revisa, y manda el resto a tus otras IAs (Codex, Gemini…) según su cupo. Cada envío te pide permiso.
            </Text>
            <Box flexDirection="row" gap={1}>
              <Button key="bv-todas" label="En todas mis sesiones (recomendado)" onPress={() => void elegirAlcance($, 'todas')} />
              <Button key="bv-proyecto" label="Solo en este proyecto" onPress={() => void elegirAlcance($, 'proyecto')} />
              <Button key="bv-no" label="No, gracias" onPress={() => void elegirAlcance($, 'ninguna')} />
            </Box>
          </Box>
        )}
        {proyectoApagado && (
          <Box flexDirection="row" gap={1}>
            <Text dimColor size="caption">
              Reparto entre IAs apagado en este proyecto.
            </Text>
            <Button key="activar-aqui" label="Activar aquí" onPress={() => void elegirAlcance($, 'proyecto')} />
          </Box>
        )}
        {(dato.trabajos ?? []).length > 0 && (
          <Box key="trabajos" flexDirection="column" borderStyle="round" paddingX={1}>
            <Text weight="semibold">Trabajando ahora</Text>
            {(dato.trabajos ?? []).map(t => (
              <Box key={`t-${t.id}`} flexDirection="column">
                <Box flexDirection="row" gap={1}>
                  <Text color={t.estado === 'corriendo' ? 'suggestion' : t.estado === 'terminado' ? 'success' : t.estado === 'fallido' ? 'error' : t.estado === 'sin_cupo' ? 'warning' : 'inactive'}>
                    {t.estado === 'corriendo' ? '●' : t.estado === 'terminado' ? '✔' : t.estado === 'fallido' ? '✖' : t.estado === 'sin_cupo' ? '⏸' : '·'}
                  </Text>
                  <Text weight="semibold">{t.ia}</Text>
                  <Text dimColor size="caption">
                    {`${t.modelo ? `${t.modelo} · ` : ''}${t.cuenta ? `cuenta ${t.cuenta} · ` : ''}${t.estado} · ${t.minutos} min · ${t.proyecto}${cupoTrabajo(t)}`}
                  </Text>
                </Box>
                <Box paddingLeft={2}>
                  <Text dimColor size="caption">
                    {`→ ${t.archivos.join(', ')}${t.nota ? ` · ${t.nota}` : ''}`}
                  </Text>
                </Box>
              </Box>
            ))}
          </Box>
        )}
        {secciones}
      </Box>
    )
  })
}
