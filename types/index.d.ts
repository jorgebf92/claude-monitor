/** Una fila del monitor, tal como la escribe widget.pyw en estado.json. */
export type Fila = {
  icono: string
  /** nombre del PNG en <datos>/iconos (versiones nuevas del recolector) */
  img?: string
  titulo: string
  clave: string
  txt: string
  sub: string
  pct: number | null
  nivel: 'ok' | 'warn' | 'bad' | 'dim' | 'fg' | 'acc'
}

export type Seccion = {
  id: string
  icono: string
  img?: string
  titulo: string
  resumen: string[]
  filas: Fila[]
}

export type Estado = {
  actualizado: string
  epoch: number
  pid: number
  firma?: string
  secciones: Seccion[]
  /** Trabajos delegados en curso o de la última hora (collector/trabajos.py). */
  trabajos?: TrabajoBreve[]
  /** opencode está instalado (se le puede delegar). */
  opencode?: boolean
}

export type TrabajoBreve = {
  id: string
  ia: string
  modelo: string
  /** Cuenta extra de Codex con que corre; vacío = la principal. */
  cuenta?: string
  estado: 'preparando' | 'corriendo' | 'terminado' | 'fallido' | 'sin_cupo' | 'aplicado' | 'descartado' | 'descartando'
  archivos: string[]
  nota: string
  proyecto: string
  minutos: number
  /** Cupo que gastó al terminar, en puntos de cada ventana (5h, semana). */
  gasto_pct?: { '5h'?: number; semana?: number } | null
  /** Lo que se estimó al delegarlo. */
  estimado_pct?: { '5h'?: { probable: number; alto: number }; semana?: { probable: number; alto: number } } | null
  /** opencode: tokens que gastó y lo que costó en USD (0 en los modelos gratis). */
  tokens?: number | null
  costo_usd?: number | null
}

/** Un punto del diagnóstico (`widget.pyw --ctl diagnostico`). ok null: opcional, sin configurar. */
export type Chequeo = {
  id: string
  grupo: string
  nombre: string
  ok: boolean | null
  detalle: string
  arreglo: string
  instalar: boolean
}

export type Cuenta = { nombre: string; dir: string }

export type Diagnostico = {
  diagnostico: Chequeo[]
  valores: Record<string, string | number | boolean>
  cuentas: { claude: Cuenta[]; codex: Cuenta[] }
}

/** Un modelo al que tiene acceso una cuenta (`widget.pyw --ctl modelos`). */
export type Modelo = {
  id: string
  nombre: string
  consumo: 'muy bajo' | 'bajo' | 'medio' | 'alto' | 'muy alto' | 'sin dato' | 'gratis'
  precio: [number, number] | null
  uso: string
  orquestador: boolean
  /** opencode: cobra por uso con una clave de API (no sale de ningún plan). */
  pago?: boolean
}

export type Reparto = {
  umbral_pct: number
  orquestador: string
  subagente: string
  codex: string
  gemini: string
  agy_claude: string
  /** Modelo para delegar a tus otras cuentas de Claude (ia «claude»). */
  claude: string
  /** Modelo de opencode (proveedor/modelo); vacío: el primero gratis, NVIDIA primero. */
  opencode?: string
  /**
   * Dónde se aplican las reglas: '' sin elegir todavía; 'proyecto': solo en las carpetas de `proyectos`;
   * 'sesion': solo en las sesiones donde se activan con /monitor reglas sesion.
   */
  alcance: '' | 'todas' | 'proyecto' | 'sesion' | 'ninguna'
  proyectos: string[]
}

export type Catalogo = {
  modelos: { epoch: number; avisos: string[]; claude: Modelo[]; codex: Modelo[]; agy: Modelo[]; opencode?: Modelo[] }
  reparto: Reparto
}

declare module 'claude-code' {
  interface PluginState {
    monitor: {
      estado: Shaped<Estado | null>
      colapsadas: Shaped<string[]>
      widgetEncendido: Shaped<boolean>
      vista: Shaped<'datos' | 'setup'>
      diag: Shaped<Diagnostico | null>
      aviso: Shaped<string>
      catalogo: Shaped<Catalogo | null>
      reglasAqui: Shaped<boolean>
      reglasVistas: Shaped<string | null>
    }
  }
}
