"""Trabajos delegados a otras IAs sin que se pisen.

Cada trabajo corre en su propia copia del proyecto (un worktree de git con rama propia, o una copia de la
carpeta si el proyecto no usa git) y reserva los archivos que va a tocar: dos trabajos nunca reservan el
mismo archivo a la vez. Al terminar, el orquestador revisa el diff y lo aplica (o lo descarta).

Estado en <datos>/trabajos/<id>/trabajo.json; la salida del agente en salida.log.
"""
import hashlib, json, os, re, shutil, subprocess, sys, time

import cupo

WIN = sys.platform == "win32"
NO_WIN = 0x08000000 if WIN else 0  # CREATE_NO_WINDOW
DESACOPLADO = (0x00000008 | 0x00000200) if WIN else 0  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
IGNORAR_COPIA = shutil.ignore_patterns(".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build",
                                       ".next", "*.pyc")
MAX_COPIA = 300 * 1024 * 1024  # proyecto sin git más grande que esto: no se copia
ACTIVOS = ("corriendo", "terminado", "sin_cupo")  # estados que mantienen la reserva (y la copia)
MEDIDAS = ("mequiv", "cupo_antes", "cupo_despues", "consumo", "consumo_error", "tokens", "costo_usd")  # lo que anota _medir
IAS = {"codex": "Codex", "gemini": "Gemini (Antigravity)", "agy_claude": "Claude (Antigravity)",
       "claude": "Claude (otra cuenta)", "opencode": "opencode"}
# Herramientas de `claude -p` en un trabajo: leer y editar en su copia, sin terminal (no hay sandbox en Windows)
CLAUDE_HERRAMIENTAS = "Read,Edit,Write,Glob,Grep"
# opencode en un trabajo: sin terminal, sin web y sin salir de su copia (no hay sandbox en Windows)
OPENCODE_PERMISOS = {"bash": "deny", "webfetch": "deny", "websearch": "deny", "external_directory": "deny"}
NOMBRES_IA = "codex, gemini, agy_claude, claude u opencode"


class Error(Exception):
    pass


def _dir(datos):
    d = os.path.join(datos, "trabajos")
    os.makedirs(d, exist_ok=True)
    return d


def _git(args, cwd, check=True, entrada=None):
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", creationflags=NO_WIN, input=entrada)
    if check and r.returncode != 0:
        raise Error(f"git {args[0]}: {(r.stderr or r.stdout).strip()[:300]}")
    return r.stdout.strip()


def _leer(datos, tid):
    try:
        return json.load(open(os.path.join(_dir(datos), tid, "trabajo.json"), encoding="utf-8"))
    except Exception:
        raise Error(f"no existe el trabajo «{tid}»")


def _guardar(datos, t):
    ruta = os.path.join(_dir(datos), t["id"], "trabajo.json")
    tmp = ruta + ".tmp"
    json.dump(t, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    os.replace(tmp, ruta)


def _vivo(pid):
    if not pid:
        return False
    try:
        import psutil
        return psutil.pid_exists(pid) and psutil.Process(pid).status() != "zombie"
    except Exception:
        return False


def _norm(ruta):
    return ruta.replace("\\", "/").strip().strip("/").lower()


def _cubre(reserva, archivo):
    """Una reserva de carpeta (termina en /) cubre todo lo que hay dentro."""
    r, a = _norm(reserva), _norm(archivo)
    return a == r or a.startswith(r + "/")


def _choque(a, b):
    return any(_cubre(x, y) or _cubre(y, x) for x in a for y in b)


def todos(datos):
    """Todos los trabajos, del más nuevo al más viejo. Marca fallido al que murió sin avisar."""
    out = []
    for tid in os.listdir(_dir(datos)):
        try:
            t = _leer(datos, tid)
        except Error:
            continue
        if t["estado"] == "corriendo" and not _vivo(t.get("pid_guardian")) and not _vivo(t.get("pid")):
            t.update(estado="fallido", fin=time.time(), nota="el proceso terminó sin avisar")
            _guardar(datos, t)
        out.append(t)
    return sorted(out, key=lambda t: t["inicio"], reverse=True)


def _raiz_git(carpeta):
    try:
        return _git(["rev-parse", "--show-toplevel"], carpeta)
    except Exception:
        return ""


def _tam(carpeta):
    total = 0
    for base, dirs, files in os.walk(carpeta):
        dirs[:] = [d for d in dirs if d not in (".git", "node_modules", "__pycache__", ".venv", "venv", "dist",
                                                  "build", ".next")]
        for f in files:
            try:
                total += os.path.getsize(os.path.join(base, f))
            except OSError:
                pass
        if total > MAX_COPIA:
            break
    return total


def _comando(ia, modelo, encargo, carpeta, ultimo):
    if ia == "codex":
        exe = shutil.which("codex")
        if not exe:
            raise Error("Codex no está instalado")
        # El encargo va por stdin: así no pasa por la línea de comandos de cmd (codex es un .cmd en Windows).
        cmd = [exe, "exec", "--skip-git-repo-check", "-s", "workspace-write", "-C", carpeta, "-o", ultimo]
        return (cmd + (["-m", modelo] if modelo else []) + ["-"]), encargo
    if ia == "opencode":
        exe = shutil.which("opencode")
        if not exe:
            raise Error("opencode no está instalado (npm i -g opencode-ai)")
        # --pure: sin los plugins de la persona; el encargo va por stdin; json: tokens, costo y respuesta
        return [exe, "run", "--pure", "--format", "json", "--dir", carpeta, "-m", modelo], encargo
    if ia == "claude":
        exe = shutil.which("claude")
        if not exe:
            raise Error("Claude Code (claude) no está en el PATH")
        # Solo la configuración del proyecto (sin plugins, hooks ni MCP de la cuenta: nada de este mod dentro del
        # agente), edición sin preguntar dentro de la copia y el encargo por stdin. Salida json: tokens y respuesta.
        return [exe, "-p", "--output-format", "json", "--model", modelo, "--permission-mode", "acceptEdits",
                "--allowedTools", CLAUDE_HERRAMIENTAS, "--setting-sources", "project,local",
                "--strict-mcp-config"], encargo
    exe = shutil.which("agy")
    if not exe:
        raise Error("Antigravity (agy) no está instalado")
    # Salida json: trae los tokens que gastó (para medir el cupo) y la respuesta final
    return [exe, "-p", encargo, "--model", modelo, "--dangerously-skip-permissions", "--print-timeout", "45m",
            "--output-format", "json"], None


def _validar_modelo(ia, modelo):
    # opencode: proveedor/modelo (los de NVIDIA llevan otra barra: nvidia/qwen/qwen4-35b-a3b)
    patron = r"\w[\w.\-]*(?:/\w[\w.\-]*){1,2}" if ia == "opencode" else r"[\w.\-]+"
    if modelo and not re.fullmatch(patron, modelo):
        raise Error("nombre de modelo no válido" + (" (opencode: proveedor/modelo)" if ia == "opencode" else ""))


def modelos_nvidia_extra(datos):
    """Modelos de NVIDIA que responden con tu clave y no están en el catálogo de opencode (los anota el recolector)."""
    try:
        return json.load(open(os.path.join(datos, "nvidia.json"), encoding="utf-8")).get("extra_opencode") or []
    except Exception:
        return []


def entorno_opencode(env, modelos_extra=None):
    """Variables para correr opencode en un trabajo: permisos cerrados, la clave de NVIDIA del plugin y los
    modelos de NVIDIA que funcionan pero opencode aún no conoce."""
    conf = {"permission": OPENCODE_PERMISOS}
    if modelos_extra:
        conf["provider"] = {"nvidia": {"models": {m: {"name": m, "tool_call": True} for m in modelos_extra}}}
    env["OPENCODE_CONFIG_CONTENT"] = json.dumps(conf)
    if env.get("MONITOR_NVIDIA_KEY"):
        env["NVIDIA_API_KEY"] = env["MONITOR_NVIDIA_KEY"]
    return env


def delegar(datos, ia, modelo, encargo, archivos, proyecto, reparto, cuenta="", cuenta_dir="", extra=None):
    """Crea la copia aislada, reserva los archivos y lanza al agente en segundo plano.
    cuenta/cuenta_dir: cuenta extra de Codex (su carpeta va en CODEX_HOME) o de Claude (en CLAUDE_CONFIG_DIR);
    vacío = la principal (Claude no tiene principal: es la que orquesta).
    extra: datos que se guardan con el trabajo (la estimación de cupo)."""
    if ia not in IAS:
        raise Error("ia: " + NOMBRES_IA)
    if ia == "claude" and not cuenta_dir:
        raise Error("Claude solo se delega a una cuenta extra (la principal es la que ya está trabajando)")
    modelo = (modelo or reparto.get(ia) or "").strip()
    if ia != "codex" and not modelo:
        raise Error("falta el modelo")
    _validar_modelo(ia, modelo)
    proyecto = os.path.normpath(os.path.abspath(os.path.expanduser(proyecto)))
    if not os.path.isdir(proyecto):
        raise Error(f"no existe la carpeta del proyecto: {proyecto}")
    archivos = [a.strip().replace("\\", "/") for a in archivos if a.strip()]
    if not archivos:
        raise Error("di qué archivos o carpetas (terminadas en /) tocará el trabajo")
    if any(os.path.isabs(a) or ".." in a.split("/") for a in archivos):
        raise Error("los archivos van relativos a la carpeta del proyecto, sin ..")
    if not encargo.strip():
        raise Error("el encargo está vacío")

    for t in todos(datos):  # reservas: nadie más puede tener esos archivos
        if t["estado"] in ACTIVOS and t["proyecto"] == proyecto and _choque(t["archivos"], archivos):
            raise Error(f"choca con el trabajo {t['id']} ({IAS[t['ia']]}, {t['estado']}), que reservó "
                        f"{', '.join(t['archivos'])}. Espera a que termine o aplícalo/descártalo primero.")

    base_id = time.strftime("%m%d-%H%M%S") + "-" + ia.replace("_", "")
    for n in range(100):  # dos trabajos en el mismo segundo: sufijo
        tid = base_id if n == 0 else f"{base_id}-{n}"
        jdir = os.path.join(_dir(datos), tid)
        try:
            os.makedirs(jdir)
            break
        except FileExistsError:
            continue
    raiz = _raiz_git(proyecto)
    t = {"id": tid, "ia": ia, "modelo": modelo, "cuenta": cuenta, "cuenta_dir": cuenta_dir, "encargo": encargo, "archivos": archivos, "proyecto": proyecto,
         "inicio": time.time(), "fin": None, "estado": "preparando", "nota": "", "pid": None,
         "unidades": cupo.unidades(proyecto, archivos, encargo)[0], **(extra or {})}
    try:
        if raiz:
            # Worktree con rama propia. Base: lo que hay ahora en el proyecto (con cambios sin commit de archivos
            # que git ya sigue), no solo el último commit.
            base = _git(["stash", "create"], raiz) or _git(["rev-parse", "HEAD"], raiz)
            rama = f"ia/{tid}"
            wt = os.path.join(jdir, "copia")
            _git(["worktree", "add", "-q", "-b", rama, wt, base], raiz)
            sub = os.path.relpath(proyecto, raiz)
            carpeta = wt if sub == "." else os.path.join(wt, sub)
            t.update(modo="worktree", raiz=raiz, rama=rama, base=base, copia=wt, carpeta=carpeta)
        else:
            if _tam(proyecto) > MAX_COPIA:
                raise Error("el proyecto no usa git y pesa más de 300 MB: no lo copio")
            wt = os.path.join(jdir, "copia")
            shutil.copytree(proyecto, wt, ignore=IGNORAR_COPIA)
            # git solo dentro de la copia, para poder ver y aplicar el diff después
            _git(["init", "-q"], wt)
            _git(["add", "-A"], wt)
            _git(["-c", "user.name=monitor", "-c", "user.email=monitor@local", "commit", "-q", "-m", "base",
                  "--allow-empty"], wt)
            t.update(modo="copia", base=_git(["rev-parse", "HEAD"], wt), copia=wt, carpeta=wt)
    except Exception as e:
        shutil.rmtree(jdir, ignore_errors=True)
        raise Error(f"no se pudo preparar la copia: {e}")

    lista = "\n".join(f"- {a}" for a in archivos)
    texto = (f"{encargo.strip()}\n\n---\nReglas de este trabajo:\n"
             f"- Trabajas en una copia aislada del proyecto: {t['carpeta']}\n"
             f"- Solo puedes crear o modificar estos archivos o carpetas (relativos a esa copia):\n{lista}\n"
             "- No toques nada más, no hagas commit, no cambies de rama.\n"
             "- Al terminar, resume en pocas líneas qué cambiaste y cómo comprobarlo.\n")
    open(os.path.join(jdir, "ENCARGO.md"), "w", encoding="utf-8").write(texto)
    t["estado"] = "corriendo"
    _guardar(datos, t)
    # Un guardián (este mismo script) lanza al agente, espera a que termine y anota el resultado.
    py = sys.executable.replace("pythonw.exe", "python.exe")
    widget = os.path.join(os.path.dirname(os.path.abspath(__file__)), "widget.pyw")
    g = subprocess.Popen([py, widget, "--ctl", "_guardian", tid], cwd=jdir, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=(DESACOPLADO | NO_WIN) if WIN else 0, start_new_session=not WIN,
                         env={**os.environ, "MONITOR_DATOS": datos})
    t["pid_guardian"] = g.pid
    _guardar(datos, t)
    return t


def guardian(datos, tid):
    """Corre al agente del trabajo y anota cómo terminó. Lo lanza delegar(); no se llama a mano."""
    t = _leer(datos, tid)
    jdir = os.path.join(_dir(datos), tid)
    texto = open(os.path.join(jdir, "ENCARGO.md"), encoding="utf-8").read()
    ultimo = os.path.join(jdir, "respuesta.txt")
    try:
        cmd, entrada = _comando(t["ia"], t["modelo"], texto, t["carpeta"], ultimo)
        env = dict(os.environ)
        if t["ia"] == "claude":
            # Su cuenta, no la de la sesión que lo lanzó: fuera la clave de API (cobraría aparte) y las variables
            # de la sesión de Claude Code de la que viene este proceso (plugins, punto de entrada...).
            env = {k: v for k, v in env.items() if not k.startswith(("CLAUDE_CODE_", "CLAUDECODE", "ANTHROPIC_"))}
            env["CLAUDE_CONFIG_DIR"] = t["cuenta_dir"]
            t["cupo_antes"] = cupo.claude_usage(t["cuenta_dir"])
        elif t["ia"] == "opencode":
            env = entorno_opencode(env, modelos_nvidia_extra(datos))
        elif t.get("cuenta_dir"):  # cuenta extra de Codex
            env["CODEX_HOME"] = t["cuenta_dir"]
        if t["ia"] in cupo.AGY_GRUPO:  # para medir cuánto bajó el cupo
            t["cupo_antes"] = cupo.agy_usage()
        with open(os.path.join(jdir, "salida.log"), "w", encoding="utf-8", errors="replace") as log:
            p = subprocess.Popen(cmd, cwd=t["carpeta"], stdin=subprocess.PIPE if entrada else subprocess.DEVNULL,
                                 stdout=log, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                 errors="replace", creationflags=NO_WIN, env=env)
            t["pid"] = p.pid
            _guardar(datos, t)
            if entrada:
                p.stdin.write(entrada)
                p.stdin.close()
            codigo = p.wait()
        t = _leer(datos, tid)  # pudo descartarse mientras corría
        if t["estado"] != "corriendo":
            return
        t.update(fin=time.time(), codigo=codigo, estado="terminado" if codigo == 0 else "fallido",
                 nota="" if codigo == 0 else f"el agente salió con código {codigo}")
        log = open(os.path.join(jdir, "salida.log"), encoding="utf-8", errors="replace").read()
        r = cupo.salida_claude(log) if t["ia"] == "claude" else None
        if r and r[2] and t["estado"] == "terminado":  # claude -p puede salir con 0 y un error en el json
            t.update(estado="fallido", nota=("el agente terminó con error: " + r[1])[:300])
        o = cupo.salida_opencode(log) if t["ia"] == "opencode" else None
        if o and o["error"]:
            t.update(estado="fallido", nota=("el agente terminó con error: " + o["error"])[:300])
        if o and o["status"] in (429, 503):
            # Límite por minuto o servidor saturado: no es falta de cupo, pero lo hecho sigue en la copia y
            # se puede continuar (con el mismo modelo en un rato, u otro)
            t.update(estado="sin_cupo", corte_por_cupo=True,
                     nota=("el proveedor está saturado (503)" if o["status"] == 503 else "límite de peticiones por minuto (429)")
                     + ": continúalo con continuar_trabajo, con el mismo modelo en unos minutos o con otro")
        elif cupo.corte_por_cupo(log, codigo):
            # Se quedó sin cupo: lo que alcanzó a hacer sigue en la copia y otra cuenta puede terminarlo
            t.update(estado="sin_cupo", corte_por_cupo=True,
                     nota="se cortó por falta de cupo: continúalo con continuar_trabajo en otra cuenta")
    except Exception as e:
        t.update(fin=time.time(), estado="fallido", nota=str(e)[:300])
    _guardar(datos, t)
    try:
        _medir(datos, t, jdir, ultimo)
    except Exception as e:  # medir nunca tumba el trabajo
        t["consumo_error"] = str(e)[:200]
    # Mientras se medía pudo aplicarse o descartarse: solo se añade lo medido, sin tocar su estado
    actual = _leer(datos, tid)
    actual.update({k: t[k] for k in MEDIDAS if k in t})
    _guardar(datos, actual)


def _carpeta_codex(t):
    if t["ia"] == "claude":
        return t.get("cuenta_dir", "")
    return t.get("cuenta_dir") or os.environ.get("CODEX_HOME") or os.path.join(os.path.expanduser("~"), ".codex")


def _medir(datos, t, jdir, ultimo):
    """Anota lo que gastó: tokens exactos y % de cada ventana de la cuenta."""
    if t["ia"] == "opencode":  # sin cupo que medir: tokens y lo que costó (0 en los modelos gratis)
        o = cupo.salida_opencode(open(os.path.join(jdir, "salida.log"), encoding="utf-8", errors="replace").read())
        if o:
            t.update(tokens=o["tokens"], costo_usd=o["costo_usd"])
            if o["respuesta"]:
                open(ultimo, "w", encoding="utf-8").write(o["respuesta"])
        return
    if t["ia"] == "codex":
        t["mequiv"] = cupo.tokens_codex(_carpeta_codex(t), t["carpeta"], cupo.inicio(t))
    elif t["ia"] == "claude":
        t["cupo_despues"] = cupo.claude_usage(t["cuenta_dir"])
        log = open(os.path.join(jdir, "salida.log"), encoding="utf-8", errors="replace").read()
        r = cupo.salida_claude(log)
        if r:
            t["mequiv"] = r[0]
            if r[1]:
                open(ultimo, "w", encoding="utf-8").write(r[1])
    else:
        t["cupo_despues"] = cupo.agy_usage()
        log = open(os.path.join(jdir, "salida.log"), encoding="utf-8", errors="replace").read()
        r = cupo.salida_agy(log)
        if r:
            t["mequiv"] = r[0]
            if r[1]:
                open(ultimo, "w", encoding="utf-8").write(r[1])
    otros = todos(datos)
    cal = cupo.calibracion(t["ia"], _carpeta_codex(t), os.path.join(datos, "cupo.json"), otros)
    t["consumo"] = cupo.medir(t, otros, cal)


def continuar(datos, tid, ia, modelo, reparto, cuenta="", cuenta_dir=""):
    """Relanza un trabajo que se cortó (por cupo u otro fallo) con otra IA o cuenta, sobre la misma copia:
    lo ya hecho se conserva y el nuevo agente termina lo que falta. El intento anterior queda en «intentos»."""
    t = _leer(datos, tid)
    if t["estado"] not in ("sin_cupo", "fallido"):
        raise Error(f"el trabajo está {t['estado']}: solo se continúa uno cortado (sin_cupo o fallido)")
    if not os.path.isdir(t.get("copia") or ""):
        raise Error("ya no hay copia de este trabajo")
    if ia not in IAS:
        raise Error("ia: " + NOMBRES_IA)
    if ia == "claude" and not cuenta_dir:
        raise Error("Claude solo se delega a una cuenta extra (la principal es la que ya está trabajando)")
    modelo = (modelo or reparto.get(ia) or "").strip()
    if ia != "codex" and not modelo:
        raise Error("falta el modelo")
    _validar_modelo(ia, modelo)
    jdir = os.path.join(_dir(datos), tid)
    n = len(t.get("intentos") or []) + 1
    previo = {k: t.get(k) for k in ("ia", "modelo", "cuenta", "estado", "nota", "consumo", "inicio_intento", "fin")}
    previo["inicio_intento"] = previo["inicio_intento"] or t["inicio"]
    t.setdefault("intentos", []).append(previo)
    for nombre in ("salida.log", "respuesta.txt"):  # guardar lo del intento anterior
        ruta = os.path.join(jdir, nombre)
        if os.path.exists(ruta):
            os.replace(ruta, os.path.join(jdir, f"{nombre}.intento{n}"))
    hechos = [f"{e} {p}" for e, p in _cambios(t)]
    base = open(os.path.join(jdir, "ENCARGO.md"), encoding="utf-8").read().split("\n---\nContinuación", 1)[0]
    texto = (base + "\n---\nContinuación:\n"
             f"- Otro agente empezó este encargo y se cortó ({previo['nota'] or previo['estado']}).\n"
             "- Lo que alcanzó a cambiar ya está en la copia (mira `git diff` y `git status`): "
             + (", ".join(hechos) if hechos else "no llegó a cambiar archivos") + ".\n"
             "- Revisa lo hecho, corrígelo si quedó a medias y termina lo que falta. No lo rehagas desde cero.\n")
    open(os.path.join(jdir, "ENCARGO.md"), "w", encoding="utf-8").write(texto)
    for k in MEDIDAS + ("codigo", "pid", "corte_por_cupo"):
        t.pop(k, None)
    t.update(ia=ia, modelo=modelo, cuenta=cuenta, cuenta_dir=cuenta_dir, estado="corriendo", nota="",
             fin=None, inicio_intento=time.time())
    _guardar(datos, t)
    py = sys.executable.replace("pythonw.exe", "python.exe")
    widget = os.path.join(os.path.dirname(os.path.abspath(__file__)), "widget.pyw")
    g = subprocess.Popen([py, widget, "--ctl", "_guardian", tid], cwd=jdir, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=(DESACOPLADO | NO_WIN) if WIN else 0, start_new_session=not WIN,
                         env={**os.environ, "MONITOR_DATOS": datos})
    t["pid_guardian"] = g.pid
    _guardar(datos, t)
    return t


def _cambios(t):
    """[(estado, ruta relativa al proyecto)] de lo que cambió en la copia respecto de la base."""
    wt = t["copia"]
    _git(["add", "-A", "-N"], wt, check=False)  # que los archivos nuevos aparezcan en el diff
    out = _git(["diff", "--name-status", "--no-renames", t["base"]], wt, check=False)
    sub = os.path.relpath(t["carpeta"], wt).replace("\\", "/")
    res = []
    for linea in out.splitlines():
        est, _, ruta = linea.partition("\t")
        if sub != "." and not ruta.startswith(sub + "/"):
            res.append((est, "../" + ruta))  # fuera de la carpeta del proyecto
            continue
        res.append((est, ruta[len(sub) + 1:] if sub != "." else ruta))
    return res


def resumen(t):
    """Lo que el panel y Claude necesitan saber de un trabajo."""
    r = {k: t.get(k) for k in ("id", "ia", "modelo", "cuenta", "estado", "nota", "archivos", "proyecto", "inicio", "fin",
                               "modo", "rama")}
    if t.get("intentos"):  # intentos anteriores (cortados): con qué IA y cuánto gastaron
        r["intentos_previos"] = [{k: i.get(k) for k in ("ia", "modelo", "cuenta", "estado")}
                                 | {"gasto_pct": (i.get("consumo") or {}).get("pct")} for i in t["intentos"]]
    r["nombre_ia"] = IAS.get(t["ia"], t["ia"])
    r["minutos"] = round(((t.get("fin") or time.time()) - t["inicio"]) / 60, 1)
    if (t.get("consumo") or {}).get("pct"):
        r["gasto_pct"] = t["consumo"]["pct"]  # lo que gastó de verdad (5h, semana)
    if t.get("estimado_pct"):
        r["estimado_pct"] = t["estimado_pct"]  # lo que se estimó al delegar
    if t.get("tokens") is not None:  # opencode: tokens y costo en USD (0 en los modelos gratis)
        r["tokens"], r["costo_usd"] = t["tokens"], t.get("costo_usd", 0)
    if t["estado"] in ACTIVOS and os.path.isdir(t.get("copia") or ""):
        cambios = _cambios(t)
        r["cambios"] = [f"{e} {p}" for e, p in cambios]
        r["fuera_de_reserva"] = [p for _, p in cambios if not any(_cubre(a, p) for a in t["archivos"])]
    return r


def estado(datos, tid=None):
    if tid:
        t = next((x for x in todos(datos) if x["id"] == tid), None)
        if not t:
            raise Error(f"no existe el trabajo «{tid}»")
        r = resumen(t)
        jdir = os.path.join(_dir(datos), tid)
        for nombre, clave in (("respuesta.txt", "respuesta"), ("salida.log", "salida")):
            try:
                txt = open(os.path.join(jdir, nombre), encoding="utf-8", errors="replace").read()
                r[clave] = txt[-4000:]
            except OSError:
                pass
        return r
    return [resumen(t) for t in todos(datos)[:30]]


def diff(datos, tid):
    t = _leer(datos, tid)
    if t["estado"] not in ACTIVOS:
        raise Error(f"el trabajo está {t['estado']}: ya no hay copia")
    _git(["add", "-A", "-N"], t["copia"], check=False)
    d = _git(["diff", t["base"], "--", "."], t["carpeta"], check=False)
    return d if len(d) < 60000 else d[:60000] + "\n… (diff recortado: más de 60 000 caracteres)"


def _huella(contenido):
    """sha1 sin distinguir fin de línea: la copia puede salir con LF y el proyecto tener CRLF (autocrlf)."""
    return hashlib.sha1(contenido.replace(b"\r\n", b"\n")).hexdigest()


def _hash(ruta):
    try:
        return _huella(open(ruta, "rb").read())
    except OSError:
        return None


def aplicar(datos, tid, forzar=False):
    """Lleva los cambios de la copia al proyecto. No pisa cambios hechos en el proyecto mientras tanto."""
    t = _leer(datos, tid)
    if t["estado"] == "corriendo":
        raise Error("el trabajo sigue corriendo")
    if t["estado"] != "terminado" and not forzar:
        raise Error(f"el trabajo está {t['estado']}; para aplicarlo igual usa forzar")
    if not os.path.isdir(t.get("copia") or ""):
        raise Error("ya no hay copia de este trabajo")
    cambios = _cambios(t)
    if not cambios:
        raise Error("el trabajo no cambió nada")
    fuera = [p for _, p in cambios if not any(_cubre(a, p) for a in t["archivos"])]
    if fuera and not forzar:
        raise Error("tocó archivos fuera de su reserva: " + ", ".join(fuera[:10]) + ". Revísalos y usa forzar.")
    if any(p.startswith("../") for _, p in cambios):
        raise Error("cambió archivos fuera de la carpeta del proyecto: no se aplica")
    # Conflicto: el archivo del proyecto ya no es igual al que vio el agente al empezar.
    choques = []
    for est, p in cambios:
        destino = os.path.join(t["proyecto"], p)
        rel_base = os.path.relpath(os.path.join(t["carpeta"], p), t["copia"]).replace("\\", "/")
        r = subprocess.run(["git", "show", f"{t['base']}:{rel_base}"], cwd=t["copia"], capture_output=True,
                           creationflags=NO_WIN)
        antes = _huella(r.stdout) if r.returncode == 0 else None
        if _hash(destino) != antes:
            choques.append(p)
    if choques:
        raise Error("estos archivos cambiaron en el proyecto mientras el agente trabajaba: " + ", ".join(choques[:10])
                    + ". Mira el diff y aplica a mano lo que sirva, o descarta el trabajo.")
    for est, p in cambios:
        origen, destino = os.path.join(t["carpeta"], p), os.path.join(t["proyecto"], p)
        if est.startswith("D"):
            if os.path.exists(destino):
                os.remove(destino)
        else:
            os.makedirs(os.path.dirname(destino), exist_ok=True)
            shutil.copy2(origen, destino)
    _cerrar(datos, t, "aplicado")
    return [f"{e} {p}" for e, p in cambios], {"gasto_pct": (t.get("consumo") or {}).get("pct"),
                                             "estimado_pct": t.get("estimado_pct")}


def _borrar(carpeta):
    """rmtree que también borra los archivos de solo lectura (los objetos de .git en Windows)."""
    import stat

    def quitar_lectura(fn, ruta, *_):
        try:
            os.chmod(ruta, stat.S_IWRITE)
            fn(ruta)
        except Exception:
            pass

    if os.path.isdir(carpeta):
        if sys.version_info >= (3, 12):
            shutil.rmtree(carpeta, onexc=quitar_lectura)
        else:
            shutil.rmtree(carpeta, onerror=quitar_lectura)


def _cerrar(datos, t, nuevo):
    if t.get("modo") == "worktree":
        _git(["worktree", "remove", "--force", t["copia"]], t["raiz"], check=False)
        _git(["branch", "-D", t["rama"]], t["raiz"], check=False)
    _borrar(os.path.join(_dir(datos), t["id"], "copia"))
    t.update(estado=nuevo, fin=t.get("fin") or time.time())
    _guardar(datos, t)


def descartar(datos, tid):
    t = _leer(datos, tid)
    for pid in (t.get("pid"), t.get("pid_guardian")):
        if _vivo(pid):
            try:
                import psutil
                for h in psutil.Process(pid).children(recursive=True) + [psutil.Process(pid)]:
                    h.kill()
            except Exception:
                pass
    t["estado"] = "descartando"  # el guardián ya no lo marca como terminado
    _guardar(datos, t)
    _cerrar(datos, t, "descartado")
