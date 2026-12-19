#!/usr/bin/env python3
"""Servidor MCP + MCP App (SEP-1865) para Monitor en Google Antigravity y Antigravity IDE.

Expone:
1. Recurso UI `ui://monitor/app.html` (`text/html;profile=mcp-app`) con entrypoints `aux_pane` y `global`.
2. Las 10 herramientas originales de reparto y multimedia de Monitor (`opciones_delegar`, `estimar_cupo`,
   `delegar`, `continuar_trabajo`, `trabajos`, `trabajo_diff`, `aplicar_trabajo`, `descartar_trabajo`, `hablar`,
   `transcribir`), adaptadas para funcionar desde Antigravity (incluyendo delegación a la cuenta principal de Claude).
3. Herramientas de gestión del Monitor (`monitor_panel`, `monitor_widget`, `monitor_reglas`, `monitor_cuentas`,
   `monitor_config`).
4. Herramientas internas `visibility: ["app"]` (`app_poll`, `app_setup_data`, `app_action`) para que el panel
   lateral refresque cada 5 s y guarde ajustes sin gastar tokens del modelo.
"""
from __future__ import annotations

import base64
import concurrent.futures
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from typing import Any

WIN = sys.platform == "win32"
NO_WIN = 0x08000000 if WIN else 0

SERVER_DIR = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT = os.environ.get("PLUGIN_ROOT") or os.path.dirname(SERVER_DIR)
COLLECTOR_SCRIPT = os.path.join(PLUGIN_ROOT, "collector", "widget.pyw")
UI_HTML_PATH = os.environ.get("MONITOR_APP_HTML") or os.path.join(SERVER_DIR, "ui_app.html")
HOME = os.path.expanduser("~")
DATOS_DIR = os.environ.get("MONITOR_DATOS") or os.path.join(HOME, "monitor-widget")
PLUGIN_DATA = os.environ.get("PLUGIN_DATA") or DATOS_DIR

APP_URI = "ui://monitor/app.html"
VIEJO_S = 30.0
RESERVED_FLAGS = ("--mantener-datos", "--refrescar")
JOB_ID = re.compile(
    r"[0-9]{4}-[0-9]{6}-(?:codex|gemini|agyclaude|claude|opencode)(?:-(?:[1-9]|[1-9][0-9]))?",
    re.ASCII,
)

_stdout_lock = threading.Lock()
_last_spawn_ts = 0.0
_last_restart_ts = 0.0
_icons_cache: dict[str, str] = {}


def _secrets_file() -> str:
    return os.path.join(DATOS_DIR, ".secrets_agy.json")


def _sesiones_file() -> str:
    return os.path.join(DATOS_DIR, "sesiones_agy.json")


def _validate_str(value: str, field: str) -> str:
    if "\x00" in value:
        raise ValueError(f"{field} contiene caracteres nulos no válidos")
    if value in RESERVED_FLAGS:
        raise ValueError(f"{field} contiene una opción reservada del controlador")
    return value


def _validate_archivos(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        raise ValueError("archivos debe ser una lista de rutas")
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str) or "|" in item or "\x00" in item:
            raise ValueError("archivos debe contener rutas válidas sin |")
        clean = item.strip()
        if clean in RESERVED_FLAGS:
            raise ValueError("archivos contiene una opción reservada")
        if clean:
            out.append(clean)
    return out


def _validate_job_id(tid: str) -> str:
    _validate_str(tid, "id")
    if not JOB_ID.fullmatch(tid):
        raise ValueError("ID de trabajo no válido")
    try:
        jobs_dir = (Path(DATOS_DIR) / "trabajos").resolve()
        job_dir = (jobs_dir / tid).resolve()
    except (OSError, RuntimeError) as exc:
        raise ValueError("No se pudo verificar la ruta del trabajo") from exc
    if job_dir.parent != jobs_dir:
        raise ValueError("La ruta del trabajo sale del directorio de trabajos")
    return tid


def _djb2_firma(texto: str) -> str:
    if not texto:
        return ""
    h = 5381
    for ch in texto:
        h = ((h * 33) ^ ord(ch)) & 0xFFFFFFFF
    chars = "0123456789abcdefghijklmnopqrstuvwxyz"
    if h == 0:
        return "0"
    out = []
    while h:
        h, rem = divmod(h, 36)
        out.append(chars[rem])
    return "".join(reversed(out))


def _leer_secretos() -> dict[str, str]:
    for ruta in (_secrets_file(), os.path.join(PLUGIN_DATA, "secrets.json")):
        try:
            if os.path.isfile(ruta):
                d = json.load(open(ruta, encoding="utf-8"))
                if isinstance(d, dict):
                    return {k: str(v).strip() for k, v in d.items() if isinstance(v, str)}
        except Exception:
            continue
    return {}


def _guardar_secreto(clave: str, valor: str) -> None:
    if clave not in ("openrouter_key", "nvidia_key"):
        raise ValueError(f"Secreto desconocido: {clave}")
    sec_path = _secrets_file()
    os.makedirs(os.path.dirname(sec_path), exist_ok=True)
    actual = _leer_secretos()
    val = (valor or "").strip()
    if val:
        actual[clave] = val
    else:
        actual.pop(clave, None)
    tmp = sec_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(actual, f, ensure_ascii=False, indent=1)
    if not WIN:
        try:
            os.chmod(tmp, 0o600)
        except Exception:
            pass
    os.replace(tmp, sec_path)


def _entorno_ctl() -> tuple[dict[str, str], str]:
    sec = _leer_secretos()
    or_key = sec.get("openrouter_key") or os.environ.get("MONITOR_OPENROUTER_KEY", "").strip()
    nv_key = sec.get("nvidia_key") or os.environ.get("MONITOR_NVIDIA_KEY", "").strip()
    firma = _djb2_firma(f"{or_key}|{nv_key}") if (or_key or nv_key) else ""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["MONITOR_HOST"] = "antigravity"
    env["MONITOR_DATOS"] = DATOS_DIR
    env["MONITOR_SECRETS_FILE"] = _secrets_file()
    if or_key:
        env["MONITOR_OPENROUTER_KEY"] = or_key
    if nv_key:
        env["MONITOR_NVIDIA_KEY"] = nv_key
    if firma:
        env["MONITOR_FIRMA"] = firma
    return env, firma


def run_ctl(accion: str, extra: list[str] | None = None, timeout_s: float = 35.0) -> dict[str, Any] | None:
    """Ejecuta `widget.pyw --ctl <accion>` usando el mismo intérprete Python."""
    env, _ = _entorno_ctl()
    py = sys.executable.replace("pythonw.exe", "python.exe") if WIN else sys.executable
    cmd = [py, COLLECTOR_SCRIPT, "--ctl", accion, *(extra or [])]
    try:
        r = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            creationflags=NO_WIN,
            env=env,
            stdin=subprocess.DEVNULL,
        )
        lines = [ln.strip() for ln in (r.stdout or "").splitlines() if ln.strip()]
        if not lines:
            return None
        last = lines[-1]
        if not last.startswith("{"):
            return None
        return json.loads(last)
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def _leer_estado_disco() -> dict[str, Any] | None:
    ruta = os.path.join(DATOS_DIR, "estado.json")
    try:
        if not os.path.isfile(ruta):
            return None
        return json.load(open(ruta, encoding="utf-8"))
    except Exception:
        return None


def _asegurar_recolector() -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Lee estado.json; si está viejo o no existe, arranca `datos-on` en segundo plano."""
    global _last_spawn_ts, _last_restart_ts
    _, firma = _entorno_ctl()
    dato = _leer_estado_disco()
    ahora = time.time()
    viejo = not dato or (ahora - float(dato.get("epoch") or 0)) > VIEJO_S
    status = None
    if viejo and (ahora - _last_spawn_ts) > 20.0:
        _last_spawn_ts = ahora
        status = run_ctl("datos-on", timeout_s=15.0)
        for _ in range(6):
            time.sleep(0.35)
            dato = _leer_estado_disco()
            if dato and (time.time() - float(dato.get("epoch") or 0)) <= VIEJO_S:
                break
    elif dato and not viejo and firma and (dato.get("firma") or "") != firma and (ahora - _last_restart_ts) > 30.0:
        _last_restart_ts = ahora
        status = run_ctl("reiniciar", timeout_s=15.0)
    return dato, status


def _cargar_iconos(forzar: bool = False) -> dict[str, str]:
    """Carga los iconos PNG de <datos>/iconos/*.png en base64 para la UI."""
    global _icons_cache
    if _icons_cache and not forzar:
        return _icons_cache
    carpeta = os.path.join(DATOS_DIR, "iconos")
    if not os.path.isdir(carpeta) or not os.listdir(carpeta):
        run_ctl("iconos", timeout_s=15.0)
    out: dict[str, str] = {}
    if os.path.isdir(carpeta):
        for fn in os.listdir(carpeta):
            if fn.lower().endswith(".png"):
                key = os.path.splitext(fn)[0]
                try:
                    raw = open(os.path.join(carpeta, fn), "rb").read()
                    out[key] = base64.b64encode(raw).decode("ascii")
                except Exception:
                    pass
    if out:
        _icons_cache = out
    return out


def _leer_reparto_rapido() -> dict[str, Any]:
    cfg_path = os.path.join(DATOS_DIR, "config.json")
    defecto = {
        "umbral_pct": 30,
        "orquestador": "gemini-4-carbon-high",
        "subagente": "claude-sonnet-5-5",
        "codex": "",
        "gemini": "gemini-4-neon-medium",
        "agy_claude": "claude-sonnet-5-5-medium",
        "claude": "claude-sonnet-5-5",
        "opencode": "",
        "alcance": "",
        "proyectos": [],
    }
    try:
        d = json.load(open(cfg_path, encoding="utf-8"))
        return {**defecto, **(d.get("reparto") or {})}
    except Exception:
        return defecto


def _set_sesion_activa(activa: bool) -> None:
    os.makedirs(DATOS_DIR, exist_ok=True)
    sf = _sesiones_file()
    payload = {"activa": activa, "updated_at": time.time()}
    tmp = sf + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f)
    os.replace(tmp, sf)


def _sesion_activa() -> bool:
    try:
        d = json.load(open(_sesiones_file(), encoding="utf-8"))
        return bool(d.get("activa")) and (time.time() - float(d.get("updated_at") or 0) < 18 * 3600)
    except Exception:
        return False


def _secrets_status() -> dict[str, bool]:
    sec = _leer_secretos()
    cfg_or = False
    try:
        cfg = json.load(open(os.path.join(DATOS_DIR, "config.json"), encoding="utf-8"))
        cfg_or = bool(cfg.get("openrouter_api_key"))
    except Exception:
        pass
    opencode_nv = False
    for base in (os.environ.get("XDG_DATA_HOME") or os.path.join(HOME, ".local", "share"),):
        try:
            d = json.load(open(os.path.join(base, "opencode", "auth.json"), encoding="utf-8"))
            opencode_nv = bool((d.get("nvidia") or {}).get("key"))
        except Exception:
            pass
    return {
        "openrouter_configured": bool(sec.get("openrouter_key") or os.environ.get("OPENROUTER_API_KEY") or cfg_or),
        "openrouter_in_plugin": bool(sec.get("openrouter_key")),
        "nvidia_configured": bool(sec.get("nvidia_key") or os.environ.get("NVIDIA_API_KEY") or opencode_nv),
        "nvidia_in_plugin": bool(sec.get("nvidia_key")),
    }


def _resumen_markdown(dato: dict[str, Any] | None, widget_on: bool) -> str:
    if not dato:
        return (
            "⏳ **Monitor arrancando el recolector de datos…**\n"
            "El panel interactivo se actualizará automáticamente en unos segundos (sin gastar tokens)."
        )
    lineas = [
        f"### 📊 Monitor IA & Sistema (actualizado `{str(dato.get('actualizado', ''))[11:]}` · widget flotante: `{'encendido' if widget_on else 'apagado'}`)"
    ]
    trabajos = dato.get("trabajos") or []
    if trabajos:
        lineas.append("\n**Trabajando ahora:**")
        for t in trabajos:
            lineas.append(
                f"- `{t.get('id')}` · **{t.get('ia')}** ({t.get('modelo') or 'default'}) · `{t.get('estado')}` · {t.get('minutos')} min → `{', '.join(t.get('archivos') or [])}`"
            )
    for sec in dato.get("secciones") or []:
        lineas.append(f"\n**{sec.get('titulo')}**")
        for f in sec.get("filas") or []:
            sub = f" _({f['sub']})_" if f.get("sub") else ""
            lineas.append(f"- **{f.get('titulo')}**: {f.get('txt')}{sub}")
    return "\n".join(lineas)


def _resumen_diagnostico_md(diag: dict[str, Any] | None) -> str:
    if not diag or not diag.get("diagnostico"):
        return "No se pudo ejecutar el diagnóstico del Monitor."
    marca = {True: "✅", False: "❌", None: "➖"}
    items = diag["diagnostico"]
    pend = sum(1 for c in items if c.get("ok") is False)
    lineas = [
        f"### ⚙️ Configuración del Monitor ({f'{pend} punto(s) por arreglar' if pend else 'Todo lo configurado funciona'})"
    ]
    grupos: list[str] = []
    for c in items:
        if c["grupo"] not in grupos:
            grupos.append(c["grupo"])
    for g in grupos:
        lineas.append(f"\n**{g}**")
        for c in items:
            if c["grupo"] != g:
                continue
            m = marca.get(c.get("ok"), "➖")
            arr = f" → _{c['arreglo']}_" if c.get("arreglo") else ""
            lineas.append(f"- {m} **{c['nombre']}**: {c.get('detalle', '')}{arr}")
    return "\n".join(lineas)


# ==============================================================================
# Definición de Herramientas MCP
# ==============================================================================

PANE_META = {
    "ui": {
        "resourceUri": APP_URI,
        "visibility": ["model", "app"],
    },
    "com.google.antigravity/ui": {
        "entrypoints": [
            {"type": "aux_pane", "title": "Monitor"},
            {"type": "global", "title": "Monitor"},
        ]
    },
}

APP_ONLY_META = {
    "ui": {
        "visibility": ["app"],
    }
}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "monitor_panel",
        "title": "Monitor IA & Sistema",
        "description": (
            "Abre el panel interactivo Monitor (cuotas de 5h y semanales de Claude, Codex, Gemini/Claude en Antigravity, "
            "Colab, OpenRouter, NVIDIA, opencode; CPU, RAM, GPU, discos y salud del VPS; trabajos delegados) o su vista de "
            "configuración guiada (`vista: 'setup'`). El panel se actualiza solo cada 5 s sin gastar tokens."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "vista": {
                    "type": "string",
                    "enum": ["datos", "setup"],
                    "description": "'datos' (por defecto) muestra el Monitor en vivo; 'setup' abre Configurar (/monitor setup).",
                },
                "refrescar": {
                    "type": "boolean",
                    "description": "Si es true, pide al recolector actualizar las cuotas remotas inmediatamente.",
                },
            },
        },
        "annotations": {"readOnlyHint": True},
        "_meta": PANE_META,
    },
    {
        "name": "monitor_widget",
        "title": "Widget flotante de escritorio",
        "description": "Enciende, apaga o alterna el widget flotante siempre visible en el escritorio (/widget).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "estado": {
                    "type": "string",
                    "enum": ["toggle", "on", "off"],
                    "description": "'on' para encender, 'off' para apagar, 'toggle' (por defecto) para alternar.",
                }
            },
        },
    },
    {
        "name": "monitor_reglas",
        "title": "Reglas de reparto entre IAs",
        "description": (
            "Configura o consulta dónde está activo el reparto automático de trabajo entre IAs "
            "(/monitor reglas todas | proyecto | sesion | off | estado)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "alcance": {
                    "type": "string",
                    "enum": ["estado", "todas", "proyecto", "sesion", "off"],
                    "description": "Dónde aplicar las reglas de reparto entre IAs.",
                },
                "proyecto": {
                    "type": "string",
                    "description": "Ruta absoluta del proyecto actual (requerido cuando alcance='proyecto').",
                },
            },
        },
    },
    {
        "name": "monitor_cuentas",
        "title": "Gestión de cuentas extra de Claude y Codex",
        "description": (
            "Lista las cuentas vinculadas con su cupo restante (`listar`), abre una terminal para iniciar sesión y vincular "
            "otra cuenta de Claude (`vincular_claude`), añade una carpeta de cuenta (`agregar`) o la desvincula (`quitar`)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "accion": {
                    "type": "string",
                    "enum": ["listar", "vincular_claude", "esperar_claude", "agregar", "quitar"],
                    "description": "Acción a realizar sobre las cuentas.",
                },
                "tipo": {
                    "type": "string",
                    "enum": ["claude", "codex"],
                    "description": "Servicio de la cuenta (claude o codex).",
                },
                "nombre": {
                    "type": "string",
                    "description": "Nombre corto de la cuenta (ej. 'Trabajo').",
                },
                "carpeta": {
                    "type": "string",
                    "description": "Carpeta de configuración (ej. '~/.claude-trabajo' o '~/.codex-trabajo').",
                },
            },
        },
    },
    {
        "name": "monitor_config",
        "title": "Diagnóstico y ajustes del Monitor",
        "description": (
            "Ejecuta diagnóstico (`diagnostico`), instala dependencias opcionales (`instalar`: psutil, Pillow, colab, riva), "
            "cambia ajustes (`config_set`: vps_host, colab_unidades_mes, openrouter_alerta_usd, intervalo_remoto_s, opencode_pago), "
            "lista modelos (`modelos`) o cambia modelos del reparto (`reparto_set`)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "accion": {
                    "type": "string",
                    "enum": ["diagnostico", "instalar", "config_set", "reparto_set", "modelos"],
                },
                "clave": {"type": "string", "description": "ID a instalar o clave a modificar."},
                "valor": {"type": "string", "description": "Nuevo valor para config_set o reparto_set."},
                "refrescar": {"type": "boolean", "description": "Para 'modelos': volver a consultar proveedores."},
            },
            "required": ["accion"],
        },
    },
    {
        "name": "opciones_delegar",
        "title": "Opciones para delegar trabajo",
        "description": (
            "Antes de delegar: devuelve las IAs instaladas (Codex, Gemini en Antigravity, Claude en Antigravity, "
            "cuentas de Claude Code incluyendo la principal y extras, y opencode/NVIDIA), sus cuentas con el cupo que queda "
            "(5 h y semana) y sus modelos con el nivel de consumo."
        ),
        "inputSchema": {"type": "object", "properties": {}},
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "estimar_cupo",
        "title": "Estimar cupo antes de delegar",
        "description": (
            "Antes de delegar: calcula cuánto cupo gastará un trabajo en esa cuenta (5 h y semana, probable y alto), "
            "lo que queda, si alcanza (sí / justo / no) y, si no, qué archivos caben ahora y en qué otras cuentas cabe el resto."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "ia": {"type": "string", "enum": ["codex", "gemini", "agy_claude", "claude", "opencode"]},
                "encargo": {"type": "string", "description": "El encargo completo que vas a mandar."},
                "archivos": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Archivos o carpetas (terminadas en /) que reservará, en orden de prioridad.",
                },
                "proyecto": {"type": "string", "description": "Ruta absoluta de la carpeta del proyecto."},
                "modelo": {"type": "string", "description": "Vacío: el elegido en la configuración del Monitor."},
                "cuenta": {
                    "type": "string",
                    "description": "En codex o claude: nombre de la cuenta ('principal' o cuenta extra).",
                },
            },
            "required": ["ia", "encargo", "archivos", "proyecto"],
        },
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "delegar",
        "title": "Delegar trabajo aislado a otra IA",
        "description": (
            "Delega una tarea a otra IA (codex, gemini, agy_claude, claude u opencode) en una copia aislada del proyecto "
            "(worktree de git con rama propia, o copia de carpeta). Reserva los archivos para que dos trabajos nunca se pisen. "
            "Corre en segundo plano gastando el cupo de esa cuenta. Mantén seguimiento con `trabajos` y `trabajo_diff`, y luego `aplicar_trabajo`."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "ia": {
                    "type": "string",
                    "enum": ["codex", "gemini", "agy_claude", "claude", "opencode"],
                    "description": "IA destino. claude y opencode solo leen y editan archivos en su copia (sin correr comandos).",
                },
                "encargo": {
                    "type": "string",
                    "description": "Instrucciones completas con todo el contexto (el agente delegado no ve esta conversación).",
                },
                "archivos": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Archivos o carpetas (terminadas en /) relativos al proyecto que puede crear o modificar (incluye auxiliares).",
                },
                "proyecto": {"type": "string", "description": "Ruta absoluta de la carpeta del proyecto."},
                "modelo": {"type": "string", "description": "Modelo elegido (vacío = predeterminado en Monitor)."},
                "cuenta": {"type": "string", "description": "Cuenta elegida en codex o claude ('principal' o nombre extra)."},
            },
            "required": ["ia", "encargo", "archivos", "proyecto"],
        },
    },
    {
        "name": "continuar_trabajo",
        "title": "Continuar trabajo cortado",
        "description": (
            "Continúa un trabajo que quedó en estado `sin_cupo` o `fallido` con otra IA o cuenta sobre la misma copia aislada, "
            "conservando todo lo que ya avanzó."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "ID del trabajo cortado."},
                "ia": {"type": "string", "enum": ["codex", "gemini", "agy_claude", "claude", "opencode"]},
                "modelo": {"type": "string", "description": "Vacío: el elegido en Monitor."},
                "cuenta": {"type": "string", "description": "Cuenta para codex o claude."},
            },
            "required": ["id", "ia"],
        },
    },
    {
        "name": "trabajos",
        "title": "Estado de trabajos delegados",
        "description": (
            "Sin `id`: lista los 30 trabajos delegados más recientes. Con `id`: muestra el detalle, archivos cambiados, "
            "archivos fuera de reserva y el final de la respuesta del agente."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "Opcional. ID del trabajo a inspeccionar."}
            },
        },
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "trabajo_diff",
        "title": "Ver diff de un trabajo delegado",
        "description": "Devuelve el `git diff` completo de un trabajo delegado contra el estado base del proyecto.",
        "inputSchema": {
            "type": "object",
            "properties": {"id": {"type": "string", "description": "ID del trabajo."}},
            "required": ["id"],
        },
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "aplicar_trabajo",
        "title": "Aplicar cambios de un trabajo al proyecto",
        "description": (
            "Lleva al proyecto los cambios de un trabajo terminado y limpia su copia aislada. Verifica antes el diff con "
            "la skill `revisar-alcance`. Se niega si tocó archivos fuera de reserva (salvo `forzar: true`) o si esos archivos "
            "cambiaron mientras tanto en el proyecto."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "ID del trabajo terminado."},
                "forzar": {
                    "type": "boolean",
                    "description": "Aplicar aunque haya tocado archivos fuera de la reserva o haya fallado.",
                },
            },
            "required": ["id"],
        },
        "annotations": {"destructiveHint": True},
    },
    {
        "name": "descartar_trabajo",
        "title": "Descartar trabajo delegado",
        "description": "Detiene un trabajo delegado si sigue corriendo, borra su copia aislada y libera la reserva de archivos.",
        "inputSchema": {
            "type": "object",
            "properties": {"id": {"type": "string", "description": "ID del trabajo."}},
            "required": ["id"],
        },
        "annotations": {"destructiveHint": True},
    },
    {
        "name": "hablar",
        "title": "Texto a voz gratis (NVIDIA Magpie TTS)",
        "description": (
            "Convierte texto en voz WAV mono 44,1 kHz con NVIDIA Magpie TTS (gratis con clave de NVIDIA). "
            "Voces es-US: Diego, Isabela, Sofia, Mia, Aria, Louise, Ray, Jason, Leo, Pascal (y emociones Diego.Happy, Isabela.Calm...). "
            "Otros idiomas: en-US, fr-FR, de-DE, it-IT, pt-BR, zh-CN, ja-JP, ko-KR, hi-IN, vi-VN, ar-XA."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "texto": {"type": "string", "description": "Texto a sintetizar."},
                "voz": {"type": "string", "description": "Vacío: Diego. Ej.: Isabela, Diego.Happy, Sofia."},
                "idioma": {"type": "string", "description": "Vacío: es-US."},
                "salida": {"type": "string", "description": "Ruta absoluta del .wav (vacío = ~/monitor-widget/multimedia/)."},
            },
            "required": ["texto"],
        },
    },
    {
        "name": "transcribir",
        "title": "Transcribir audio o video gratis (NVIDIA Nemotron Omni)",
        "description": (
            "Transcribe un archivo de audio (.wav, .mp3) o video (mp4, m4a, ogg con ffmpeg) con NVIDIA Nemotron 3 Nano Omni "
            "(gratis con clave de NVIDIA, hasta ~20 MB de audio)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "archivo": {"type": "string", "description": "Ruta absoluta del archivo de audio o video."},
                "indicacion": {"type": "string", "description": "Indicación adicional opcional."},
            },
            "required": ["archivo"],
        },
        "annotations": {"readOnlyHint": True},
    },
    # ---------------- Herramientas exclusivas de la UI (ocultas al modelo) ----------------
    {
        "name": "app_poll",
        "title": "Refresco interno del panel Monitor",
        "description": "Lectura periódica de estado.json para la interfaz gráfica sin gastar tokens.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "incluir_iconos": {"type": "boolean"},
                "esperar_nombre": {"type": "string"},
                "esperar_carpeta": {"type": "string"},
            },
        },
        "_meta": APP_ONLY_META,
    },
    {
        "name": "app_setup_data",
        "title": "Datos de configuración para la UI",
        "description": "Carga diagnóstico, catálogo de modelos y estado de claves para la vista Configurar.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "refrescar_modelos": {"type": "boolean"},
            },
        },
        "_meta": APP_ONLY_META,
    },
    {
        "name": "app_action",
        "title": "Acción interactiva desde la UI del Monitor",
        "description": "Ejecuta acciones de botones y formularios del panel Monitor.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "accion": {"type": "string"},
                "clave": {"type": "string"},
                "valor": {"type": "string"},
                "tipo": {"type": "string"},
                "nombre": {"type": "string"},
                "carpeta": {"type": "string"},
                "encender": {"type": "boolean"},
            },
            "required": ["accion"],
        },
        "_meta": APP_ONLY_META,
    },
]


# ==============================================================================
# Ejecución de Herramientas
# ==============================================================================

def _ok_text(texto: str, structured: dict[str, Any] | None = None) -> dict[str, Any]:
    res: dict[str, Any] = {"content": [{"type": "text", "text": texto}]}
    if structured is not None:
        res["structuredContent"] = structured
    return res


def _err_text(texto: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": f"Error: {texto}"}], "isError": True}


def _strip_ctl_meta(r: dict[str, Any]) -> dict[str, Any]:
    ignorar = {"plataforma", "python", "datos", "config", "estado", "logos", "faltan", "ok"}
    return {k: v for k, v in r.items() if k not in ignorar}


def handle_tool_call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    def s(k: str, d: str = "") -> str:
        val = args.get(k)
        if val is None:
            return d
        if not isinstance(val, str):
            raise ValueError(f"{k} debe ser texto")
        return _validate_str(val.strip(), k)

    try:
        return _dispatch_tool(name, args, s)
    except ValueError as exc:
        return _err_text(str(exc))


def _dispatch_tool(name: str, args: dict[str, Any], s: Any) -> dict[str, Any]:
    # 1. Panel principal MCP App
    if name == "monitor_panel":
        vista = s("vista", "datos")
        if vista not in ("datos", "setup"):
            vista = "datos"
        if args.get("refrescar") is True:
            run_ctl("actualizar", timeout_s=15.0)
        dato, status = _asegurar_recolector()
        if status is None:
            status = run_ctl("status", timeout_s=10.0) or {}
        widget_on = bool(status.get("ventana"))
        payload: dict[str, Any] = {
            "vista": vista,
            "estado": dato,
            "widgetEncendido": widget_on,
            "iconos": _cargar_iconos(),
            "reparto": _leer_reparto_rapido(),
            "sesionActiva": _sesion_activa(),
            "secretsStatus": _secrets_status(),
            "datosDir": DATOS_DIR,
        }
        if vista == "setup":
            d_raw = run_ctl("diagnostico", timeout_s=30.0) or {}
            m_raw = run_ctl("modelos", timeout_s=90.0) or {}
            payload["diag"] = {
                "diagnostico": d_raw.get("diagnostico") or [],
                "valores": d_raw.get("valores") or {},
                "cuentas": d_raw.get("cuentas") or {"claude": [], "codex": []},
            }
            if m_raw.get("modelos") and m_raw.get("reparto"):
                payload["catalogo"] = {"modelos": m_raw["modelos"], "reparto": m_raw["reparto"]}
            md = _resumen_diagnostico_md(payload["diag"])
        else:
            md = _resumen_markdown(dato, widget_on)
        return _ok_text(md, payload)

    # 2. Widget flotante
    if name == "monitor_widget":
        est = s("estado", "toggle").lower()
        antes = run_ctl("status", timeout_s=10.0)
        if not antes:
            return _err_text("No se pudo ejecutar el recolector con Python.")
        quiere = True if est == "on" else False if est == "off" else (not bool(antes.get("ventana")))
        info = run_ctl("ventana-on" if quiere else "ventana-off", ["--mantener-datos"], timeout_s=15.0)
        if not info:
            return _err_text("No respondió el control del widget.")
        if info.get("error"):
            return _err_text(str(info["error"]))
        enc = bool(info.get("ventana"))
        return _ok_text(
            "Widget flotante encendido en el escritorio." if enc else "Widget flotante apagado.",
            {"ventana": enc},
        )

    # 3. Reglas de reparto
    if name == "monitor_reglas":
        opc = s("alcance", "estado").lower()
        mapa = {"todas": "todas", "proyecto": "proyecto", "sesion": "sesion", "off": "ninguna", "ninguna": "ninguna"}
        if opc in mapa:
            alc = mapa[opc]
            _set_sesion_activa(alc == "sesion")
            r = run_ctl("reparto-set", ["alcance", alc], timeout_s=15.0)
            if not r or r.get("error"):
                return _err_text(str((r or {}).get("error") or "No se pudo guardar el alcance"))
            proy = s("proyecto") or os.getcwd()
            if alc == "proyecto" and proy:
                run_ctl("reparto-proyecto-add", [proy], timeout_s=15.0)
            textos = {
                "todas": "Reparto entre IAs activo en todas tus sesiones de Antigravity.",
                "proyecto": f"Reparto entre IAs activo en este proyecto ({proy}).",
                "sesion": "Reparto entre IAs activo en la sesión actual.",
                "ninguna": "Reparto entre IAs apagado.",
            }
            return _ok_text(textos[alc] + " Se aplicará automáticamente mediante el hook del plugin.")
        rep = _leer_reparto_rapido()
        alc_actual = rep.get("alcance") or ""
        donde = {
            "todas": "activo en todas tus sesiones",
            "proyecto": f"activo en {len(rep.get('proyectos') or [])} proyecto(s): {', '.join(rep.get('proyectos') or [])}",
            "sesion": "activo por sesión" + (" (activo ahora)" if _sesion_activa() else " (inactivo ahora)"),
            "ninguna": "apagado",
            "": "sin elegir todavía",
        }.get(alc_actual, alc_actual)
        return _ok_text(
            f"Reparto entre IAs: **{donde}** (umbral ahorro: `{rep.get('umbral_pct', 30)} %`). "
            "Opciones: `todas`, `proyecto`, `sesion`, `off`."
        )

    # 4. Cuentas extra
    if name == "monitor_cuentas":
        acc = s("accion", "listar").lower()
        tipo = s("tipo", "claude").lower()
        nombre = s("nombre")
        carpeta = s("carpeta")
        if acc == "listar":
            d = run_ctl("diagnostico", timeout_s=25.0) or {}
            dato, _ = _asegurar_recolector()
            filas_map = {
                f["clave"]: f.get("pct")
                for sec in (dato or {}).get("secciones", [])
                for f in sec.get("filas", [])
            }
            pct = lambda k: f"{round(filas_map[k])} %" if isinstance(filas_map.get(k), (int, float)) else "sin datos"
            cuentas = d.get("cuentas") or {"claude": [], "codex": []}
            out_lines = [
                f"- **Claude · principal**: queda `{pct('claude5')}` (5 h) · `{pct('claude7')}` (semana)",
                f"- **Codex · principal**: queda `{pct('codex5')}` (5 h) · `{pct('codex7')}` (semana)",
                f"- **Gemini (Antigravity)**: queda `{pct('gemini5')}` (5 h) · `{pct('gemini7')}` (semana)",
                f"- **Claude/GPT (Antigravity)**: queda `{pct('agy3p5')}` (5 h) · `{pct('agy3p7')}` (semana)",
            ]
            for c in cuentas.get("claude") or []:
                n = c["nombre"]
                out_lines.append(
                    f"- **Claude · {n}** (`{c['dir']}`): queda `{pct(f'claude5@{n}')}` (5 h) · `{pct(f'claude7@{n}')}` (semana)"
                )
            for c in cuentas.get("codex") or []:
                n = c["nombre"]
                out_lines.append(
                    f"- **Codex · {n}** (`{c['dir']}`): queda `{pct(f'codex5@{n}')}` (5 h) · `{pct(f'codex7@{n}')}` (semana)"
                )
            return _ok_text("### Cuentas monitoreadas\n" + "\n".join(out_lines))
        if acc == "vincular_claude":
            if not nombre:
                return _err_text("Indica un nombre para la cuenta extra (ej. 'Trabajo').")
            r = run_ctl("cuenta-preparar", [nombre], timeout_s=45.0)
            if not r or r.get("error"):
                return _err_text(str((r or {}).get("error") or "No se pudo preparar la cuenta."))
            if r.get("vinculada"):
                run_ctl("actualizar", timeout_s=10.0)
                return _ok_text(f"Cuenta **{r.get('nombre', nombre)}** vinculada: ya tenía sesión en `{r.get('carpeta')}`.")
            if r.get("abierta"):
                return _ok_text(
                    f"Se abrió una ventana de terminal con Claude Code para la cuenta **{r.get('nombre', nombre)}** "
                    f"(`{r.get('carpeta')}`). Inicia sesión allí con tu otra cuenta y luego llama a `monitor_cuentas` "
                    f"con `accion: 'esperar_claude'`, `nombre: '{r.get('nombre', nombre)}'`, `carpeta: '{r.get('carpeta')}'`."
                )
            return _ok_text(
                f"Ejecuta este comando en tu terminal para iniciar sesión en la cuenta **{nombre}** y luego confírmalo:\n"
                f"```\n{r.get('comando', '')}\n```"
            )
        if acc == "esperar_claude":
            r = run_ctl("cuenta-esperar", [nombre, carpeta], timeout_s=35.0)
            if r and r.get("vinculada"):
                run_ctl("actualizar", timeout_s=10.0)
                return _ok_text(f"✅ Cuenta **{nombre}** vinculada correctamente al Monitor.")
            return _ok_text(f"Aún no se detecta sesión iniciada en `{carpeta}` para **{nombre}**.")
        if acc == "agregar":
            r = run_ctl("cuenta-add", [tipo, nombre, carpeta], timeout_s=15.0)
            if not r or r.get("error"):
                return _err_text(str((r or {}).get("error") or "No se pudo añadir la cuenta."))
            run_ctl("actualizar", timeout_s=10.0)
            return _ok_text(f"Cuenta **{nombre}** ({tipo}) añadida con carpeta `{carpeta}`.")
        if acc == "quitar":
            r = run_ctl("cuenta-del", [tipo, nombre], timeout_s=15.0)
            if not r or r.get("error"):
                return _err_text(str((r or {}).get("error") or "No se pudo quitar la cuenta."))
            run_ctl("actualizar", timeout_s=10.0)
            return _ok_text(f"Cuenta **{nombre}** ({tipo}) desvinculada del Monitor.")

    # 5. Configuración / Diagnóstico CLI
    if name == "monitor_config":
        acc = s("accion")
        clave = s("clave")
        valor = s("valor")
        if acc == "diagnostico":
            d = run_ctl("diagnostico", timeout_s=30.0)
            return _ok_text(_resumen_diagnostico_md(d), d)
        if acc == "instalar":
            r = run_ctl("instalar", [clave], timeout_s=600.0)
            if not r or not r.get("ok"):
                return _err_text(str((r or {}).get("error") or (r or {}).get("salida") or "Falló la instalación"))
            run_ctl("actualizar", timeout_s=10.0)
            return _ok_text(f"✅ Instalado `{clave}`:\n{r.get('salida', '')}")
        if acc == "config_set":
            r = run_ctl("config-set", [clave, valor], timeout_s=15.0)
            if not r or not r.get("ok"):
                return _err_text(str((r or {}).get("error") or "No se pudo guardar"))
            run_ctl("actualizar", timeout_s=10.0)
            return _ok_text(f"Ajuste `{clave}` guardado como `{valor}`.")
        if acc == "reparto_set":
            r = run_ctl("reparto-set", [clave, valor], timeout_s=15.0)
            if not r or not r.get("ok"):
                return _err_text(str((r or {}).get("error") or "No se pudo guardar"))
            return _ok_text(f"Modelo/ajuste de reparto `{clave}` actualizado a `{valor}`.")
        if acc == "modelos":
            extra = ["--refrescar"] if args.get("refrescar") is True else []
            r = run_ctl("modelos", extra, timeout_s=120.0)
            if not r or not r.get("modelos"):
                return _err_text("No se pudo obtener el catálogo de modelos.")
            return _ok_text(json.dumps({"modelos": r["modelos"], "reparto": r.get("reparto")}, ensure_ascii=False, indent=2))

    # 6. Las 10 herramientas originales de Monitor
    if name in (
        "delegar",
        "estimar_cupo",
        "opciones_delegar",
        "trabajos",
        "trabajo_diff",
        "aplicar_trabajo",
        "continuar_trabajo",
        "descartar_trabajo",
        "hablar",
        "transcribir",
    ):
        r: dict[str, Any] | None = None
        if name == "delegar":
            archivos = _validate_archivos(args.get("archivos"))
            r = run_ctl(
                "trabajo-delegar",
                [s("ia"), s("modelo"), s("proyecto"), "|".join(archivos), s("encargo"), s("cuenta")],
                timeout_s=180.0,
            )
        elif name == "estimar_cupo":
            archivos = _validate_archivos(args.get("archivos"))
            r = run_ctl(
                "estimar-cupo",
                [s("ia"), s("modelo"), s("proyecto"), "|".join(archivos), s("encargo"), s("cuenta")],
                timeout_s=120.0,
            )
        elif name == "opciones_delegar":
            r = run_ctl("opciones-delegar", [], timeout_s=120.0)
        elif name == "trabajos":
            tid = s("id")
            if tid:
                _validate_job_id(tid)
            r = run_ctl("trabajo" if tid else "trabajos", [tid] if tid else [], timeout_s=30.0)
        elif name == "trabajo_diff":
            tid = _validate_job_id(s("id"))
            r = run_ctl("trabajo-diff", [tid], timeout_s=60.0)
        elif name == "aplicar_trabajo":
            tid = _validate_job_id(s("id"))
            extra = [tid, "forzar"] if args.get("forzar") is True else [tid]
            r = run_ctl("trabajo-aplicar", extra, timeout_s=60.0)
        elif name == "continuar_trabajo":
            tid = _validate_job_id(s("id"))
            r = run_ctl("trabajo-continuar", [tid, s("ia"), s("modelo"), s("cuenta")], timeout_s=60.0)
        elif name == "descartar_trabajo":
            tid = _validate_job_id(s("id"))
            r = run_ctl("trabajo-descartar", [tid], timeout_s=60.0)
        elif name == "hablar":
            r = run_ctl("voz", [s("texto"), s("voz"), s("idioma"), s("salida")], timeout_s=120.0)
        elif name == "transcribir":
            r = run_ctl("transcribir", [s("archivo"), s("indicacion")], timeout_s=600.0)

        if not r:
            return _err_text("No encontré Python o el recolector del Monitor no respondió.")
        if r.get("ok") is not True:
            return _err_text(str(r.get("error") or "La operación falló sin mensaje de error."))
        util = _strip_ctl_meta(r)
        cuerpo = (util.get("diff") or "(sin cambios)") if isinstance(util.get("diff"), str) else json.dumps(util, ensure_ascii=False, indent=1)
        run_ctl("actualizar", timeout_s=10.0)
        return _ok_text(cuerpo)

    # 7. Herramientas internas de la UI (app-only, 0 tokens)
    if name == "app_poll":
        dato, status = _asegurar_recolector()
        if status is None:
            status = run_ctl("status", timeout_s=8.0) or {}
        out: dict[str, Any] = {
            "estado": dato,
            "widgetEncendido": bool(status.get("ventana")),
            "reparto": _leer_reparto_rapido(),
            "sesionActiva": _sesion_activa(),
            "faltan": status.get("faltan") or [],
        }
        if args.get("incluir_iconos") is True:
            out["iconos"] = _cargar_iconos()
        esp_nom = s("esperar_nombre")
        esp_dir = s("esperar_carpeta")
        if esp_nom and esp_dir:
            e = run_ctl("cuenta-esperar", [esp_nom, esp_dir], timeout_s=20.0) or {}
            if e.get("vinculada"):
                run_ctl("actualizar", timeout_s=8.0)
                out["cuentaVinculada"] = esp_nom
        return _ok_text("ok", out)

    if name == "app_setup_data":
        d_raw = run_ctl("diagnostico", timeout_s=30.0) or {}
        extra_m = ["--refrescar"] if args.get("refrescar_modelos") is True else []
        m_raw = run_ctl("modelos", extra_m, timeout_s=120.0) or {}
        out = {
            "diag": {
                "diagnostico": d_raw.get("diagnostico") or [],
                "valores": d_raw.get("valores") or {},
                "cuentas": d_raw.get("cuentas") or {"claude": [], "codex": []},
            },
            "catalogo": (
                {"modelos": m_raw["modelos"], "reparto": m_raw["reparto"]}
                if m_raw.get("modelos") and m_raw.get("reparto")
                else None
            ),
            "sesionActiva": _sesion_activa(),
            "secretsStatus": _secrets_status(),
            "workspaceCwd": os.getcwd(),
        }
        return _ok_text("ok", out)

    if name == "app_action":
        acc = s("accion")
        clave = s("clave")
        valor = s("valor")
        aviso = ""
        ok = True
        extra_out: dict[str, Any] = {}

        if acc == "actualizar":
            run_ctl("actualizar", timeout_s=10.0)
            aviso = "Actualización solicitada al recolector."
        elif acc == "widget":
            quiere = bool(args.get("encender"))
            r = run_ctl("ventana-on" if quiere else "ventana-off", ["--mantener-datos"], timeout_s=15.0) or {}
            if r.get("error"):
                ok, aviso = False, str(r["error"])
            else:
                extra_out["widgetEncendido"] = bool(r.get("ventana"))
                aviso = "Widget flotante encendido." if extra_out["widgetEncendido"] else "Widget flotante apagado."
        elif acc == "config_set":
            r = run_ctl("config-set", [clave, valor], timeout_s=15.0) or {}
            ok = bool(r.get("ok"))
            aviso = f"Guardado: {clave}" if ok else f"No se pudo: {r.get('error') or '?'}"
            run_ctl("actualizar", timeout_s=10.0)
        elif acc == "secret_set":
            try:
                _guardar_secreto(clave, valor)
                run_ctl("reiniciar", timeout_s=15.0)
                run_ctl("actualizar", timeout_s=10.0)
                aviso = f"Clave guardada localmente ({'activada' if valor.strip() else 'borrada'}) y recolector actualizado."
            except Exception as e:
                ok, aviso = False, str(e)
        elif acc == "reparto_set":
            if clave == "alcance":
                _set_sesion_activa(valor == "sesion")
            r = run_ctl("reparto-set", [clave, valor], timeout_s=15.0) or {}
            ok = bool(r.get("ok"))
            aviso = f"Guardado: {clave}" if ok else f"No se pudo: {r.get('error') or '?'}"
            if ok and clave == "alcance" and valor == "proyecto":
                carp = s("carpeta") or os.getcwd()
                if carp:
                    run_ctl("reparto-proyecto-add", [carp], timeout_s=15.0)
        elif acc == "reparto_proyecto_add":
            r = run_ctl("reparto-proyecto-add", [s("carpeta") or os.getcwd()], timeout_s=15.0) or {}
            ok = bool(r.get("ok"))
            aviso = "Proyecto añadido al reparto." if ok else str(r.get("error") or "Error")
        elif acc == "reparto_proyecto_del":
            r = run_ctl("reparto-proyecto-del", [s("carpeta")], timeout_s=15.0) or {}
            ok = bool(r.get("ok"))
            aviso = "Proyecto quitado del reparto." if ok else str(r.get("error") or "Error")
        elif acc == "cuenta_add":
            r = run_ctl("cuenta-add", [s("tipo"), s("nombre"), s("carpeta")], timeout_s=15.0) or {}
            ok = bool(r.get("ok"))
            aviso = f"Cuenta añadida: {s('nombre')}" if ok else f"No se pudo: {r.get('error') or '?'}"
            run_ctl("actualizar", timeout_s=10.0)
        elif acc == "cuenta_del":
            r = run_ctl("cuenta-del", [s("tipo"), s("nombre")], timeout_s=15.0) or {}
            ok = bool(r.get("ok"))
            aviso = f"Cuenta quitada: {s('nombre')}" if ok else f"No se pudo: {r.get('error') or '?'}"
            run_ctl("actualizar", timeout_s=10.0)
        elif acc == "cuenta_preparar":
            r = run_ctl("cuenta-preparar", [s("nombre")], timeout_s=45.0) or {}
            if r.get("error"):
                ok, aviso = False, str(r["error"])
            elif r.get("vinculada"):
                run_ctl("actualizar", timeout_s=10.0)
                aviso = f"Cuenta {r.get('nombre')} vinculada (ya tenía sesión en {r.get('carpeta')})."
            else:
                extra_out["esperandoCuenta"] = {"nombre": r.get("nombre"), "carpeta": r.get("carpeta"), "comando": r.get("comando")}
                aviso = (
                    f"Se abrió una terminal para iniciar sesión en {r.get('nombre')}. Al terminar se vinculará sola."
                    if r.get("abierta")
                    else f"Inicia sesión en una terminal con: {r.get('comando')}"
                )
        elif acc == "instalar":
            r = run_ctl("instalar", [clave], timeout_s=600.0) or {}
            ok = bool(r.get("ok"))
            aviso = f"Instalado: {clave}" if ok else f"No se pudo instalar {clave}: {r.get('salida') or r.get('error') or '?'}"
            run_ctl("actualizar", timeout_s=10.0)
        else:
            ok, aviso = False, f"Acción desconocida: {acc}"

        extra_out.update({"ok": ok, "aviso": aviso, "secretsStatus": _secrets_status()})
        return _ok_text(aviso, extra_out)

    return _err_text(f"Herramienta desconocida: {name}")


# ==============================================================================
# Servidor JSON-RPC 2.0 sobre Stdio (MCP + MCP Apps)
# ==============================================================================

def _read_ui_html() -> str:
    try:
        return open(UI_HTML_PATH, encoding="utf-8").read()
    except Exception as e:
        return f"<!doctype html><html><body><pre>No se pudo cargar ui_app.html: {e}</pre></body></html>"


def _send(msg: dict[str, Any]) -> None:
    line = json.dumps(msg, ensure_ascii=False)
    with _stdout_lock:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()


def _handle_rpc(msg: dict[str, Any]) -> None:
    req_id = msg.get("id")
    method = msg.get("method", "")
    params = msg.get("params") or {}

    if req_id is None:
        return

    try:
        if method == "initialize":
            client_proto = params.get("protocolVersion") or "2025-03-26"
            res = {
                "protocolVersion": client_proto,
                "capabilities": {
                    "tools": {"listChanged": False},
                    "resources": {"subscribe": False, "listChanged": False},
                },
                "serverInfo": {
                    "name": "claude-monitor",
                    "version": "0.9.0",
                },
            }
        elif method == "ping":
            res = {}
        elif method == "tools/list":
            res = {"tools": TOOLS}
        elif method == "tools/call":
            t_name = str(params.get("name") or "")
            t_args = params.get("arguments") or {}
            if not isinstance(t_args, dict):
                t_args = {}
            res = handle_tool_call(t_name, t_args)
        elif method == "resources/list":
            res = {
                "resources": [
                    {
                        "uri": APP_URI,
                        "name": "Monitor IA & Sistema",
                        "description": "Panel interactivo Monitor (cuotas IA, PC, VPS, trabajos delegados y configuración)",
                        "mimeType": "text/html;profile=mcp-app",
                        "_meta": {"ui": {"prefersBorder": False}},
                    }
                ]
            }
        elif method == "resources/templates/list":
            res = {"resourceTemplates": []}
        elif method == "resources/read":
            uri = str(params.get("uri") or "")
            if uri != APP_URI:
                _send({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": f"Recurso no encontrado: {uri}"}})
                return
            res = {
                "contents": [
                    {
                        "uri": APP_URI,
                        "mimeType": "text/html;profile=mcp-app",
                        "text": _read_ui_html(),
                        "_meta": {"ui": {"prefersBorder": False}},
                    }
                ]
            }
        elif method == "prompts/list":
            res = {"prompts": []}
        else:
            _send({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Método no soportado: {method}"}})
            return

        _send({"jsonrpc": "2.0", "id": req_id, "result": res})
    except Exception as e:
        _send({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": f"{type(e).__name__}: {e}"}})


def main() -> None:
    try:
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    if len(sys.argv) >= 3 and sys.argv[1] == "--bridge":
        tool_name = sys.argv[2]
        raw_args = sys.argv[3] if len(sys.argv) >= 4 else "{}"
        try:
            parsed_args = json.loads(raw_args) if raw_args else {}
        except Exception:
            parsed_args = {}
        out = handle_tool_call(tool_name, parsed_args)
        print(json.dumps(out, ensure_ascii=False))
        return

    pool = concurrent.futures.ThreadPoolExecutor(max_workers=24)
    try:
        while True:
            line = sys.stdin.readline()
            if not line:
                break
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.lower().startswith("content-length:"):
                length = int(stripped.split(":", 1)[1].strip())
                while True:
                    hdr = sys.stdin.readline()
                    if not hdr or not hdr.strip():
                        break
                body = sys.stdin.read(length)
                if not body:
                    break
                stripped = body.strip()
            try:
                msg = json.loads(stripped)
            except Exception:
                _send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
                continue
            if isinstance(msg, dict):
                pool.submit(_handle_rpc, msg)
    finally:
        pool.shutdown(wait=False)


if __name__ == "__main__":
    main()
