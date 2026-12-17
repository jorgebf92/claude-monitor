"""Cuánto cupo gasta un trabajo delegado, y si alcanza antes de lanzarlo.

Unidad común: Mequiv, millones de tokens «equivalentes» pesados como el precio: entrada nueva 1, entrada
leída de caché 0,1, salida (con razonamiento) 6. Con ese peso, el historial de Codex predice el % gastado
de cada ventana con ~10 % de error.

- Lo que gastó un trabajo: sus tokens exactos (la sesión de Codex, o la salida json de agy) por el
  % por Mequiv de esa cuenta.
- El % por Mequiv: Codex lo calibra con sus propias sesiones (traen rate_limits); Antigravity, con la
  diferencia de `agy usage` antes y después de cada trabajo que corrió solo en su grupo.
- Lo que gastará uno nuevo: Mequiv por unidad de trabajo (medido en los trabajos anteriores) por sus
  unidades (tamaño de los archivos reservados y del encargo).
"""
import glob, json, os, re, shutil, statistics, subprocess, sys, time, urllib.request

NO_WIN = 0x08000000 if sys.platform == "win32" else 0
PESOS = (1.0, 0.1, 6.0)  # entrada nueva, entrada de caché, salida
RESERVA = 5.0  # puntos de cupo que no se planea gastar
VENTANAS = ("5h", "semana")
# Antes de medir trabajos propios. Codex: mediana de 20 sesiones «codex exec» (0,12 Mequiv por trabajo de
# ~2 unidades). Antigravity: dos trabajos de 2 unidades medidos el 16-12-2026 (0,03-0,04 Mequiv).
# Claude (otra cuenta tuya, `claude -p`): sin medir todavía, se supone como Codex.
PRIOR_MEQ_UNIDAD = {"codex": 0.06, "gemini": 0.014, "agy_claude": 0.014, "claude": 0.06}
# % por Mequiv antes de calibrar. Codex Plus: ajuste de 7 semanas y 17 ventanas de 5 h. Gemini: un trabajo
# medido el 16-12-2026 dio ~8 (5 h) y ~2 (semana); se dobla por precaución hasta tener medidas propias.
# Claude en Antigravity: sin medir, se supone igual.
PRIOR_CAL = {"codex": {"5h": 12.0, "semana": 2.0}, "gemini": {"5h": 16.0, "semana": 4.0},
             "agy_claude": {"5h": 16.0, "semana": 4.0}, "claude": {"5h": 16.0, "semana": 4.0}}
# Bajada del cupo que se cree: `agy usage` varía unas décimas entre lecturas; Claude da % enteros.
RUIDO = {"agy": 0.3, "claude": 1.0}
# Puntos de cupo medidos (sumando ventanas o trabajos) a partir de los cuales la calibración propia vale
# Antigravity: sus lecturas saltan hasta ~1 punto (se vio el cupo «subir» tras un trabajo): hacen falta más puntos.
MIN_PUNTOS = {"codex": 2.0, "agy": 3.0, "claude": 3.0}
PLAN_PRIOR_CODEX = "plus"  # el plan con que se midieron los valores de arranque de Codex
# Sin trabajos medidos de ese modelo: se escala por su nivel de consumo
MULT_CONSUMO = {"muy bajo": 0.4, "bajo": 0.6, "medio": 1.0, "alto": 1.8, "muy alto": 3.0}
AGY_GRUPO = {"gemini": "Gemini Models", "agy_claude": "Claude and GPT models"}
# Pesos de Claude por precio: escribir caché cuesta 1,25 veces la entrada y la salida 5 veces
PESOS_CLAUDE = (1.0, 1.25, 0.1, 5.0)  # entrada nueva, escritura de caché, lectura de caché, salida
IGNORAR = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".next"}


def inicio(t):
    """Cuándo empezó el intento actual de un trabajo (uno continuado tiene varios)."""
    return t.get("inicio_intento") or t["inicio"]


def mequiv(nuevo, cache, salida):
    return (PESOS[0] * nuevo + PESOS[1] * cache + PESOS[2] * salida) / 1e6


def claves(ia, suf=""):
    """Claves de cuotas.json de las ventanas (5 h, semana) que gasta esa IA."""
    return {"codex": ("codex5" + suf, "codex7" + suf), "gemini": ("gemini5", "gemini7"),
            "agy_claude": ("agy3p5", "agy3p7"), "claude": ("claude5" + suf, "claude7" + suf)}[ia]


def grupo(ia, cuenta_dir=""):
    """Qué cupo comparten los trabajos: el grupo de modelos de Antigravity o la carpeta de la cuenta de Claude."""
    if ia == "claude":
        return "claude:" + os.path.normcase(os.path.normpath(cuenta_dir or ""))
    return AGY_GRUPO.get(ia)


def _grupo_t(t):
    return grupo(t["ia"], t.get("cuenta_dir", ""))


def _ruido(ia):
    return RUIDO["claude" if ia == "claude" else "agy"]


# ---------------- Tamaño del trabajo ----------------
def _peso_archivo(ruta):
    try:
        return 1 + os.path.getsize(ruta) / 10240  # 1 por archivo + 1 por cada 10 KB que tendrá que leer
    except OSError:
        return 1.0  # archivo nuevo


def unidades(proyecto, archivos, encargo):
    """(total, {archivo: unidades}). Una carpeta reservada cuenta una cuarta parte de lo que hay dentro:
    el agente no suele leerla entera. El encargo suma 1 por cada 2000 caracteres, repartido."""
    por = {}
    for a in archivos:
        ruta = os.path.join(proyecto, a)
        if os.path.isdir(ruta):
            dentro = 0.0
            for base, dirs, files in os.walk(ruta):
                dirs[:] = [d for d in dirs if d not in IGNORAR]
                dentro += sum(_peso_archivo(os.path.join(base, f)) for f in files)
            por[a] = 1 + dentro / 4
        else:
            por[a] = _peso_archivo(ruta)
    extra = len(encargo or "") / 2000
    suma = sum(por.values()) or 1
    por = {a: round(u + extra * u / suma, 2) for a, u in por.items()}
    return round(sum(por.values()), 2), por


# ---------------- Lo que gastó de verdad ----------------
def tokens_codex(carpeta_cuenta, cwd, desde):
    """Mequiv de las sesiones de Codex que corrieron en cwd desde ese momento. None si no hay."""
    total, hay = 0.0, False
    objetivo = os.path.normcase(os.path.normpath(cwd))
    for fp in glob.glob(os.path.join(carpeta_cuenta, "sessions", "**", "*.jsonl"), recursive=True):
        try:
            if os.path.getmtime(fp) < desde - 60:
                continue
            with open(fp, encoding="utf-8", errors="ignore") as f:
                meta = json.loads(f.readline()).get("payload", {})
                if os.path.normcase(os.path.normpath(meta.get("cwd", ""))) != objetivo:
                    continue
                ultimo = None
                for ln in f:
                    if '"total_token_usage"' in ln:
                        try:
                            ultimo = json.loads(ln)["payload"]["info"]["total_token_usage"]
                        except Exception:
                            pass
        except Exception:
            continue
        if ultimo:
            hay = True
            cache = ultimo.get("cached_input_tokens", 0)
            total += mequiv(ultimo["input_tokens"] - cache, cache, ultimo.get("output_tokens", 0))
    return round(total, 5) if hay else None


def salida_agy(texto):
    """De la salida json de `agy -p --output-format json`: (Mequiv, respuesta). None si no se entiende."""
    for ln in reversed(texto.splitlines()):
        ln = ln.strip()
        if not ln.startswith("{"):
            continue
        try:
            d = json.loads(ln)
        except Exception:
            continue
        u = d.get("usage")
        if isinstance(u, dict):
            m = mequiv(u.get("input_tokens", 0), u.get("cache_read_tokens", 0),
                       u.get("output_tokens", 0) + u.get("thinking_tokens", 0))
            return round(m, 5), str(d.get("response") or "")
    return None


def salida_opencode(texto):
    """De la salida `opencode run --format json` (un evento por línea): {tokens, costo_usd, respuesta, error}.
    None si no hay ningún evento. Los tokens suman entrada, salida, razonamiento y caché de cada paso."""
    tokens, costo, textos, error, status, hay = 0, 0.0, [], "", None, False
    for ln in texto.splitlines():
        ln = ln.strip()
        if not ln.startswith("{"):
            continue
        try:
            e = json.loads(ln)
        except Exception:
            continue
        hay = True
        p = e.get("part") or {}
        if e.get("type") == "step_finish":
            t = p.get("tokens") or {}
            c = t.get("cache") or {}
            tokens += sum(int(t.get(k) or 0) for k in ("input", "output", "reasoning"))
            tokens += int(c.get("read") or 0) + int(c.get("write") or 0)
            costo += float(p.get("cost") or 0)
        elif e.get("type") == "text" and p.get("text"):
            textos.append(p["text"])
        elif e.get("type") == "error":
            err = e.get("error") or {}
            d = err.get("data") or {}
            error = str(d.get("message") or err.get("name") or err)[:300]
            status = d.get("statusCode")
    if not hay:
        return None
    return {"tokens": tokens, "costo_usd": round(costo, 4), "respuesta": "\n\n".join(textos), "error": error,
            "status": status}


def salida_claude(texto):
    """De la salida json de `claude -p --output-format json`: (Mequiv, respuesta, es_error). None si no se entiende.
    Suma todos los modelos que usó (también los baratos de tareas internas)."""
    for ln in reversed(texto.splitlines()):
        ln = ln.strip()
        if not ln.startswith("{"):
            continue
        try:
            d = json.loads(ln)
        except Exception:
            continue
        if d.get("type") != "result":
            continue
        usos = list((d.get("modelUsage") or {}).values())
        if usos:
            filas = [(u.get("inputTokens", 0), u.get("cacheCreationInputTokens", 0),
                      u.get("cacheReadInputTokens", 0), u.get("outputTokens", 0)) for u in usos]
        else:
            u = d.get("usage") or {}
            filas = [(u.get("input_tokens", 0), u.get("cache_creation_input_tokens", 0),
                      u.get("cache_read_input_tokens", 0), u.get("output_tokens", 0))]
        m = sum(sum(p * x for p, x in zip(PESOS_CLAUDE, f)) for f in filas) / 1e6
        return round(m, 5), str(d.get("result") or ""), bool(d.get("is_error"))
    return None


def claude_usage(carpeta_cuenta):
    """{grupo: {"5h": queda %, "semana": queda %}} de esa cuenta de Claude, con el token de su carpeta. None si no
    se puede (sin token o vencido: el recolector lo renueva)."""
    try:
        o = json.load(open(os.path.join(carpeta_cuenta, ".credentials.json"), encoding="utf-8"))["claudeAiOauth"]
        if o.get("expiresAt", 0) / 1000 < time.time() + 60:
            return None
        rq = urllib.request.Request("https://api.anthropic.com/api/oauth/usage", headers={
            "Authorization": "Bearer " + o["accessToken"], "anthropic-beta": "oauth-2025-04-20",
            "User-Agent": "monitor-widget"})
        with urllib.request.urlopen(rq, timeout=15) as r:
            u = json.loads(r.read())
        out = {w: 100 - float(u[k]["utilization"] or 0) for w, k in (("5h", "five_hour"), ("semana", "seven_day"))
               if u.get(k)}
        return {grupo("claude", carpeta_cuenta): out} if out else None
    except Exception:
        return None


def _agy_usage_una(exe):
    r = subprocess.run([exe, "usage", "--json"], capture_output=True, text=True, timeout=45,
                       creationflags=NO_WIN, encoding="utf-8")
    out = {}
    for g in json.loads(r.stdout)["command"]["data"]["groups"]:
        for b in g.get("buckets", []):
            w = {"5h": "5h", "weekly": "semana"}.get(b.get("window"))
            if w:
                out.setdefault(g["name"], {})[w] = float(b.get("remaining_fraction", 0)) * 100
    return out


_CORTE = re.compile(r"usage limit|rate[ _-]?limit|quota|resource[ _-]?exhausted|limit reached|"
                    r"out of credits|insufficient credits|try again (?:at|in) |hit your (?:\w+ )?limit|too many requests|"
                    r"statusCode\W+429\b|status\W+429\b", re.I)


def corte_por_cupo(texto, codigo):
    """¿El agente se cortó por falta de cupo? Mira el final de su salida: el error de un agente que falló, o el
    status de la salida json de agy (puede salir con código 0 y status de error)."""
    cola = texto[-4000:]
    if codigo != 0:
        return bool(_CORTE.search(cola))
    for ln in reversed(cola.splitlines()):
        ln = ln.strip()
        if ln.startswith("{") and ('"status"' in ln or '"is_error"' in ln):
            try:
                d = json.loads(ln)
            except Exception:
                continue
            if "is_error" in d:  # claude -p: el error viene en result
                return bool(d.get("is_error")) and bool(_CORTE.search(str(d.get("result") or "")))
            return d.get("status") not in (None, "SUCCESS") and bool(_CORTE.search(ln))
    return False


def agy_usage(veces=3):
    """{grupo: {"5h": queda %, "semana": queda %}} con `agy usage --json`, mediana de varias lecturas
    (una sola varía unas décimas). None si falla."""
    exe = shutil.which("agy")
    if not exe:
        return None
    lecturas = []
    for _ in range(veces):
        try:
            lecturas.append(_agy_usage_una(exe))
        except Exception:
            pass
    if not lecturas:
        return None
    out = {}
    for g in lecturas[0]:
        for w in lecturas[0][g]:
            vals = [l[g][w] for l in lecturas if w in l.get(g, {})]
            out.setdefault(g, {})[w] = statistics.median(vals)
    return out


def medir(t, otros, cal_cuenta):
    """Lo que gastó el trabajo t al terminar: {mequiv, pct: {5h, semana}}. None si no se pudo.
    otros: los demás trabajos, para saber si otro del mismo grupo de agy corrió a la vez."""
    m = t.get("mequiv")
    if m is None:
        return None
    out = {"mequiv": m, "pct": {w: round(m * cal_cuenta[w], 3) for w in VENTANAS}}
    baja = _baja(t, otros)
    if baja and m > 0:
        # Lo que bajó el cupo es suyo: si supera el ruido, vale más que la conversión por tokens
        out["pct"].update({w: round(b, 3) for w, b in baja.items() if b >= _ruido(t["ia"])})
    return out


def _grupos_agy(ia, historial, cuenta_dir=""):
    """[(Mequiv sumados, {ventana: puntos que bajó el cupo})] por cada grupo de trabajos que se solaparon."""
    g_ = grupo(ia, cuenta_dir)
    xs = sorted((t for t in historial if _grupo_t(t) == g_ and t.get("fin")), key=inicio)
    grupos, actual, fin = [], [], 0.0
    for t in xs:
        if actual and inicio(t) >= fin:
            grupos.append(actual)
            actual = []
        actual.append(t)
        fin = max(fin if len(actual) > 1 else 0.0, t["fin"])
    if actual:
        grupos.append(actual)
    out = []
    for g in grupos:
        if any(t.get("mequiv") is None for t in g):
            continue  # uno sin medir: la bajada del cupo no se puede repartir
        antes = (g[0].get("cupo_antes") or {}).get(g_)
        despues = (max(g, key=lambda t: t["fin"]).get("cupo_despues") or {}).get(g_)
        m = sum(t["mequiv"] for t in g)
        if antes and despues and m > 0:
            baja = {w: antes[w] - despues[w] for w in VENTANAS if w in antes and w in despues}
            if all(b >= 0 for b in baja.values()):  # el cupo no sube al gastar: una bajada negativa es lectura mala
                out.append((m, baja))
    return out


def _baja(t, otros):
    """Puntos que bajó el cupo (Antigravity o cuenta de Claude) durante el trabajo t, si corrió solo en su grupo."""
    g_ = _grupo_t(t)
    if not g_:
        return None
    antes, despues = (t.get("cupo_antes") or {}).get(g_), (t.get("cupo_despues") or {}).get(g_)
    if not antes or not despues:
        return None
    fin, ini = t.get("fin") or time.time(), inicio(t)
    if any(o["id"] != t["id"] and _grupo_t(o) == g_ and inicio(o) < fin
           and (o.get("fin") or time.time()) > ini for o in otros):
        return None
    return {w: antes[w] - despues[w] for w in VENTANAS if w in antes and w in despues}


# ---------------- Calibración: % de cupo por Mequiv ----------------
def calibrar_codex(carpeta_cuenta, cache_file):
    """% por Mequiv de una cuenta de Codex, medido con sus sesiones. Se guarda 1 día.
    used_percent va en enteros, pero el momento en que cambia de entero es exacto: en cada ventana se cuentan
    los Mequiv gastados entre su primer cambio y el último, que son puntos enteros justos. Así basta una
    ventana donde el contador cambió dos veces, aunque la cuenta tenga mucho cupo y suba despacio."""
    try:
        cache = json.load(open(cache_file, encoding="utf-8"))
    except Exception:
        cache = {}
    c = cache.get("cal_codex_v3", {}).get(carpeta_cuenta)
    if c and time.time() - c.get("epoch", 0) < 86400:
        return c
    ev, plan = [], None
    for fp in glob.glob(os.path.join(carpeta_cuenta, "sessions", "**", "*.jsonl"), recursive=True):
        try:
            if os.path.getmtime(fp) < time.time() - 60 * 86400:
                continue
            for ln in open(fp, encoding="utf-8", errors="ignore"):
                if '"token_count"' not in ln or '"secondary"' not in ln:
                    continue
                try:
                    p = json.loads(ln)
                    pl = p["payload"]
                    last, rl = pl["info"]["last_token_usage"], pl["rate_limits"]
                    ev.append((p["timestamp"], last, rl["primary"], rl["secondary"], rl.get("plan_type")))
                except Exception:
                    continue
        except OSError:
            continue
    ev.sort(key=lambda e: e[0])
    plan = next((e[4] for e in reversed(ev) if e[4]), None)  # el plan de la cuenta, según su sesión más nueva
    out = {"epoch": time.time(), "ventanas": 0, "plan": plan, "propia": {}}
    for w, i in (("5h", 2), ("semana", 3)):
        vent = {}  # ventana -> [Mequiv acumulado, último entero, (acum, entero) del primer cambio, del último]
        for _, last, *lim in ev:
            v = lim[i - 2]
            if not v:
                continue
            x = vent.setdefault(v["resets_at"] // 600, [0.0, v["used_percent"], None, None])
            cache_t = last.get("cached_input_tokens", 0)
            x[0] += mequiv(last["input_tokens"] - cache_t, cache_t, last.get("output_tokens", 0))
            u = v["used_percent"]
            if u != x[1] and u < 99:  # cambió de entero (al tope ya no sube aunque se gaste más)
                x[2] = x[2] or (x[0], u)
                x[3] = (x[0], u)
            x[1] = u
        tramos = [(x[3][0] - x[2][0], x[3][1] - x[2][1]) for x in vent.values()
                  if x[2] and x[3][1] > x[2][1] and x[3][0] > x[2][0]]
        puntos = sum(d for _, d in tramos)
        if puntos >= MIN_PUNTOS["codex"]:
            # mediana por ventana con 3 o más (una ventana rara no la mueve); si no, puntos sobre Mequiv
            out[w] = round(statistics.median(d / m for m, d in tramos) if len(tramos) >= 3
                           else puntos / sum(m for m, _ in tramos), 3)
            out["ventanas"] += len(tramos)
            out["propia"][w] = True
        else:
            out[w] = PRIOR_CAL["codex"][w]
    cache.setdefault("cal_codex_v3", {})[carpeta_cuenta] = out
    try:
        json.dump(cache, open(cache_file, "w", encoding="utf-8"))
    except OSError:
        pass
    return out


def calibracion(ia, carpeta_cuenta, cache_file, historial):
    """{5h, semana: % por Mequiv, base: de dónde sale, sin_calibrar: si son valores de arranque de otro plan}."""
    if ia == "codex":
        c = calibrar_codex(carpeta_cuenta, cache_file)
        plan, propia = c.get("plan"), c.get("propia") or {}
        out = {"5h": c["5h"], "semana": c["semana"], "plan": plan}
        if all(propia.get(w) for w in VENTANAS):
            out["base"] = f"calibrado con {c['ventanas']} ventanas de tus sesiones de Codex (plan {plan or 'sin dato'})"
        elif plan == PLAN_PRIOR_CODEX:
            out["base"] = "valores de arranque medidos en otra cuenta Plus, como la tuya (aún sin historial para calibrar)"
        else:
            out["base"] = (f"valores de arranque de una cuenta Plus; tu plan es {plan or 'desconocido'} y aún no hay "
                           "historial para calibrarlo")
            out["sin_calibrar"] = True
        return out
    # Antigravity: lo que bajó el cupo sobre los Mequiv gastados, sumado entre trabajos para compensar el ruido de
    # cada lectura. Los que corrieron a la vez en el mismo grupo cuentan juntos: el cupo antes del primero y después
    # del último, contra los Mequiv de todos (al orquestar, lo normal es lanzarlos en paralelo).
    # Claude (otra cuenta): igual, con el % que da su consulta de uso antes y después de cada trabajo.
    pares = _grupos_agy(ia, historial, carpeta_cuenta if ia == "claude" else "")
    clave, quien = ("claude", "esa cuenta de Claude") if ia == "claude" else ("agy", "Antigravity")
    out = {}
    for w in VENTANAS:
        bajas = [(m, b[w]) for m, b in pares if w in b]
        puntos = sum(x for _, x in bajas)
        out[w] = round(puntos / sum(m for m, _ in bajas), 2) if puntos >= MIN_PUNTOS[clave] and puntos > 0 else None
    if all(out[w] for w in VENTANAS):
        out["base"] = f"calibrado con {len(pares)} trabajo(s) tuyos de {quien}"
    else:
        out.update({w: out[w] or PRIOR_CAL[ia][w] for w in VENTANAS})
        origen = ("supuestos, sin medir todavía en ningún plan de Claude" if ia == "claude"
                  else "medidos en un plan de 20 USD de Google")
        out["base"] = (f"valores de arranque ({origen}): tus trabajos de {quien} aún no suman "
                       f"{MIN_PUNTOS[clave]:g} puntos de cupo medido en cada ventana")
        out["sin_calibrar"] = True
    return out


def por_unidad(ia, modelo, nivel, historial):
    """(Mequiv por unidad probable, alto, de dónde sale), con los trabajos ya medidos."""
    def muestras(f):  # los cortados por cupo o continuados no gastaron lo de un trabajo entero en una IA
        return [t["consumo"]["mequiv"] / t["unidades"] for t in historial
                if f(t) and (t.get("consumo") or {}).get("mequiv") is not None and t.get("unidades")
                and not t.get("intentos") and t.get("estado") != "sin_cupo" and not t.get("corte_por_cupo")]
    for xs, base in ((muestras(lambda t: t["ia"] == ia and t.get("modelo") == modelo), "este modelo"),
                     (muestras(lambda t: t["ia"] == ia), "esta IA con otros modelos")):
        if len(xs) >= 3:
            xs = sorted(xs)
            alto = xs[min(len(xs) - 1, int(0.9 * len(xs)))] if len(xs) >= 10 else max(xs) * 1.5
            return statistics.median(xs), max(alto, statistics.median(xs)), f"{len(xs)} trabajos medidos de {base}"
    xs = muestras(lambda t: t["ia"] == ia)
    if xs:
        p = statistics.mean(xs)
        return p, p * 2.5, f"solo {len(xs)} trabajo(s) medido(s): estimación gruesa"
    p = PRIOR_MEQ_UNIDAD[ia] * MULT_CONSUMO.get(nivel, 1.0)
    return p, p * 3, "sin trabajos medidos todavía: estimación inicial gruesa"


# ---------------- Estimación ----------------
_REL = re.compile(r"en (?:(\d+)d)? ?(?:(\d+)h)?(?:(\d+)m)?")


def reinicia(cuota):
    """Cuándo vuelve el cupo, del texto «reinicia: … (en 2d 17h)» que deja el recolector."""
    m = _REL.search((cuota or {}).get("detalle", "") or "")
    if not m or not any(m.groups()):
        return None
    d, h, mi = (int(x or 0) for x in m.groups())
    try:
        medido = time.mktime(time.strptime(cuota["medido"][:19], "%Y-%m-%dT%H:%M:%S"))
    except Exception:
        medido = time.time()
    falta = max(0, medido + d * 86400 + h * 3600 + mi * 60 - time.time())
    return f"en {int(falta // 86400)}d {int(falta % 86400 // 3600)}h" if falta >= 86400 else \
        f"en {int(falta // 3600)}h {int(falta % 3600 // 60)}m"


def estimar(cuotas, ia, modelo, nivel, suf, carpeta_cuenta, cache_file, historial, proyecto, archivos, encargo):
    """Si el trabajo cabe en el cupo de esa cuenta y, si no, qué parte cabe ahora."""
    total, por = unidades(proyecto, archivos, encargo)
    cal = calibracion(ia, carpeta_cuenta, cache_file, historial)
    p50, p90, base = por_unidad(ia, modelo, nivel, historial)
    out = {"unidades": total, "estimado_pct": {}, "queda_pct": {}, "reinicia": {}, "base": f"{base}; {cal['base']}"}
    if cal.get("sin_calibrar"):
        out["sin_calibrar"] = True
        out["aviso"] = ("El cupo de esta cuenta aún no está calibrado para su plan: los % pueden estar muy lejos. "
                        "Antes de un trabajo grande, delega uno pequeño (1-2 archivos) para medir y vuelve a estimar.")
    disp = {}
    for w, k in zip(VENTANAS, claves(ia, suf)):
        out["estimado_pct"][w] = {"probable": round(p50 * total * cal[w], 2), "alto": round(p90 * total * cal[w], 2)}
        q = (cuotas.get(k) or {}).get("queda_pct")
        out["queda_pct"][w] = q
        out["reinicia"][w] = reinicia(cuotas.get(k))
        if q is not None:
            disp[w] = q - RESERVA
    if not disp:
        out.update(alcanza="sin datos", nota="no hay cuota medida de esa cuenta: no se puede saber si alcanza")
        return out
    alto = {w: out["estimado_pct"][w]["alto"] for w in disp}
    prob = {w: out["estimado_pct"][w]["probable"] for w in disp}
    if all(alto[w] <= disp[w] for w in disp):
        out["alcanza"] = "sí"
    elif all(prob[w] <= disp[w] for w in disp):
        out["alcanza"] = "justo"
        out["nota"] = "cabe si gasta lo normal, pero no si se complica: divídelo o ten otra cuenta a mano"
    else:
        out["alcanza"] = "no"
    if out["alcanza"] != "sí":
        # Qué parte cabe: los archivos en el orden dados, mientras la estimación alta quepa en todas las ventanas
        ahora, usado = [], 0.0
        for a in archivos:
            if all((usado + por[a]) * p90 * cal[w] <= disp[w] for w in disp):
                ahora.append(a)
                usado += por[a]
            else:
                break
        out["ahora"] = ahora
        out["despues"] = archivos[len(ahora):]
        out["cabe_ahora_pct_del_trabajo"] = round(100 * min(1.0, min(max(disp[w], 0) / alto[w] for w in disp if alto[w] > 0)), 0)
        apretada = min(disp, key=lambda w: disp[w] - alto[w])
        out["ventana_que_limita"] = {"ventana": apretada, "reinicia": out["reinicia"][apretada]}
        if not ahora:
            out["nota"] = ("ni el primer archivo cabe con margen: espera a que reinicie la ventana que limita, "
                           "usa otra cuenta o parte el encargo en pasos más chicos dentro de ese archivo")
    out["por_archivo"] = {a: {"unidades": u, "semana_pct": round(u * p50 * cal["semana"], 2)} for a, u in por.items()}
    return out
