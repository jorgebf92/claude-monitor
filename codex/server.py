"""Adaptador MCP stdio para el controlador compartido de Monitor."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
CONTROLLER = ROOT / "collector" / "widget.pyw"
DATA = Path(os.environ.get("MONITOR_DATOS") or Path.home() / "monitor-widget")

CONSULT = ["estado", "lecturas", "diagnostico", "modelos", "opciones-delegar", "trabajos", "trabajo", "trabajo-diff", "voces"]
CONTROL = ["ventana-on", "ventana-off", "datos-on", "parar", "actualizar"]
JOBS = ["estimar-cupo", "trabajo-delegar", "trabajo-continuar", "trabajo-aplicar", "trabajo-descartar"]
JOB_ID = re.compile(r"[0-9]{4}-[0-9]{6}-(?:codex|gemini|agyclaude|claude|opencode)(?:-(?:[1-9]|[1-9][0-9]))?", re.ASCII)


def schema(action_enum, props=None, required=None):
    return {"type": "object", "properties": {"accion": {"type": "string", "enum": action_enum}, **(props or {})},
            "required": ["accion", *(required or [])], "additionalProperties": False}


STRING = {"type": "string"}
CONFIRM = {"type": "boolean", "description": "True cuando el usuario haya autorizado esta acción concreta, incluso en su petición original."}
TOOLS = [
    {"name": "monitor_consultar", "description": "Consulta estado, lecturas locales, diagnóstico, modelos o trabajos de Monitor. Para trabajo y trabajo-diff indica id.",
     "inputSchema": schema(CONSULT, {"id": STRING})},
    {"name": "monitor_control", "description": "Controla el widget y el recolector. Ejecuta acciones autorizadas por el usuario; su petición directa basta. Parar y ventana-off pueden afectar otras sesiones de Monitor.",
     "inputSchema": schema(CONTROL, {"confirmar": CONFIRM}, ["confirmar"])},
    {"name": "monitor_trabajos", "description": "Estima, delega, continúa, aplica o descarta un trabajo. Las acciones salvo estimar-cupo requieren autorización del usuario, que puede estar en su petición original; revisa el diff antes de aplicar.",
     "inputSchema": schema(JOBS, {"id": STRING, "ia": STRING, "modelo": STRING, "proyecto": STRING,
                                      "archivos": {"type": "array", "items": STRING}, "encargo": STRING,
                                      "cuenta": STRING, "confirmar": CONFIRM})},
]


def text_result(value, error=False):
    result = {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}]}
    if error:
        result["isError"] = True
    return result


def execute(accion, args=()):
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        result = subprocess.run([sys.executable, str(CONTROLLER), "--ctl", accion, *args],
                                capture_output=True, text=True, encoding="utf-8", env=env, timeout=120,
                                cwd=str(ROOT))
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"No se pudo ejecutar el controlador: {exc}") from exc
    if result.returncode:
        raise ValueError("El controlador terminó con error: " + result.stderr.strip()[:1000])
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise ValueError("El controlador no devolvió JSON válido") from exc


def call(name, params):
    tool = next((t for t in TOOLS if t["name"] == name), None)
    if tool is None or not isinstance(params, dict):
        raise ValueError("Herramienta o argumentos desconocidos")
    spec = tool["inputSchema"]
    if set(params) - set(spec["properties"]) or any(k not in params for k in spec["required"]):
        raise ValueError("Argumentos desconocidos o incompletos")
    for key, value in params.items():
        p = spec["properties"][key]
        if p["type"] == "string" and (not isinstance(value, str) or "\x00" in value):
            raise ValueError(f"{key} debe ser texto válido")
        if p["type"] == "string" and value in ("--mantener-datos", "--refrescar"):
            raise ValueError(f"{key} contiene una opción reservada del controlador")
        if p["type"] == "boolean" and not isinstance(value, bool):
            raise ValueError(f"{key} debe ser booleano")
        if p["type"] == "array" and (not isinstance(value, list) or any(not isinstance(x, str) or "|" in x or "\x00" in x for x in value)):
            raise ValueError(f"{key} debe ser una lista de rutas sin |")
        if "enum" in p and value not in p["enum"]:
            raise ValueError("Acción desconocida")
    action = params["accion"]
    if "id" in params and not JOB_ID.fullmatch(params["id"]):
        raise ValueError("ID de trabajo no válido")
    if "id" in params:
        try:
            jobs_dir = (DATA / "trabajos").resolve()
            job_dir = (jobs_dir / params["id"]).resolve()
        except (OSError, RuntimeError) as exc:
            raise ValueError("No se pudo verificar la ruta del trabajo") from exc
        if job_dir.parent != jobs_dir:
            raise ValueError("La ruta del trabajo sale del directorio de trabajos")
    if name == "monitor_control" or (name == "monitor_trabajos" and action != "estimar-cupo"):
        if params.get("confirmar") is not True:
            raise ValueError("Se requiere autorización explícita del usuario (confirmar=true)")
    if name == "monitor_consultar":
        if action == "lecturas":
            readings = {}
            for f in ("cuotas.json", "estado.json"):
                try:
                    readings[f] = json.loads((DATA / f).read_text(encoding="utf-8"))
                except FileNotFoundError:
                    readings[f] = None
                except (OSError, ValueError) as exc:
                    readings[f] = {"error": str(exc)}
            return readings
        if action in ("trabajo", "trabajo-diff"):
            if not params.get("id"):
                raise ValueError("Falta el id del trabajo")
            return execute(action, [params["id"]])
        return execute("status" if action == "estado" else action)
    if name == "monitor_control":
        return execute(action)
    if action in ("estimar-cupo", "trabajo-delegar"):
        if not all(params.get(x) for x in ("ia", "modelo", "proyecto", "archivos", "encargo")):
            raise ValueError("Se requieren ia, modelo, proyecto, archivos y encargo")
        args = [params["ia"], params["modelo"], params["proyecto"], "|".join(params["archivos"]), params["encargo"], params.get("cuenta", "")]
    elif action == "trabajo-continuar":
        if not all(params.get(x) for x in ("id", "ia", "modelo")):
            raise ValueError("Se requieren id, ia y modelo")
        args = [params["id"], params["ia"], params["modelo"], params.get("cuenta", "")]
    else:
        if not params.get("id"):
            raise ValueError("Falta el id del trabajo")
        args = [params["id"]]
    return execute(action, args)


def handle(message):
    method = message.get("method")
    if "id" not in message:
        return None
    result = None
    if method == "initialize":
        result = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}},
                  "serverInfo": {"name": "monitor-codex", "version": "0.1.0"}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        try:
            p = message.get("params", {})
            value = call(p.get("name"), p.get("arguments", {}))
            result = text_result(value, bool(isinstance(value, dict) and (value.get("error") or value.get("ok") is False)))
        except (ValueError, TypeError, KeyError) as exc:
            result = text_result({"error": str(exc)}, True)
    else:
        return {"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32601, "message": "Method not found"}}
    return {"jsonrpc": "2.0", "id": message["id"], "result": result}


def main():
    # El transporte MCP es UTF-8 incluso si Windows usa otra página de códigos.
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    for line in sys.stdin:
        try:
            response = handle(json.loads(line))
        except (json.JSONDecodeError, AttributeError, TypeError):
            response = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        if response is not None:
            print(json.dumps(response, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    main()
