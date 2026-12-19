#!/usr/bin/env python3
"""Lifecycle Hook (SessionStart y PreInvocation) para Monitor en Antigravity y Antigravity IDE.

1. Mantiene vivo en segundo plano el recolector `collector/widget.pyw --solo-datos` (sin bloquear el turno).
2. Cuando el usuario tiene activado el reparto entre IAs (`todas`, `proyecto` o `sesion`), inyecta las reglas de
   reparto y detecta automáticamente el modo AHORRO según la cuota restante de Antigravity (Gemini o Claude/GPT).
3. Debounce estricto por `conversationId`: solo re-inyecta si las reglas o el modo (NORMAL <-> AHORRO) cambiaron,
   preservando la caché de prompt del modelo.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from typing import Any

WIN = sys.platform == "win32"
NO_WIN = 0x08000000 if WIN else 0
DETACHED = (0x00000008 | 0x00000200) if WIN else 0

HOOK_DIR = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT = os.environ.get("PLUGIN_ROOT") or os.path.dirname(HOOK_DIR)
WIDGET_SCRIPT = os.path.join(PLUGIN_ROOT, "collector", "widget.pyw")
HOME = os.path.expanduser("~")
DATOS_DIR = os.environ.get("MONITOR_DATOS") or os.path.join(HOME, "monitor-widget")


def _norm_path(p: str) -> str:
    return p.replace("\\", "/").rstrip("/").lower()


def _same_or_subpath(child: str, parent: str) -> bool:
    c, p = _norm_path(child), _norm_path(parent)
    return bool(c and p) and (c == p or c.startswith(p + "/"))


def _read_json(path: str) -> dict[str, Any]:
    try:
        if os.path.isfile(path):
            d = json.load(open(path, encoding="utf-8"))
            if isinstance(d, dict):
                return d
    except Exception:
        pass
    return {}


def _ensure_collector_background(estado: dict[str, Any]) -> None:
    ahora = time.time()
    epoch = float(estado.get("epoch") or 0)
    if epoch and (ahora - epoch) <= 45.0:
        return
    stamp_file = os.path.join(DATOS_DIR, ".hook_spawn_ts")
    try:
        if os.path.isfile(stamp_file) and (ahora - os.path.getmtime(stamp_file)) < 60.0:
            return
        os.makedirs(DATOS_DIR, exist_ok=True)
        open(stamp_file, "w", encoding="utf-8").write(str(ahora))
    except Exception:
        return

    exe = sys.executable
    if WIN:
        pw = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.isfile(pw):
            exe = pw
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["MONITOR_HOST"] = "antigravity"
    env["MONITOR_DATOS"] = DATOS_DIR
    env["MONITOR_SECRETS_FILE"] = os.path.join(DATOS_DIR, ".secrets_agy.json")
    kw: dict[str, Any] = {
        "cwd": os.path.dirname(WIDGET_SCRIPT),
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "env": env,
    }
    if WIN:
        kw["creationflags"] = DETACHED | NO_WIN
    else:
        kw["start_new_session"] = True
    try:
        subprocess.Popen([exe, WIDGET_SCRIPT, "--solo-datos"], **kw)
    except Exception:
        pass


def _sesion_activa() -> bool:
    d = _read_json(os.path.join(DATOS_DIR, "sesiones_agy.json"))
    return bool(d.get("activa")) and (time.time() - float(d.get("updated_at") or 0) < 18 * 3600)


def _filas_map(estado: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for s in estado.get("secciones") or []:
        for f in s.get("filas") or []:
            if isinstance(f, dict) and f.get("clave"):
                out[str(f["clave"])] = f
    return out


def _queda(filas: dict[str, dict[str, Any]], clave: str) -> float | None:
    pct = (filas.get(clave) or {}).get("pct")
    return float(pct) if isinstance(pct, (int, float)) else None


def _build_rules(payload: dict[str, Any], cfg: dict[str, Any], estado: dict[str, Any]) -> str:
    rep_def = {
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
    r = {**rep_def, **(cfg.get("reparto") or {})}
    alcance = str(r.get("alcance") or "")
    if alcance not in ("todas", "proyecto", "sesion"):
        return ""

    workspaces = [str(x) for x in (payload.get("workspacePaths") or []) if x]
    if payload.get("cwd"):
        workspaces.append(str(payload["cwd"]))

    if alcance == "proyecto":
        proyectos = [str(p) for p in (r.get("proyectos") or []) if p]
        if not any(_same_or_subpath(w, p) for w in workspaces for p in proyectos):
            return ""
    elif alcance == "sesion" and not _sesion_activa():
        return ""

    filas = _filas_map(estado)
    umbral = float(r.get("umbral_pct") or 30)
    model_name = str(payload.get("modelName") or "").lower()

    if "claude" in model_name or "gpt" in model_name:
        host_keys = ("agy3p5", "agy3p7")
        host_label = "Claude/GPT en Antigravity"
    else:
        host_keys = ("gemini5", "gemini7")
        host_label = "Gemini en Antigravity"

    q_vals = [_queda(filas, k) for k in host_keys]
    ahorro = any(q is not None and q < umbral for q in q_vals)

    ias: list[str] = []
    if _queda(filas, "codex5") is not None:
        ias.append(
            f'Codex (cuenta de ChatGPT, modelo `{r["codex"] or "predeterminado"}`): herramienta MCP `delegar` con `ia: "codex"`.'
        )
    if _queda(filas, "claude5") is not None:
        ias.append(
            f'Tu cuenta principal de Claude Code (`{r["claude"]}`, gasta tu suscripción de Claude y no tu cuota de Google; solo lee y edita archivos): `delegar` con `ia: "claude"` y `cuenta: "principal"`.'
        )
    for k, f in filas.items():
        if k.startswith("claude5@") and isinstance(f.get("pct"), (int, float)):
            nom = k[len("claude5@") :]
            ias.append(
                f'Tu cuenta extra de Claude «{nom}» (`{r["claude"]}`, su propio cupo; solo lee y edita): `delegar` con `ia: "claude"` y `cuenta: "{nom}"`.'
            )
    if _queda(filas, "gemini5") is not None:
        ias.append(f'Gemini en Antigravity (`{r["gemini"]}`): `delegar` con `ia: "gemini"`.')
    if _queda(filas, "agy3p5") is not None:
        ias.append(f'Claude en Antigravity (`{r["agy_claude"]}`, bolsa 3P de Google): `delegar` con `ia: "agy_claude"`.')
    if estado.get("opencode") is True:
        hay_nv = "nv" in filas
        ias.append(
            f'opencode (`{r.get("opencode") or "primer modelo gratis, NVIDIA primero"}`; gratis sin tope de tokens'
            f'{" y ~40 pet/min en NVIDIA" if hay_nv else ""}; solo lee y edita, para tareas acotadas): `delegar` con `ia: "opencode"`.'
        )

    cuotas_path = os.path.join(DATOS_DIR, "cuotas.json").replace("\\", "/")
    lineas = [
        "# Reparto de trabajo entre IAs (plugin Monitor en Antigravity)",
        f"Modo actual: {'AHORRO: a ' + host_label + f' le queda menos del {int(umbral)} % (5 h o semanal)' if ahorro else 'NORMAL'}.",
        f"Cuotas al día (`queda_pct` = % restante): `{cuotas_path}`.",
        (
            "En AHORRO tú solo orquestas y revisas (planificar, redactar encargos, revisar diffs, ejecutar tests). "
            "Delega el volumen (implementación de código, investigación extensa, documentación larga) en este orden:"
            if ahorro
            else "En NORMAL resuelve tú directamente las tareas cortas o puntuales; para tareas grandes o de varios archivos, ofrece o usa el reparto en este orden:"
        ),
        *[f"{idx + 1}. {txt}" for idx, txt in enumerate(ias)],
        f"{len(ias) + 1}. Subagente propio de Antigravity (`invoke_subagent`, gasta el cupo de esta sesión{' — evítalo en AHORRO' if ahorro else ': último recurso'}).",
        "Antes de delegar: llama a `opciones_delegar` y a `estimar_cupo` (con IA, cuenta, modelo y archivos en orden de prioridad), y pregunta al usuario con `ask_question` qué cuenta y modelo usar mostrando el cupo restante y el gasto estimado (salvo que ya lo haya indicado en la conversación).",
        "Para que dos agentes nunca se pisen: usa siempre `delegar` (crea un worktree de git o copia aislada y reserva los archivos; incluye archivos auxiliares como `__init__.py`, tipos o configs). Lanza en paralelo solo tareas cuyos archivos reservados no se crucen.",
        "Seguimiento obligatorio: conserva la responsabilidad de cada trabajo delegado hasta revisar y entregar su resultado. No cierres el turno dejando un trabajo en ejecución para que la persona tenga que preguntar después (salvo petición expresa de segundo plano); usa la herramienta `schedule` si necesitas esperar y volver a consultar `trabajos(id)` sin usar `sleep` en terminal.",
        "Al terminar un trabajo: revisa con `trabajos(id)` y `trabajo_diff(id)`, aplica la skill `revisar-alcance` (más de 20 % de cambios no pedidos = no aplicar), y usa `aplicar_trabajo(id)` corriendo tests después de cada uno, o `descartar_trabajo(id)`. Si quedó en `sin_cupo`, usa `continuar_trabajo` en otra cuenta.",
        "Para épicas o tareas grandes de múltiples fases (o junto con `/goal`), activa la skill `orquestar`.",
    ]
    return "\n".join(lineas)


def _state_file(payload: dict[str, Any]) -> str:
    art = str(payload.get("artifactDirectoryPath") or "").strip()
    if art:
        scratch = os.path.join(art, "scratch")
        try:
            os.makedirs(scratch, exist_ok=True)
            return os.path.join(scratch, ".monitor_hook_state.json")
        except Exception:
            pass
    os.makedirs(DATOS_DIR, exist_ok=True)
    return os.path.join(DATOS_DIR, ".monitor_hook_state.json")


def _hash(txt: str) -> str:
    return hashlib.sha1(txt.encode("utf-8")).hexdigest() if txt else ""


def main() -> None:
    try:
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    except Exception:
        pass

    try:
        raw = sys.stdin.read().strip()
        payload = json.loads(raw) if raw else {}
    except Exception:
        print("{}")
        return

    event = str(payload.get("hookEventName") or "")
    conv_id = str(payload.get("conversationId") or "default")
    inv_num = int(payload.get("invocationNum") or 0)

    if event == "PreInvocation" and inv_num != 0:
        print("{}")
        return

    estado = _read_json(os.path.join(DATOS_DIR, "estado.json"))
    _ensure_collector_background(estado)
    cfg = _read_json(os.path.join(DATOS_DIR, "config.json"))
    texto = _build_rules(payload, cfg, estado)
    cur_hash = _hash(texto)

    st_path = _state_file(payload)
    st = _read_json(st_path)
    convs = st.get("conversations") if isinstance(st.get("conversations"), dict) else {}
    prev_hash = convs.get(conv_id)

    inject_msg = ""
    if event == "SessionStart":
        convs[conv_id] = cur_hash
        inject_msg = texto
    elif event == "PreInvocation":
        if prev_hash is None:
            convs[conv_id] = cur_hash
            inject_msg = texto
        elif prev_hash != cur_hash:
            convs[conv_id] = cur_hash
            inject_msg = (
                f"[Monitor] Las reglas de reparto cambiaron en esta sesión. Desde ahora rigen estas:\n\n{texto}"
                if texto
                else "[Monitor] El reparto automático entre IAs se apagó en esta sesión: no delegues salvo que el usuario lo pida explícitamente."
            )

    if prev_hash != cur_hash or prev_hash is None:
        try:
            if len(convs) > 100:
                keys = list(convs.keys())[-60:]
                convs = {k: convs[k] for k in keys}
            tmp = st_path + ".tmp"
            json.dump({"conversations": convs}, open(tmp, "w", encoding="utf-8"))
            os.replace(tmp, st_path)
        except Exception:
            pass

    if inject_msg:
        out = {
            "injectSteps": [
                {
                    "systemMessage": {
                        "systemMessage": inject_msg
                    }
                }
            ]
        }
        print(json.dumps(out, ensure_ascii=False))
    else:
        print("{}")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("{}")
