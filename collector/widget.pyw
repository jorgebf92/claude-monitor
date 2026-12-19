"""Widget overlay siempre visible: PC, cuotas IA, OpenRouter y VPS.
Arrastrar con el mouse. Doble clic: minimizar/expandir. Clic derecho: menú.

Modos:
  widget.pyw                 ventana flotante (y recolecta datos)
  widget.pyw --solo-datos    sin ventana: solo recolecta (para el panel Monitor de Claude)
  widget.pyw --ctl ACCION    control desde el mod: status | ventana-on | ventana-off | datos-on | parar
Datos y configuración: carpeta MONITOR_DATOS, o ~/monitor-widget.
"""
import ctypes, json, os, glob, re, shutil, subprocess, sys, threading, time, urllib.request
from datetime import datetime, timedelta, timezone

FALTAN = []  # paquetes de Python que no están instalados
try:
    import psutil
except ImportError:
    psutil = None
    FALTAN.append("psutil")
try:
    import tkinter as tk
except ImportError:
    tk = None
    FALTAN.append("tkinter")
try:
    from PIL import Image, ImageChops, ImageDraw, ImageFont
except ImportError:
    Image = None
    FALTAN.append("Pillow")
try:
    from PIL import ImageTk  # necesita tkinter: si falta tkinter, falla aunque Pillow esté
except ImportError:
    ImageTk = None

WIN, MAC = sys.platform == "win32", sys.platform == "darwin"
HOME = os.path.expanduser("~")
BASE = os.path.dirname(os.path.abspath(__file__))  # código y logos (dentro del plugin)
DATOS = os.environ.get("MONITOR_DATOS") or os.path.join(HOME, "monitor-widget")  # config y estado del usuario
os.makedirs(DATOS, exist_ok=True)
CFG_FILE = os.path.join(DATOS, "config.json")
CFG_DEFECTO = {"vps_host": "", "openrouter_api_key": "", "openrouter_alerta_usd": 5, "colab_unidades_mes": 200,
               "intervalo_local_s": 3, "intervalo_remoto_s": 60, "opencode_pago": False}
CFG = {}


def clave_opencode(proveedor):
    """Clave de API que guardó `opencode auth login` para ese proveedor ("" si no hay)."""
    for base in (os.environ.get("XDG_DATA_HOME") or os.path.join(HOME, ".local", "share"),):
        try:
            d = json.load(open(os.path.join(base, "opencode", "auth.json"), encoding="utf-8"))
            e = d.get(proveedor) or {}
            if e.get("type") == "api" and isinstance(e.get("key"), str):
                return e["key"].strip()
        except Exception:
            pass
    return ""


SECRETS_AGY_FILE = os.environ.get("MONITOR_SECRETS_FILE") or os.path.join(DATOS, ".secrets_agy.json")


def _claves_secretas_agy():
    try:
        d = json.load(open(SECRETS_AGY_FILE, encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def cargar_cfg():
    """Lee config.json (se relee en cada ciclo: los cambios del panel se aplican sin reiniciar).
    La clave de OpenRouter que pasa el plugin (opción secreta) manda sobre la del archivo."""
    try:
        nuevo = {**CFG_DEFECTO, **json.load(open(CFG_FILE, encoding="utf-8"))}
    except Exception:
        nuevo = dict(CFG_DEFECTO)
        if not os.path.exists(CFG_FILE):
            json.dump(nuevo, open(CFG_FILE, "w", encoding="utf-8"), indent=1)
    sec = _claves_secretas_agy()
    or_key = os.environ.get("MONITOR_OPENROUTER_KEY") or str(sec.get("openrouter_key") or "").strip()
    if or_key:
        nuevo["openrouter_api_key"] = or_key
    # NVIDIA: la opción del plugin, secretos locales de Antigravity, NVIDIA_API_KEY o `opencode auth login`;
    # nunca se escribe en config.json
    nv_sec = str(sec.get("nvidia_key") or "").strip()
    nuevo["nvidia_api_key"] = (os.environ.get("MONITOR_NVIDIA_KEY") or nv_sec or os.environ.get("NVIDIA_API_KEY")
                               or clave_opencode("nvidia"))
    CFG.clear()
    CFG.update(nuevo)


cargar_cfg()
POS_FILE = os.path.join(DATOS, "pos.json")
NO_WIN = 0x08000000 if WIN else 0  # CREATE_NO_WINDOW: sin consola al llamar comandos en Windows
# Fuente de emoji a color de cada sistema y el tamaño que acepta (las de mapa de bits solo tienen uno).
EMOJI_FONTS = [(r"C:\Windows\Fonts\seguiemj.ttf", 96), ("/System/Library/Fonts/Apple Color Emoji.ttc", 96),
               ("/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf", 109),
               ("/usr/share/fonts/noto/NotoColorEmoji.ttf", 109),
               ("/usr/share/fonts/google-noto-emoji/NotoColorEmoji.ttf", 109)]

UI_FILE = os.path.join(DATOS, "ui.json")  # preferencias de pantalla: tema, opacidad, secciones colapsadas
try:
    UI = json.load(open(UI_FILE, encoding="utf-8"))
except Exception:
    UI = {}


def save_ui():
    try:
        json.dump(UI, open(UI_FILE, "w", encoding="utf-8"))
    except Exception:
        pass


# KEY: color que Windows vuelve 100 % transparente en la ventana del contenido (no se usa en nada más).
THEMES = {
    "noche": dict(BG="#0f1216", CARD="#1c222b", TRACK="#2c333d", FG="#e8eaed", DIM="#9aa3ad",
                  OK="#4ade80", WARN="#facc15", BAD="#f87171", ACC="#60a5fa", KEY="#0d1014",
                  EDGE="#262d37", BKEY="#ff00fe"),
    "dia": dict(BG="#eef1f5", CARD="#ffffff", TRACK="#d5dbe3", FG="#1b1f24", DIM="#56606b",
                OK="#15803d", WARN="#b45309", BAD="#dc2626", ACC="#1d4ed8", KEY="#f2f4f7",
                EDGE="#e2e7ee", BKEY="#ff00fe"),
    # BKEY: transparente en la ventana trasera (esquinas). Color que el dibujo nunca produce.
}
TEMA = UI.get("tema", "noche") if UI.get("tema") in THEMES else "noche"
globals().update(THEMES[TEMA])

# clave -> dict(txt, col, pct, sub)
state = {}
lock = threading.Lock()


def put(k, txt, col=FG, pct=None, sub=""):
    with lock:
        state[k] = {"txt": txt, "col": col, "pct": pct, "sub": sub, "at": time.time()}


# Cuotas que cualquier sesión de Claude puede leer sin gastar tokens consultando.
CUOTAS_FILE = os.path.join(DATOS, "cuotas.json")
CUOTAS = {"claude5": "Claude Pro 5h", "claude7": "Claude Pro semanal", "codex5": "Codex 5h", "codex7": "Codex semanal",
          "gemini5": "Gemini (agy) 5h", "gemini7": "Gemini (agy) semanal",
          "agy3p5": "Claude/GPT en Antigravity 5h", "agy3p7": "Claude/GPT en Antigravity semanal",
          "colab": "Colab unidades de cómputo", "or": "OpenRouter saldo USD",
          "nv": "NVIDIA (sin tope de tokens: límite por minuto)", "oc": "opencode (modelos gratis y de pago)"}


def nombres_cuotas():
    """CUOTAS más una entrada por cada cuenta extra de Claude y Codex."""
    out = dict(CUOTAS)
    for tipo, base in (("claude", "Claude"), ("codex", "Codex")):
        for suf, _, nombre in cuentas(tipo)[1:]:
            out[tipo + "5" + suf] = f"{base} 5h ({nombre})"
            out[tipo + "7" + suf] = f"{base} semanal ({nombre})"
    return out


def dump_cuotas():
    with lock:
        snap = dict(state)
    out = {}
    for k, nombre in nombres_cuotas().items():
        s = snap.get(k)
        if not s:
            continue
        out[k] = {"nombre": nombre, "queda_pct": None if s["pct"] is None else round(s["pct"], 1),
                  "texto": s["txt"], "detalle": s["sub"].replace("⟳ ", "reinicia: "),
                  "medido": datetime.fromtimestamp(s["at"]).isoformat(timespec="seconds")}
    data = {"actualizado": datetime.now().isoformat(timespec="seconds"),
            "nota": "queda_pct = porcentaje que QUEDA (100 = sin usar). En OpenRouter es saldo/total.",
            "cuotas": out}
    tmp = CUOTAS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, CUOTAS_FILE)


ESTADO_FILE = os.path.join(DATOS, "estado.json")


def dump_estado():
    """Todo lo que muestra el widget, para el panel Monitor de la app de Claude (mod monitor)."""
    with lock:
        snap = dict(state)
    nivel = {OK: "ok", WARN: "warn", BAD: "bad", DIM: "dim", FG: "fg", ACC: "acc"}
    secs = []
    for sid, sicon, stitle, skeys, rows in layout():
        filas = []
        for icon, title, key in rows:
            s = snap.get(key)
            filas.append({"icono": icon, "img": icon_name(icon), "titulo": title, "clave": key,
                          "txt": s["txt"] if s else "…", "sub": s["sub"] if s else "",
                          "pct": None if not s or s["pct"] is None else round(s["pct"], 1),
                          "nivel": nivel.get(s["col"], "fg") if s else "dim"})
        secs.append({"id": sid, "icono": sicon, "img": icon_name(sicon), "titulo": stitle, "resumen": list(skeys), "filas": filas})
    data = {"actualizado": datetime.now().isoformat(timespec="seconds"), "epoch": time.time(),
            "firma": os.environ.get("MONITOR_FIRMA", ""),
            "pid": os.getpid(), "secciones": secs, "trabajos": trabajos_recientes(),
            "opencode": bool(shutil.which("opencode"))}
    tmp = ESTADO_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, ESTADO_FILE)


def trabajos_recientes():
    """Trabajos delegados en curso o de la última hora, para la sección «Trabajando ahora» (sin leer diffs)."""
    try:
        import trabajos
        out = []
        for t in trabajos.todos(DATOS):
            if t["estado"] in trabajos.ACTIVOS or time.time() - (t.get("fin") or 0) < 3600:
                out.append({"id": t["id"], "ia": trabajos.IAS.get(t["ia"], t["ia"]), "modelo": t.get("modelo") or "",
                            "cuenta": t.get("cuenta") or "",
                            "estado": t["estado"], "archivos": t["archivos"], "nota": t.get("nota", ""),
                            "proyecto": os.path.basename(t["proyecto"]),
                            "minutos": round(((t.get("fin") or time.time()) - t["inicio"]) / 60, 1),
                            "gasto_pct": (t.get("consumo") or {}).get("pct"), "estimado_pct": t.get("estimado_pct"),
                            "tokens": t.get("tokens"), "costo_usd": t.get("costo_usd")})
        return out[:8]
    except Exception:
        return []


def exportar_iconos():
    """Iconos estilo E en PNG para el panel de Claude: gris medio, legible con la app en claro o en oscuro."""
    if Image is None:
        return
    carpeta = os.path.join(DATOS, "iconos")
    os.makedirs(carpeta, exist_ok=True)
    todos = {sicon: True for _, sicon, _, _, _ in layout()}
    for *_, rows in layout():
        for icon, _, _ in rows:
            todos.setdefault(icon, False)
    for ic, encabezado in todos.items():
        col = color_icono(ic, (120, 128, 138), (138, 145, 154), (150, 156, 164), encabezado)
        icono_e(ic, col).resize((64, 64), Image.LANCZOS).save(os.path.join(carpeta, icon_name(ic) + ".png"))


def loop_estado():
    try:
        exportar_iconos()
    except Exception:
        pass
    while True:
        try:
            dump_estado()
        except Exception:
            pass
        time.sleep(5)


def col_pct(p, warn=75, bad=90):
    return BAD if p >= bad else WARN if p >= warn else OK


def col_left(left):
    """Color para cuotas: lo que queda (mucho = verde)."""
    return BAD if left <= 10 else WARN if left <= 25 else OK


def gb(b):
    return f"{b / 1024**3:.1f}G"


def hhmm(ts):
    """epoch -> 'HH:MM (en Xh Ym)' en hora local."""
    d = datetime.fromtimestamp(ts)
    left = ts - time.time()
    if left <= 0:
        return "ya pasó"
    h, m = int(left // 3600), int(left % 3600 // 60)
    dia = "" if d.date() == datetime.now().date() else "lun mar mié jue vie sáb dom".split()[d.weekday()] + " "
    if h < 48:
        return f"{dia}{d:%H:%M} (en {h}h{m:02d}m)"
    return f"{dia}{d:%d/%m %H:%M} (en {h // 24}d {h % 24}h)"


FS_REALES = {"ext4", "ext3", "xfs", "btrfs", "zfs", "f2fs", "apfs", "hfs", "ntfs", "exfat", "vfat", "fuseblk"}


def drives():
    """Discos locales: en Windows las letras fijas; en Linux y Mac los sistemas de archivos reales, sin repetir."""
    out, vistos = [], set()
    for p in psutil.disk_partitions():
        if WIN:
            if "fixed" not in p.opts and p.fstype == "":
                continue
        else:
            if p.fstype not in FS_REALES or p.mountpoint.startswith(("/snap", "/boot", "/System/Volumes")) \
                    or p.device in vistos:
                continue
            vistos.add(p.device)
        out.append(p.mountpoint)
    return out


def disk_label(mp):
    return f"Disco {mp[:2]}" if WIN else f"Disco {mp if len(mp) <= 10 else '…' + mp[-9:]}"


# ---------------- PC local ----------------
def poll_local():
    while True:
        try:
            vm = psutil.virtual_memory()
            put("ram", f"{gb(vm.used)}/{gb(vm.total)}", col_pct(vm.percent), vm.percent)
            for mp in drives():
                try:
                    u = psutil.disk_usage(mp)
                except Exception:
                    continue
                put("disk:" + mp, f"{gb(u.free)} libre", col_pct(u.percent, 80, 92), u.percent)
            c = psutil.cpu_percent()
            put("cpu", f"{c:.0f}%", col_pct(c), c)
        except Exception as e:
            put("cpu", f"err {e.__class__.__name__}", DIM)
        gpu()
        put("cput", **cpu_temp())
        time.sleep(CFG.get("intervalo_local_s", 3))


def gpu():
    """GPU NVIDIA con nvidia-smi (Windows y Linux). Sin NVIDIA: la fila lo dice."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        put("gput", "sin NVIDIA", DIM, sub="nvidia-smi no está instalado")
        put("vram", "n/d", DIM)
        return
    try:
        r = subprocess.run([exe, "--query-gpu=temperature.gpu,memory.used,memory.total,utilization.gpu",
                            "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5,
                           creationflags=NO_WIN)
        t, mu, mt, ut = [x.strip() for x in r.stdout.strip().splitlines()[0].split(",")]
        put("gput", f"{t}°C · uso {ut}%", col_pct(int(t), 75, 85), min(100, int(t)))
        pv = int(mu) / int(mt) * 100
        put("vram", f"{int(mu)/1024:.1f}G/{int(mt)/1024:.1f}G", col_pct(pv), pv)
    except Exception as e:
        put("gput", f"err {e.__class__.__name__}", DIM)


def cpu_temp():
    """Temperatura de la CPU: Linux con psutil; Windows con LibreHardwareMonitor (servidor web, puerto 8085)."""
    if not WIN:
        try:
            temps = psutil.sensors_temperatures() if hasattr(psutil, "sensors_temperatures") else {}
        except Exception:
            temps = {}
        for chip in ("coretemp", "k10temp", "zenpower", "cpu_thermal", "acpitz"):
            for t in temps.get(chip, []):
                if chip in ("coretemp",) and not t.label.startswith("Package"):
                    continue
                return dict(txt=f"{t.current:.0f}°C", col=col_pct(t.current, 80, 92), pct=min(100, t.current))
        return dict(txt="n/d", col=DIM, sub="macOS no da la temperatura sin permisos de administrador" if MAC
                    else "sin sensor (en WSL o máquina virtual no hay)")
    try:
        with urllib.request.urlopen("http://localhost:8085/data.json", timeout=1) as r:
            data = json.loads(r.read())
        best = []

        def walk(n, in_cpu=False):
            in_cpu = in_cpu or "cpu" in n.get("ImageURL", "").lower() or "intel core" in n.get("Text", "").lower() \
                or "ryzen" in n.get("Text", "").lower()
            if in_cpu and "°C" in str(n.get("Value", "")) and ("Package" in n.get("Text", "") or "Tctl" in n.get("Text", "")):
                best.append(float(n["Value"].split()[0].replace(",", ".")))
            for c in n.get("Children", []):
                walk(c, in_cpu)
        walk(data)
        if best:
            return dict(txt=f"{best[0]:.0f}°C", col=col_pct(best[0], 80, 92), pct=min(100, best[0]))
    except Exception:
        pass
    return dict(txt="n/d", col=DIM, sub="abre LibreHardwareMonitor")


# ---------------- Cuotas IA ----------------
def cuentas(tipo):
    """Cuentas de Codex o Claude: la principal (carpeta por defecto) y las extra de config.json.
    Devuelve [(sufijo, carpeta, nombre)]; la principal tiene sufijo "" (claves claude5, codex5...)."""
    if tipo == "codex":
        principal = os.environ.get("CODEX_HOME") or os.path.join(HOME, ".codex")
    else:
        principal = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(HOME, ".claude")
    out = [("", principal, "")]
    for c in CFG.get(f"cuentas_{tipo}", []) or []:
        nombre, carpeta = str(c.get("nombre", "")).strip(), str(c.get("dir", "")).strip()
        if nombre and carpeta:
            out.append(("@" + nombre, os.path.normpath(os.path.expanduser(carpeta)), nombre))
    return out


_claude_last = {}  # sufijo de cuenta -> última consulta (epoch)
CLAUDE_CACHE = os.path.join(DATOS, "claude_cache.json")  # última lectura buena: sobrevive a los reinicios


def _cache_claude(filas=None):
    """Sin argumento lee la caché; con filas {clave: estado} las guarda."""
    try:
        cache = json.load(open(CLAUDE_CACHE, encoding="utf-8"))
    except Exception:
        cache = {}
    if filas is None:
        return cache
    cache.update(filas)
    try:
        json.dump(cache, open(CLAUDE_CACHE, "w", encoding="utf-8"), ensure_ascii=False)
    except Exception:
        pass


# Lo mismo que usa `claude` para renovar su token (cliente público de Claude Code, sin secreto).
OAUTH_TOKEN_URL = "https://platform.claude.com/v1/oauth/token"
OAUTH_CLIENT_ID = "9d1c250a-e61b-44d9-88ed-5944d1962f5e"


def renovar_token_claude(ruta):
    """Renueva el token vencido de una cuenta y lo guarda en su .credentials.json, como haría `claude`.

    Relee el archivo justo antes por si `claude` ya lo renovó, cambia solo los campos del token y escribe con un
    reemplazo atómico, así `claude` sigue leyendo el token nuevo. Devuelve el claudeAiOauth vigente o None."""
    try:
        todo = json.load(open(ruta, encoding="utf-8"))
        o = todo["claudeAiOauth"]
        if o.get("expiresAt", 0) / 1000 > time.time() + 300:
            return o  # ya lo renovó otro
        cuerpo = json.dumps({"grant_type": "refresh_token", "refresh_token": o["refreshToken"],
                             "client_id": OAUTH_CLIENT_ID}).encode()
        rq = urllib.request.Request(OAUTH_TOKEN_URL, data=cuerpo, method="POST", headers={
            "Content-Type": "application/json", "User-Agent": "monitor-widget"})
        with urllib.request.urlopen(rq, timeout=15) as r:
            n = json.loads(r.read())
        o["accessToken"] = n["access_token"]
        if n.get("refresh_token"):
            o["refreshToken"] = n["refresh_token"]
        o["expiresAt"] = int((time.time() + float(n.get("expires_in", 3600))) * 1000)
        if n.get("scope"):
            o["scopes"] = n["scope"].split()
        tmp = ruta + ".monitor-tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(todo, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, ruta)
        return o
    except Exception:
        return None


def claude_api(suf="", carpeta=None):
    """Uso real de una cuenta con el token que dejó `claude` en su carpeta. False: no hay token legible."""
    if time.time() - _claude_last.get(suf, 0) < 180:  # consulta como mucho cada 3 min
        return True
    carpeta = carpeta or os.path.join(HOME, ".claude")
    k5, k7 = "claude5" + suf, "claude7" + suf
    try:
        o = json.load(open(os.path.join(carpeta, ".credentials.json"), encoding="utf-8"))["claudeAiOauth"]
    except Exception:  # en macOS el token está en el Llavero, no en un archivo
        return False
    if o.get("expiresAt", 0) / 1000 < time.time() + 60:
        # Vencido: renovarlo como `claude` (si alguien lo usa a la vez, el archivo ya trae el nuevo y se toma ese).
        o = renovar_token_claude(os.path.join(carpeta, ".credentials.json"))
        if not o:
            put(k5, "token vencido", WARN, sub="no se pudo renovar: abre `claude` con esa cuenta")
            put(k7, "token vencido", WARN)
            _claude_last[suf] = time.time()  # no reintentar en cada vuelta
            return True
    rq = urllib.request.Request("https://api.anthropic.com/api/oauth/usage", headers={
        "Authorization": "Bearer " + o["accessToken"], "anthropic-beta": "oauth-2025-04-20",
        "User-Agent": "monitor-widget"})
    try:
        with urllib.request.urlopen(rq, timeout=15) as r:
            u = json.loads(r.read())
    except Exception as e:
        if getattr(e, "code", None) == 429:  # límite de consultas: conservar el último dato y reintentar en 3 min
            _claude_last[suf] = time.time()
            with lock:
                viejos = {k: dict(state[k]) for k in (k5, k7) if k in state and state[k]["pct"] is not None}
            if not viejos:  # recién arrancado: usar la última lectura guardada (si es de menos de 1 día)
                viejos = {k: v for k, v in _cache_claude().items()
                          if k in (k5, k7) and time.time() - v.get("at", 0) < 86400}
            for k, v in viejos.items():
                put(k, v["txt"], v["col"], v["pct"], v["sub"].split(" · límite")[0] + " · límite de consultas, reintento en 3 min")
            if viejos:
                return True
        put(k5, "error", BAD, sub=f"consulta de uso: {e.__class__.__name__}")
        return True
    for key, lbl in (("five_hour", k5), ("seven_day", k7)):
        w = u.get(key)
        if not w:
            put(lbl, "n/d", DIM)
            continue
        ra = datetime.fromisoformat(w["resets_at"]).timestamp() if w.get("resets_at") else None
        left = 100 - float(w.get("utilization") or 0)
        put(lbl, f"queda {left:.0f}%", col_left(left), left, f"⟳ {hhmm(ra) if ra else '?'}")
    _claude_last[suf] = time.time()
    with lock:
        _cache_claude({k: dict(state[k]) for k in (k5, k7) if k in state})
    return True


def claude_rl():
    for suf, carpeta, nombre in cuentas("claude"):
        if claude_api(suf, carpeta):
            continue
        if suf:  # cuenta extra sin token
            put("claude5" + suf, "sin datos", DIM, sub=f"inicia sesión: CLAUDE_CONFIG_DIR={carpeta} claude")
            put("claude7" + suf, "sin datos", DIM)
            continue
        claude_rl_archivo()


def claude_rl_archivo():
    """Respaldo de la cuenta principal: claude_rl.json que escribe la línea de estado de Claude Code."""
    f = os.path.join(DATOS, "claude_rl.json")
    if not os.path.exists(f):
        put("claude5", "sin datos", DIM, sub="falta: claude auth login en terminal")
        put("claude7", "sin datos", DIM)
        return
    d = json.load(open(f, encoding="utf-8"))
    rl = d["rate_limits"]
    age = (time.time() - d["saved_at"]) / 60
    for key, lbl in (("five_hour", "claude5"), ("seven_day", "claude7")):
        w = rl.get(key) or {}
        if "used_percentage" not in w:
            put(lbl, "n/d", DIM)
            continue
        used = float(w["used_percentage"])
        ra = w.get("resets_at")
        if ra and ra < time.time():
            used = 0.0
        left = 100 - used
        sub = f"⟳ {hhmm(ra) if ra else '?'}" + (f" · dato de hace {age:.0f}m" if age > 30 else "")
        put(lbl, f"queda {left:.0f}%", col_left(left), left, sub)


def codex_rl():
    for suf, carpeta, nombre in cuentas("codex"):
        codex_una(suf, carpeta)


def codex_una(suf, carpeta):
    """Cuota de una cuenta de Codex: la última línea con rate_limits en sus sesiones."""
    k5, k7 = "codex5" + suf, "codex7" + suf
    files = sorted(glob.glob(os.path.join(carpeta, "sessions", "**", "*.jsonl"), recursive=True),
                   key=os.path.getmtime, reverse=True)[:20]
    for fp in files:
        with open(fp, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 3_000_000))
            lines = f.read().decode("utf-8", "ignore").splitlines()
        for ln in reversed(lines):
            if '"primary":{' not in ln:
                continue
            try:
                rl = json.loads(ln)["payload"]["rate_limits"]
            except Exception:
                continue
            for key, lbl in (("primary", k5), ("secondary", k7)):
                w = rl.get(key)
                if not w:
                    put(lbl, "n/d", DIM)
                    continue
                if w["resets_at"] <= time.time():
                    put(lbl, "queda 100%", OK, 100, "⟳ ventana ya reiniciada")
                    continue
                left = 100 - w["used_percent"]
                put(lbl, f"queda {left:.0f}%", col_left(left), left, f"⟳ {hhmm(w['resets_at'])}")
            return
    put(k5, "sin datos", DIM, sub=f"nada en {os.path.join(carpeta, 'sessions')}")
    put(k7, "sin datos", DIM)


_agy_last = {"t": 0}
# (grupo de agy, ventana) -> clave del widget
AGY_KEYS = {("Gemini Models", "5h"): "gemini5", ("Gemini Models", "weekly"): "gemini7",
            ("Claude and GPT models", "5h"): "agy3p5", ("Claude and GPT models", "weekly"): "agy3p7"}


def gemini_quota():
    """Cuota de Antigravity CLI (`agy usage --json`, v1.5.22+), sin abrir sesión."""
    if time.time() - _agy_last["t"] < 180:  # como mucho cada 3 min
        return
    exe = shutil.which("agy")
    if not exe:
        _agy_last["t"] = time.time()
        put("gemini5", "no instalado", DIM, sub="Antigravity CLI (agy) no está en el PATH")
        put("gemini7", "no instalado", DIM)
        put("agy3p5", "no instalado", DIM)
        put("agy3p7", "no instalado", DIM)
        return
    try:
        r = subprocess.run([exe, "usage", "--json"], capture_output=True, text=True, timeout=45,
                           creationflags=NO_WIN, encoding="utf-8")
        groups = json.loads(r.stdout)["command"]["data"]["groups"]
    except Exception as e:
        put("gemini5", "error", BAD, sub=f"agy usage: {e.__class__.__name__}")
        return
    for g in groups:
        for b in g.get("buckets", []):
            key = AGY_KEYS.get((g.get("name"), b.get("window")))
            if not key:
                continue
            left = float(b.get("remaining_fraction", 0)) * 100
            rt = b.get("reset_time")
            sub = f"⟳ {hhmm(datetime.fromisoformat(rt.replace('Z', '+00:00')).timestamp())}" if rt else "⟳ sin uso en esta ventana"
            put(key, f"queda {left:.0f}%", col_left(left), left, sub)
    _agy_last["t"] = time.time()


_colab_last = {"t": 0}
def colab_exe():
    """CLI oficial de Colab: en el PATH o en el entorno ~/tools/colab-cli."""
    for c in (shutil.which("colab"), os.path.join(HOME, "tools", "colab-cli", "Scripts", "colab.exe"),
              os.path.join(HOME, "tools", "colab-cli", "bin", "colab")):
        if c and os.path.exists(c):
            return c
    return None


def colab():
    """Unidades de cómputo de Colab con la CLI oficial (`colab usage`), sesión ya guardada."""
    if time.time() - _colab_last["t"] < 300:  # como mucho cada 5 min
        return
    _colab_last["t"] = time.time()
    exe = colab_exe()
    if not exe:
        put("colab", "sin CLI", DIM, sub="falta google-colab-cli")
        return
    out = ""
    try:
        r = subprocess.run([exe, "usage"], capture_output=True, text=True, timeout=60,
                           creationflags=NO_WIN, encoding="utf-8", stdin=subprocess.DEVNULL)
        out = r.stdout + r.stderr
        bal = float(re.search(r"Current balance:\s*([\d.]+)", out).group(1))
        rate = float(re.search(r"Usage rate:\s*([\d.]+)", out).group(1))
    except Exception as e:
        put("colab", "error", BAD, sub="inicia sesión: colab usage" if "auth" in out.lower()
            else f"colab usage: {e.__class__.__name__}")
        return
    mes = CFG.get("colab_unidades_mes", 200)
    pct = bal / mes * 100 if mes else 0
    sub = f"de {mes}/mes" + (f"  · gastando {rate:.2f}/h (~{bal / rate:.0f} h)" if rate > 0 else "")
    put("colab", f"{bal:.1f} u", col_left(min(pct, 100)), min(pct, 100), sub)


def openrouter():
    key = CFG.get("openrouter_api_key") or os.environ.get("OPENROUTER_API_KEY")
    if not key:
        put("or", "sin clave", DIM, sub=f"pon openrouter_api_key en {CFG_FILE}")
        return
    try:
        rq = urllib.request.Request("https://openrouter.ai/api/v1/credits", headers={"Authorization": "Bearer " + key})
        with urllib.request.urlopen(rq, timeout=10) as r:
            d = json.loads(r.read())["data"]
        total = d["total_credits"]
        bal = total - d["total_usage"]
        alert = CFG.get("openrouter_alerta_usd", 5)
        col = BAD if bal < alert else WARN if bal < alert * 2 else OK
        put("or", f"${bal:.2f}", col, (bal / total * 100) if total else 0,
            f"de ${total:.2f}" + ("  · ¡RECARGAR!" if bal < alert else ""))
    except Exception as e:
        put("or", "error", BAD, sub=e.__class__.__name__)


# ---------------- NVIDIA ----------------
NVIDIA_URL = "https://integrate.api.nvidia.com/v1"
NVIDIA_FILE = os.path.join(DATOS, "nvidia.json")  # modelos que funcionan con tu clave (se prueban 1 vez al día)
NVIDIA_NO_CHAT = re.compile(r"embed|rerank|clip|guard|safety|detector|pii|translate|retriever|calibration|"
                            r"starcoder|decision|decider|tts|whisper|flux|image|cosmos-transfer|paligemma", re.I)
_nv = {"probando": False}


def _nv_pedir(clave, ruta, cuerpo=None, timeout=15):
    rq = urllib.request.Request(NVIDIA_URL + ruta, data=json.dumps(cuerpo).encode() if cuerpo else None,
                                headers={"Authorization": "Bearer " + clave, "Accept": "application/json",
                                         "Content-Type": "application/json", "User-Agent": "monitor-widget"})
    with urllib.request.urlopen(rq, timeout=timeout) as r:
        return json.loads(r.read())


def _catalogo_opencode():
    """{id de NVIDIA: costo de salida} del catálogo de opencode (sus modelos conocidos)."""
    try:
        d = json.load(open(os.path.join(HOME, ".cache", "opencode", "models.json"), encoding="utf-8"))
        return d.get("nvidia", {}).get("models", {}), d
    except Exception:
        return {}, {}


def _nv_huella(clave):
    import hashlib
    return hashlib.sha256(clave.encode()).hexdigest()[:12]


def probar_nvidia(clave):
    """Prueba cada modelo de chat de la lista de NVIDIA con una consulta de 1 token y anota cuáles responden."""
    from concurrent.futures import ThreadPoolExecutor
    _nv["probando"] = True
    try:
        ids = sorted(m["id"] for m in _nv_pedir(clave, "/models")["data"] if not NVIDIA_NO_CHAT.search(m["id"]))

        def una(mid):
            t0 = time.time()
            try:
                _nv_pedir(clave, "/chat/completions", {"model": mid, "max_tokens": 1,
                                                       "messages": [{"role": "user", "content": "hola"}]}, 30)
                demora[mid] = round(time.time() - t0, 1)
                return mid, "ok"
            except urllib.error.HTTPError as e:
                return mid, "límite por minuto" if e.code == 429 else ("clave rechazada" if e.code in (401, 403)
                                                                        else f"error {e.code}")
            except Exception:
                return mid, "no respondió"

        demora = {}
        with ThreadPoolExecutor(4) as ex:  # 4 a la vez: lejos del límite de ~40 por minuto
            res = dict(ex.map(una, ids))
        ok = [m for m, r in res.items() if r == "ok"]
        cat, _ = _catalogo_opencode()
        ok.sort(key=lambda m: demora.get(m, 99))  # el más rápido primero: es el de por defecto
        d = {"epoch": time.time(), "firma": _nv_huella(clave), "funcionan": ok, "segundos": demora,
             "fallan": {m: r for m, r in res.items() if r != "ok"},
             "clave_rechazada": not ok and any(r == "clave rechazada" for r in res.values()),
             "extra_opencode": [m for m in ok if m not in cat]}
        tmp = NVIDIA_FILE + ".tmp"
        json.dump(d, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        os.replace(tmp, NVIDIA_FILE)
    except Exception:
        pass
    finally:
        _nv["probando"] = False


def nvidia_modelos():
    try:
        return json.load(open(NVIDIA_FILE, encoding="utf-8"))
    except Exception:
        return {}


def _num(txt):
    """«29.6K» → 29600, «1.2M» → 1200000, «$0.05» → 0.05."""
    t = txt.strip().replace("$", "").replace(",", "")
    mult = {"K": 1e3, "M": 1e6, "B": 1e9}.get(t[-1:].upper(), 1)
    try:
        return float(t[:-1] if mult != 1 else t) * mult
    except ValueError:
        return 0.0


def opencode_stats(dias):
    """`opencode stats`: todo lo que gastó opencode (tú y los trabajos delegados) en los últimos N días.
    {"costo": USD, "tokens": n, "modelos": {id: {"tokens": n, "costo": USD}}}, o None si falla."""
    exe = shutil.which("opencode")
    if not exe:
        return None
    try:
        r = subprocess.run([exe, "stats", "--pure", "--days", str(dias), "--tools", "0", "--models"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
                           creationflags=NO_WIN, stdin=subprocess.DEVNULL)
    except Exception:
        return None
    out = {"costo": 0.0, "tokens": 0, "modelos": {}}
    actual = None
    for ln in r.stdout.splitlines():
        m = re.match(r"\W*([A-Za-z][\w ./()-]*?)\s{2,}(\$?[\d.,]+[KMB]?)\s*\W*$", ln)
        modelo = re.match(r"\W*(\w[\w.\-]*/[\w.\-/]+)\s*\W*$", ln)
        if modelo:
            actual = out["modelos"].setdefault(modelo.group(1), {"tokens": 0, "costo": 0.0})
            continue
        if not m:
            continue
        clave, valor = m.group(1).strip(), _num(m.group(2))
        if actual is None:  # resumen general
            if clave == "Total Cost":
                out["costo"] = valor
            elif clave in ("Input", "Output", "Cache Read", "Cache Write"):
                out["tokens"] += int(valor)
        elif clave in ("Input Tokens", "Output Tokens", "Cache Read", "Cache Write"):
            actual["tokens"] += int(valor)
        elif clave == "Cost":
            actual["costo"] = valor
    return out


_oc = {"t": 0, "hoy": None, "mes": None}


def opencode_uso():
    """Estadísticas de opencode de hoy y de 30 días, leídas cada 5 min (en la ventana, cada minuto se repite)."""
    if time.time() - _oc["t"] > 300:
        _oc.update(t=time.time(), hoy=opencode_stats(1), mes=opencode_stats(30))
    return _oc["hoy"], _oc["mes"]


def tokens_nvidia():
    """Tokens que gastaste en modelos de NVIDIA (con opencode, tú o los trabajos): (hoy, 30 días)."""
    hoy, mes = opencode_uso()

    def suma(st):
        return sum(v["tokens"] for k, v in ((st or {}).get("modelos") or {}).items() if k.startswith("nvidia/"))

    return suma(hoy), suma(mes)


def opencode_fila():
    exe = shutil.which("opencode")
    if not exe:
        put("oc", "no instalado", DIM, sub="instala opencode: npm i -g opencode-ai")
        return
    lista = modelos().get("opencode") or []
    gratis = [x for x in lista if not x["pago"]]
    de_pago = len(lista) - len(gratis)
    hoy, mes = opencode_uso()
    if hoy is None:
        put("oc", f"{len(gratis)} gratis", OK, None, "no se pudo leer opencode stats")
        return
    costo = (mes or {}).get("costo", 0)
    sub = f"hoy {_miles(int(hoy['tokens']))} · 30 días {_miles(int((mes or {}).get('tokens', 0)))} tokens"
    sub += f" · ${costo:.2f}" if costo else " · $0"
    if de_pago:
        sub += f" · {de_pago} de pago " + ("activados" if CFG.get("opencode_pago") else "apagados")
    put("oc", f"{len(gratis)} gratis", WARN if costo else OK, None, sub)


def _miles(n):
    return f"{n / 1e6:.1f} M" if n >= 1e6 else f"{n / 1e3:.0f} k" if n >= 1000 else str(n)


def nvidia():
    clave = CFG.get("nvidia_api_key", "")
    if not clave:
        put("nv", "sin clave", DIM, sub="en una terminal: opencode auth login -p nvidia (o la opción del plugin «Clave de NVIDIA»)")
        return
    d = nvidia_modelos()
    viejo = d.get("firma") != _nv_huella(clave) or time.time() - d.get("epoch", 0) > 86400
    if viejo and not _nv["probando"]:
        _nv["probando"] = True  # antes de lanzar el hilo: el siguiente ciclo no lanza otro
        threading.Thread(target=probar_nvidia, args=(clave,), daemon=True).start()
    if d.get("firma") != _nv_huella(clave):
        put("nv", "probando…", DIM, sub="probando qué modelos funcionan con tu clave (1 token cada uno)")
        return
    if d.get("clave_rechazada"):
        put("nv", "clave rechazada", BAD, sub="vuelve a guardarla: opencode auth login -p nvidia (o la opción del plugin)")
        return
    hoy, mes = tokens_nvidia()
    n = len(d.get("funcionan") or [])
    limite = any(r == "límite por minuto" for r in (d.get("fallan") or {}).values())
    put("nv", f"{n} modelos", OK if n else WARN, None,
        f"sin tope de tokens · ~40/min · hoy {_miles(hoy)} · 30 días {_miles(mes)} tokens"
        + (" · ¡límite por minuto alcanzado!" if limite else ""))


# ---------------- VPS ----------------
VPS_CMD = ("cat /proc/loadavg; nproc; free -b | awk '/Mem:/{print $2,$3,$7}'; "
           "df -B1 / | awk 'NR==2{print $2,$3,$4}'; cut -d. -f1 /proc/uptime; "
           "systemctl --failed --no-legend 2>/dev/null | wc -l")


def vps():
    host = CFG.get("vps_host", "")
    if not host:
        put("vhealth", "sin configurar", DIM, sub=f"pon vps_host (alias de ~/.ssh/config) en {CFG_FILE}")
        return
    if not shutil.which("ssh"):
        put("vhealth", "sin ssh", DIM, sub="instala el cliente OpenSSH")
        return
    try:
        r = subprocess.run(["ssh","-o", "BatchMode=yes", "-o", "ConnectTimeout=8", host, VPS_CMD],
                           capture_output=True, text=True, timeout=20, creationflags=NO_WIN)
        ln = r.stdout.strip().splitlines()
        load1 = float(ln[0].split()[0])
        ncpu = int(ln[1])
        mt, mu, ma = map(int, ln[2].split())
        dt, du, df = map(int, ln[3].split())
        up = int(ln[4])
        failed = int(ln[5])
        mp = (mt - ma) / mt * 100
        dp = du / dt * 100
        lp = load1 / ncpu * 100
        put("vram_", f"{gb(mt - ma)}/{gb(mt)}", col_pct(mp), mp, f"libre {gb(ma)}")
        put("vdisk", f"{gb(df)} libre", col_pct(dp, 80, 92), dp, f"de {gb(dt)}")
        put("vload", f"{load1:.2f} / {ncpu} cpu", col_pct(lp, 70, 100), min(100, lp),
            f"encendido {up // 86400}d {up % 86400 // 3600}h")
        probs = []
        if mp >= 90: probs.append("RAM")
        if dp >= 90: probs.append("disco")
        if lp >= 100: probs.append("carga")
        if failed: probs.append(f"{failed} servicio(s) caído(s)")
        warn = mp >= 75 or dp >= 80 or lp >= 70
        if probs:
            put("vhealth", "CRÍTICO", BAD, sub=", ".join(probs))
        else:
            put("vhealth", "ATENCIÓN" if warn else "SALUDABLE", WARN if warn else OK, sub=host)
    except Exception as e:
        put("vhealth", "SIN CONEXIÓN", BAD, sub=e.__class__.__name__)


REMOTE = (claude_rl, codex_rl, gemini_quota, colab, openrouter, nvidia, opencode_fila, vps)


BANDERA = os.path.join(DATOS, "actualizar.ahora")  # el mod la crea para pedir una actualización inmediata


def actualizar_ahora():
    """Consulta todo ya, sin las pausas de 3 y 5 min, y guarda cuotas.json y estado.json."""
    for t in (_agy_last, _colab_last):
        t["t"] = 0
    for k in list(_claude_last):  # Claude limita las consultas de uso: no más de una cada 30 s
        if time.time() - _claude_last[k] > 30:
            _claude_last[k] = 0
    cargar_cfg()
    for fn in REMOTE:
        try:
            fn()
        except Exception as e:
            put(fn.__name__, "error", BAD, sub=str(e)[:40])
    for dump in (dump_cuotas, dump_estado):
        try:
            dump()
        except Exception:
            pass


def poll_remote():
    while True:
        cargar_cfg()
        for fn in REMOTE:
            try:
                fn()
            except Exception as e:
                put(fn.__name__, "error", BAD, sub=str(e)[:40])
        try:
            dump_cuotas()
        except Exception:
            pass
        fin = time.time() + CFG.get("intervalo_remoto_s", 60)
        while time.time() < fin:
            if os.path.exists(BANDERA):
                try:
                    os.remove(BANDERA)
                except Exception:
                    pass
                actualizar_ahora()
            time.sleep(1)


# ---------------- UI ----------------
def layout():
    """Secciones: (id, icono, título, claves del resumen al colapsar, [(icono, título, clave)])."""
    pc = [("🌡️", "CPU temp", "cput"), ("⚙️", "CPU", "cpu"), ("🎮", "GPU", "gput"),
          ("🧠", "RAM", "ram"), ("🎞️", "VRAM", "vram")]
    pc += [("💾", disk_label(mp), "disk:" + mp) for mp in drives()]
    ia = []
    for tipo, logo, base in (("claude", "logo:claude", "Claude"), ("codex", "logo:openai", "Codex")):
        for suf, _, nombre in cuentas(tipo):
            extra = f" · {nombre}" if nombre else ""
            ia += [(logo, f"{base} 5h{extra}", tipo + "5" + suf), (logo, f"{base} 7d{extra}", tipo + "7" + suf)]
    ia += [("logo:gemini", "Gemini 5h", "gemini5"), ("logo:gemini", "Gemini 7d", "gemini7"),
          ("logo:antigravity", "AG Claude/GPT 5h", "agy3p5"), ("logo:antigravity", "AG Claude/GPT 7d", "agy3p7"),
          ("logo:colab", "Colab", "colab"), ("logo:openrouter", "OpenRouter", "or")]
    if CFG.get("nvidia_api_key"):
        ia.append(("logo:nvidia", "NVIDIA", "nv"))
    if shutil.which("opencode"):
        ia.append(("logo:opencode", "opencode", "oc"))
    vps_rows = [("❤️", "Salud", "vhealth"), ("🧠", "RAM", "vram_"), ("💾", "Disco", "vdisk"), ("📈", "Carga", "vload")]
    return [("pc", "🖥️", "PC", ("cput", "ram"), pc),
            ("ia", "logo:ai", "TOKENS IA", ("claude5", "codex5", "gemini7"), ia),
            ("vps", "☁️", "VPS", ("vhealth", "vdisk"), vps_rows)]


def short_txt(key, s):
    """Valor corto para la barra mini y el resumen de una sección colapsada."""
    if key == "ram" and s["pct"] is not None:
        return f"RAM {s['pct']:.0f}%"
    return s["txt"].replace("queda ", "").split(" · ")[0]


MINI = [("🧠", "ram"), ("🎮", "gput"), ("logo:claude", "claude5"), ("logo:openai", "codex5"), ("logo:gemini", "gemini7"), ("logo:colab", "colab"), ("logo:openrouter", "or"),
        ("☁️", "vhealth")]


_emoji_font = []


def emoji_font():
    """Primera fuente de emoji a color que exista en este sistema (o None)."""
    if not _emoji_font:
        f = None
        for path, size in EMOJI_FONTS:
            try:
                f = ImageFont.truetype(path, size)
                break
            except Exception:
                continue
        _emoji_font.append(f)
    return _emoji_font[0]


# ---------------- Iconos (estilo E: sistema monocromo, marcas en tono suave) ----------------
EMOJI_NOMBRE = {"🖥️": "pc", "🌡️": "temp", "⚙️": "cpu", "🎮": "gpu", "🧠": "ram", "🎞️": "vram", "💾": "disco",
                "☁️": "vps", "❤️": "salud", "📈": "carga", "📊": "monitor", "🔅": "opacidad", "◐": "tema"}
# Color propio de cada marca; se mezcla con un gris para que quede sobrio.
MARCA = {"claude": (217, 119, 87), "openai": (16, 163, 127), "gemini": (120, 140, 240), "antigravity": (90, 150, 240),
         "colab": (240, 160, 40), "openrouter": (148, 140, 220), "ai": (150, 130, 240), "nvidia": (118, 185, 0),
         "opencode": (200, 200, 200)}
LINEA = ("monitor", "disco", "carga", "tema")      # emoji que como silueta quedaban en mancha: se dibujan como línea
GLIFO = ("claude", "openai", "openrouter", "nvidia", "opencode")  # logos con fondo: se queda solo el símbolo


def icon_name(ic):
    return ic[5:] if ic.startswith("logo:") else EMOJI_NOMBRE.get(ic, "otro")


def rgb(hexcol):
    return tuple(int(hexcol[i:i + 2], 16) for i in (1, 3, 5))


def _cuadrado(im, n=256):
    im = im.crop(im.getbbox() or (0, 0, im.width, im.height))
    side = max(im.size)
    sq = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    sq.paste(im, ((side - im.width) // 2, (side - im.height) // 2))
    return sq.resize((n, n), Image.LANCZOS)


def _fuente_icono(ic):
    """Imagen original (logo o emoji a color) en 256 px."""
    if ic.startswith("logo:"):
        try:
            return _cuadrado(Image.open(os.path.join(BASE, "logos", ic[5:] + ".png")).convert("RGBA"))
        except Exception:
            ic = "❔"
    big = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    d = ImageDraw.Draw(big)
    font = emoji_font()
    if font:
        d.text((128, 128), ic, font=font, embedded_color=True, anchor="mm")
    else:  # sin fuente de emoji: un punto discreto en su lugar
        d.ellipse((96, 96, 160, 160), fill=(255, 255, 255, 255))
    return _cuadrado(big)


def _linea(nombre, c):
    im = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    d, w = ImageDraw.Draw(im), 20
    if nombre == "monitor":  # tres barras
        for x, h in ((48, 110), (112, 170), (176, 80)):
            d.rounded_rectangle((x, 220 - h, x + 40, 220), 10, fill=c)
        d.line((28, 232, 228, 232), fill=c, width=w)
    elif nombre == "disco":  # unidad de disco
        d.rounded_rectangle((24, 60, 232, 196), 28, outline=c, width=w)
        d.line((24, 140, 232, 140), fill=c, width=w)
        d.ellipse((168, 158, 192, 182), fill=c)
        d.ellipse((128, 158, 152, 182), fill=c)
    elif nombre == "tema":  # círculo mitad relleno: cambiar día / noche
        d.ellipse((28, 28, 228, 228), outline=c, width=w)
        d.pieslice((28, 28, 228, 228), 90, 270, fill=c)
    else:  # carga: línea de tendencia con flecha
        d.line([(28, 196), (92, 132), (140, 164), (224, 72)], fill=c, width=w, joint="curve")
        d.line([(172, 72), (224, 72), (224, 124)], fill=c, width=w, joint="curve")
    return _cuadrado(im)


def icono_e(ic, color):
    """Icono de un solo color (RGB) en 256 px: silueta, línea o símbolo del logo."""
    nombre = icon_name(ic)
    c = tuple(color) + (255,)
    if nombre in LINEA:
        return _linea(nombre, c)
    src = _fuente_icono(ic)
    a = src.getchannel("A")
    if nombre in GLIFO:  # el símbolo es lo que difiere del color de fondo del logo
        px = src.load()
        fondo = px[128, 10][:3] if a.getpixel((128, 10)) > 200 else px[30, 128][:3]
        dif = ImageChops.difference(src.convert("RGB"), Image.new("RGB", src.size, fondo)).convert("L")
        a = ImageChops.multiply(dif.point(lambda v: 0 if v < 70 else min(255, (v - 70) * 4)), a)
        tope = a.getextrema()[1] or 255  # símbolo poco contrastado (blanco sobre naranja): llevarlo a opaco
        a = a.point(lambda v: min(255, v * 255 // tope))
    out = Image.new("RGBA", src.size, c)
    out.putalpha(a)
    return _cuadrado(out)


def color_icono(ic, principal, tenue, mezcla, encabezado):
    """Marcas: su color mezclado con un gris (tono suave). Sistema: principal en encabezados, tenue en filas."""
    marca = MARCA.get(icon_name(ic))
    if marca:
        f = 0.62
        return tuple(int(m * f + g * (1 - f)) for m, g in zip(marca, mezcla))
    return principal if encabezado else tenue


class App:
    def __init__(self):
        try:  # nitidez en pantallas escaladas (125 %, 150 %)
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
        self.root = r = tk.Tk()
        self.k = r.winfo_fpixels("1i") / 96  # factor de escala en píxeles
        if not WIN:  # macOS informa 72 ppp: sin esto todo saldría pequeño
            self.k = max(1.0, self.k)
        r.overrideredirect(True)
        r.attributes("-topmost", True)
        try:
            x, y = json.load(open(POS_FILE))
        except Exception:
            x, y = r.winfo_screenwidth() - int(460 * self.k), 40
        r.geometry(f"+{x}+{y}")
        # Fondo semitransparente con texto nítido: una ventana trasera con alpha pinta fondo y tarjetas;
        # la del contenido vuelve transparente el color KEY y deja opacos texto, barras e iconos.
        self.opac = float(UI.get("opacidad_fondo", CFG.get("opacidad_fondo", 0.85)))
        # -transparentcolor solo existe en Windows: en Linux y macOS, una ventana con opacidad pareja
        # (en Linux hace falta un compositor para que se note).
        self.glass = WIN
        if self.glass:
            self.back = b = tk.Toplevel(r)
            b.overrideredirect(True)
            b.attributes("-topmost", True)
            b.attributes("-alpha", self.opac)
            # Fuera del rectángulo redondeado la ventana trasera es transparente: esquinas redondas.
            b.attributes("-transparentcolor", BKEY)
            self.back_cv = tk.Canvas(b, bg=BKEY, highlightthickness=0)
            self.back_cv.pack(fill="both", expand=True)
            r.attributes("-transparentcolor", KEY)
            r.configure(bg=KEY)
            self.bg = self.card = KEY
        else:
            self.back = b = None
            r.configure(bg=BG, highlightthickness=1, highlightbackground=TRACK)
            self.bg, self.card = BG, CARD
            try:
                r.attributes("-alpha", self.opac)
            except Exception:
                pass
        self.cards = []
        self._icons = {}
        self.compact = False
        self.rows = {}
        self.BAR_W, self.BAR_H = self.px(104), self.px(8)
        self.collapsed = set(UI.get("colapsadas", []))
        self.sections = {}
        self.head_of = {}  # widget del encabezado -> id de sección (clic = colapsar)

        F = lambda size, w="normal": ("Segoe UI", size, w)
        self.frame = tk.Frame(r, bg=self.bg, padx=self.px(8), pady=self.px(8))
        self.frame.pack()
        top = tk.Frame(self.frame, bg=self.bg)
        top.pack(fill="x", padx=self.px(4))
        tk.Label(top, image=self.icon("📊", 16, True), bg=self.bg).pack(side="left")
        tk.Label(top, text="Monitor", bg=self.bg, fg=FG, font=F(10, "bold")).pack(side="left", padx=(self.px(6), 0))
        self.clock = tk.Label(top, text="", bg=self.bg, fg=DIM, font=F(9))
        self.clock.pack(side="right")
        # Control arrastrable de opacidad del fondo (30 % a 100 %).
        self.SL_W, self.SL_H = self.px(80), self.px(16)
        self.slider = tk.Canvas(top, width=self.SL_W, height=self.SL_H, bg=self.bg, highlightthickness=0, cursor="sb_h_double_arrow")
        self.slider.pack(side="right", padx=(0, self.px(10)))
        tk.Label(top, image=self.icon("🔅", 13), bg=self.bg).pack(side="right", padx=(0, self.px(4)))
        # Botón de tema: un clic cambia entre día y noche (más fácil que el menú).
        self.btn_tema = tk.Label(top, image=self.icon("◐", 14, True), bg=self.bg, cursor="hand2")
        self.btn_tema.pack(side="right", padx=(0, self.px(12)), before=self.slider)
        self.draw_slider()
        tk.Frame(self.frame, bg=self.bg, width=self.px(390), height=1).pack()  # ancho mínimo estable

        self._filas = self.firma_filas()
        for sid, sicon, stitle, skeys, rows in layout():
            card = tk.Frame(self.frame, bg=self.card, padx=self.px(10), pady=self.px(7))
            card.pack(fill="x", pady=(self.px(6), 0))
            self.cards.append(card)
            head =tk.Frame(card, bg=self.card, cursor="hand2")
            head.pack(fill="x")
            chev = tk.Label(head, text="▾", bg=self.card, fg=DIM, font=F(10, "bold"), width=2, cursor="hand2")
            chev.pack(side="left")
            hic = tk.Label(head, image=self.icon(sicon, 18, True), bg=self.card, cursor="hand2")
            hic.pack(side="left")
            htl = tk.Label(head, text=stitle, bg=self.card, fg=FG, font=F(10, "bold"), cursor="hand2")
            htl.pack(side="left", padx=(self.px(6), 0))
            summ = tk.Label(head, text="", bg=self.card, fg=DIM, font=F(8, "bold"), cursor="hand2")
            summ.pack(side="right")
            for w in (head, chev, hic, htl, summ):
                self.head_of[str(w)] = sid
            body = tk.Frame(card, bg=self.card)
            row = 0
            for icon, title, key in rows:
                ic = tk.Label(body, image=self.icon(icon, 16), bg=self.card)
                tl = tk.Label(body, text=title, bg=self.card, fg=DIM, font=F(9), anchor="w", width=16)
                bar = tk.Canvas(body, width=self.BAR_W, height=self.BAR_H, bg=self.card, highlightthickness=0)
                val = tk.Label(body, text="…", bg=self.card, fg=FG, font=F(9, "bold"), anchor="w")
                sub = tk.Label(body, text="", bg=self.card, fg=DIM, font=F(8), anchor="w")
                ic.grid(row=row, column=0, sticky="w", padx=(0, self.px(6)), pady=(self.px(3), 0))
                tl.grid(row=row, column=1, sticky="w", padx=(0, self.px(6)), pady=(self.px(3), 0))
                bar.grid(row=row, column=2, sticky="w", padx=(0, self.px(8)), pady=(self.px(3), 0))
                val.grid(row=row, column=3, sticky="w", pady=(self.px(3), 0))
                sub.grid(row=row + 1, column=1, columnspan=3, sticky="w")
                sub.grid_remove()
                self.rows[key] = (bar, val, sub)
                row += 2
            self.sections[sid] = {"body": body, "chev": chev, "summ": summ, "keys": skeys}
            self.show_section(sid)

        # Barra minimizada: iconos + valores en una línea.
        self.mini = tk.Frame(r, bg=self.bg, padx=self.px(8), pady=self.px(4))
        self.mini_vals = {}
        for icon, key in MINI:
            tk.Label(self.mini, image=self.icon(icon, 14), bg=self.bg).pack(side="left", padx=(self.px(6), self.px(2)))
            v = tk.Label(self.mini, text="…", bg=self.bg, fg=FG, font=F(9, "bold"))
            v.pack(side="left")
            self.mini_vals[key] = v

        self.menu = menu = tk.Menu(r, tearoff=0)
        menu.bind("<Unmap>", lambda e: setattr(self, "_menu_hasta", 0))
        menu.add_command(label="Minimizar", command=self.toggle_compact)
        menu.add_command(label="Actualizar ahora", command=lambda: threading.Thread(target=self.refresh_remote, daemon=True).start())
        menu.add_separator()
        menu.add_command(label="☀ Modo día" if TEMA == "noche" else "🌙 Modo noche", command=self.toggle_theme)
        menu.add_separator()
        menu.add_command(label="Salir", command=r.destroy)
        # Solo en la raíz: los hijos heredan sus eventos (bindtags), así cada evento dispara una vez.
        # La ventana trasera recibe los clics que caen en zonas transparentes: mismos manejadores.
        for w in (r, b) if b else (r,):
            w.bind("<ButtonPress-1>", self.start_move)
            w.bind("<B1-Motion>", self.on_move)
            w.bind("<ButtonRelease-1>", self.save_pos)
            w.bind("<Double-Button-1>", self.on_double)
            w.bind("<Button-3>", self.abrir_menu)
        r.bind("<Configure>", lambda e: e.widget is r and self.sync_back())
        r.update_idletasks()
        try:  # la ventana del contenido queda "dueña" de la trasera: siempre encima de ella
            u = ctypes.windll.user32
            hroot, hback = u.GetParent(r.winfo_id()), u.GetParent(b.winfo_id())
            u.SetWindowLongPtrW(ctypes.c_void_p(hroot), -8, ctypes.c_void_p(hback))
        except Exception:
            pass
        self.sync_back()

        threading.Thread(target=poll_local, daemon=True).start()
        threading.Thread(target=poll_remote, daemon=True).start()
        self.tick()
        r.after(3000, self.keep_on_screen)
        r.after(30000, self.revisar_filas)

    def px(self, n):
        return int(round(n * self.k))

    def icon(self, emoji, size, encabezado=False):
        """Icono estilo E: monocromo según el tema; las marcas en su tono suave."""
        key = (emoji, size, encabezado)
        if key not in self._icons:
            mezcla = (200, 205, 212) if TEMA == "noche" else (70, 78, 88)
            col = color_icono(emoji, rgb(FG), rgb(DIM), mezcla, encabezado)
            self._icons[key] = ImageTk.PhotoImage(icono_e(emoji, col).resize((self.px(size),) * 2, Image.LANCZOS))
        return self._icons[key]

    def draw_bar(self, cv, pct, col):
        """Barra con extremos redondeados."""
        cv.delete("all")
        w, h = self.BAR_W, self.BAR_H
        r = h / 2
        cv.create_line(r, r, w - r, r, width=h, fill=TRACK, capstyle="round")
        if pct is not None:
            fw = max(0, min(w, w * pct / 100))
            if fw >= h:
                cv.create_line(r, r, fw - r, r, width=h, fill=col, capstyle="round")
            elif fw > 0:
                cv.create_oval(0, 0, h, h, fill=col, width=0)

    def rrect(self, cv, x0, y0, x1, y1, rad, **kw):
        """Rectángulo con esquinas redondeadas."""
        p = [x0 + rad, y0, x1 - rad, y0, x1, y0, x1, y0 + rad, x1, y1 - rad, x1, y1,
             x1 - rad, y1, x0 + rad, y1, x0, y1, x0, y1 - rad, x0, y0 + rad, x0, y0]
        return cv.create_polygon(p, smooth=True, **kw)

    def sync_back(self):
        """Ventana trasera: mismo tamaño y lugar que el contenido; pinta fondo y tarjetas."""
        if not self.glass:
            return
        r, cv = self.root, self.back_cv
        w, h = r.winfo_width(), r.winfo_height()
        if w < 2:
            return
        self.back.geometry(f"{w}x{h}+{r.winfo_x()}+{r.winfo_y()}")
        boxes = []
        if not self.compact:
            for c in self.cards:
                if c.winfo_ismapped():
                    x, y = c.winfo_rootx() - r.winfo_rootx(), c.winfo_rooty() - r.winfo_rooty()
                    boxes.append((x, y, x + c.winfo_width(), y + c.winfo_height()))
        sig = (w, h, tuple(boxes))
        if sig == getattr(self, "_back_sig", None):  # nada cambió: no redibujar
            return
        self._back_sig = sig
        # Dibujo suavizado: se pinta al triple de tamaño y se reduce (bordes curvos sin dientes).
        S, rad = 3, self.px(14) * 3
        img = Image.new("RGB", (w * S, h * S), BG)  # fuera del panel = BG: el suavizado no deja halo
        mask = Image.new("L", (w * S, h * S), 0)
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((0, 0, w * S - 1, h * S - 1), radius=rad, fill=BG, outline=TRACK, width=S)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, w * S - 1, h * S - 1), radius=rad, fill=255)
        for x0, y0, x1, y1 in boxes:
            d.rounded_rectangle((x0 * S, y0 * S, x1 * S - 1, y1 * S - 1), radius=self.px(10) * S,
                                fill=CARD, outline=EDGE, width=S)
        img = img.resize((w, h), Image.LANCZOS)
        mask = mask.resize((w, h), Image.BOX).point(lambda a: 255 if a >= 128 else 0)
        img.paste(Image.new("RGB", (w, h), BKEY), mask=Image.eval(mask, lambda a: 255 - a))  # esquinas: transparentes
        self._back_img = ImageTk.PhotoImage(img)
        cv.delete("all")
        cv.create_image(0, 0, anchor="nw", image=self._back_img)

    OP_MIN = 0.3

    def draw_slider(self):
        cv, w, h = self.slider, self.SL_W, self.SL_H
        cv.delete("all")
        t, r = self.px(4), self.px(6)
        frac = (self.opac - self.OP_MIN) / (1 - self.OP_MIN)
        kx = r + frac * (w - 2 * r)
        cv.create_line(r, h / 2, w - r, h / 2, width=t, fill=TRACK, capstyle="round")
        cv.create_line(r, h / 2, kx, h / 2, width=t, fill=ACC, capstyle="round")
        cv.create_oval(kx - r, h / 2 - r, kx + r, h / 2 + r, fill=FG, outline=ACC, width=self.px(2))

    def slide_to(self, x_root, save=False):
        r = self.px(6)
        x = x_root - self.slider.winfo_rootx()
        frac = min(1, max(0, (x - r) / (self.SL_W - 2 * r)))
        self.set_opacity(round(self.OP_MIN + frac * (1 - self.OP_MIN), 2), save)

    def set_opacity(self, v, save=True):
        self.opac = v
        (self.back or self.root).attributes("-alpha", v)
        self.draw_slider()
        if save:
            UI["opacidad_fondo"] = v
            save_ui()

    @staticmethod
    def firma_filas():
        return [k for *_, rows in layout() for *_, k in rows]

    def revisar_filas(self):
        """Si cambió qué filas hay (p. ej. apareció la clave de NVIDIA), reabre el widget con las nuevas."""
        if self.firma_filas() != self._filas:
            subprocess.Popen([sys.executable, os.path.abspath(__file__)] + sys.argv[1:], cwd=BASE, creationflags=NO_WIN)
            self.root.destroy()
            return
        self.root.after(30000, self.revisar_filas)

    def toggle_theme(self):
        """Cambia día/noche y reinicia el widget (los colores se fijan al arrancar)."""
        UI["tema"] = "dia" if TEMA == "noche" else "noche"
        save_ui()
        subprocess.Popen([sys.executable, os.path.abspath(__file__)] + sys.argv[1:], cwd=BASE, creationflags=NO_WIN)
        self.root.destroy()

    def show_section(self, sid):
        sec = self.sections[sid]
        if sid in self.collapsed:
            sec["body"].pack_forget()
            sec["chev"].config(text="▸")
        else:
            sec["body"].pack(fill="x", pady=(self.px(2), 0))
            sec["chev"].config(text="▾")
            sec["summ"].config(text="")

    def toggle_section(self, sid):
        self.collapsed ^= {sid}
        self.show_section(sid)
        UI["colapsadas"] = sorted(self.collapsed)
        save_ui()
        self.root.after(50, self.keep_on_screen_once)

    def keep_on_screen(self):
        self.keep_on_screen_once()
        self.root.after(10000, self.keep_on_screen)

    def keep_on_screen_once(self):
        """Si el contenido creció y se sale de la pantalla, lo mete de nuevo."""
        r = self.root
        r.update_idletasks()
        x = min(r.winfo_x(), r.winfo_screenwidth() - r.winfo_reqwidth() - 8)
        y = min(r.winfo_y(), r.winfo_screenheight() - r.winfo_reqheight() - 48)
        r.geometry(f"+{max(0, x)}+{max(0, y)}")

    def toggle_compact(self):
        self.compact = not self.compact
        if self.compact:
            self.update_mini()
            self.frame.pack_forget()
            self.mini.pack()
        else:
            self.mini.pack_forget()
            self.frame.pack()
        self.menu.entryconfig(0, label="Expandir" if self.compact else "Minimizar")
        self.root.after(50, self.keep_on_screen_once)

    def update_mini(self):
        with lock:
            snap = dict(state)
        for key, v in self.mini_vals.items():
            s = snap.get(key)
            if not s:
                continue
            v.config(text=short_txt(key, s).replace("RAM ", ""), fg=s["col"])

    def refresh_remote(self):
        actualizar_ahora()

    def start_move(self, e):
        self._sliding = e.widget is self.slider  # arrastrar el control de opacidad no mueve la ventana
        if self._sliding:
            self.slide_to(e.x_root)
            return
        self._dx, self._dy = e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y()
        self._press = (e.x_root, e.y_root)

    def on_move(self, e):
        if getattr(self, "_sliding", False):
            self.slide_to(e.x_root)
            return
        self.root.geometry(f"+{e.x_root - self._dx}+{e.y_root - self._dy}")

    def save_pos(self, e):
        if getattr(self, "_sliding", False):
            self._sliding = False
            self.slide_to(e.x_root, save=True)
            return
        px0, py0 = getattr(self, "_press", (e.x_root, e.y_root))
        moved = abs(e.x_root - px0) > 3 or abs(e.y_root - py0) > 3
        if not moved and e.widget is self.btn_tema:
            self.toggle_theme()
            return
        sid = self.head_of.get(str(e.widget))
        if not moved and sid:  # clic (sin arrastre) en el encabezado: colapsar/expandir sección
            self.toggle_section(sid)
            return
        json.dump([self.root.winfo_x(), self.root.winfo_y()], open(POS_FILE, "w"))

    def abrir_menu(self, e):
        """Menú contextual. Mientras está abierto, tick() no reafirma el primer plano: eso lo cerraba."""
        self._menu_hasta = time.time() + 30
        try:
            self.menu.tk_popup(e.x_root, e.y_root)
        finally:
            self.menu.grab_release()

    def on_double(self, e):
        if str(e.widget) not in self.head_of and e.widget not in (self.slider, self.btn_tema):  # doble clic en encabezado no minimiza
            self.toggle_compact()

    def tick(self):
        with lock:
            snap = dict(state)
        for key, (bar, val, sub) in self.rows.items():
            s = snap.get(key)
            if not s:
                continue
            val.config(text=s["txt"], fg=s["col"])
            self.draw_bar(bar, s["pct"], s["col"])
            if s["sub"]:
                sub.config(text=s["sub"])
                sub.grid()
            else:
                sub.grid_remove()
        for sid in self.collapsed:  # resumen en el encabezado de cada sección colapsada
            sec = self.sections[sid]
            parts = [(short_txt(k, snap[k]), snap[k]["col"]) for k in sec["keys"] if k in snap]
            worst = next((c for c in (BAD, WARN) if any(col == c for _, col in parts)), DIM)
            sec["summ"].config(text="  ·  ".join(t for t, _ in parts), fg=worst)
        if self.compact:
            self.update_mini()
        self.clock.config(text=datetime.now().strftime("%H:%M:%S"))
        menu_abierto = time.time() < getattr(self, "_menu_hasta", 0)
        if self.back and not menu_abierto:
            self.back.attributes("-topmost", True)
        # re-afirmar sobre ventanas nuevas (fondo y luego contenido)
        if not menu_abierto:
            self.root.attributes("-topmost", True)
            self.root.lift()
        self.sync_back()
        self.root.after(1000, self.tick)


# ---------------- Diagnóstico y configuración (para /monitor setup) ----------------
CLAVES_EDITABLES = {"vps_host": str, "colab_unidades_mes": float, "openrouter_alerta_usd": float, "intervalo_remoto_s": float,
                    "opencode_pago": bool}
COLAB_DIR = os.path.join(HOME, "tools", "colab-cli")


def _pip(paquete):
    """Comando para instalar un paquete en este mismo Python (en un entorno virtual, sin --user)."""
    en_venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix)
    return [sys.executable, "-m", "pip", "install", "--disable-pip-version-check"] + ([] if en_venv else ["--user"]) + [paquete]


def _filas_estado():
    """Lo último que midió el recolector, por clave (estado.json)."""
    try:
        d = json.load(open(ESTADO_FILE, encoding="utf-8"))
        return {f["clave"]: f for s in d["secciones"] for f in s["filas"]}
    except Exception:
        return {}


def diagnostico():
    """Cada fuente: ok (True / False / None = opcional sin configurar), qué pasa y cómo arreglarlo."""
    filas = _filas_estado()
    out = []

    def item(id_, grupo, nombre, ok, detalle, arreglo="", instalar=False):
        out.append({"id": id_, "grupo": grupo, "nombre": nombre, "ok": ok, "detalle": detalle,
                    "arreglo": arreglo, "instalar": instalar})

    def medido(clave):
        f = filas.get(clave)
        return f"{f['txt']}" + (f" · {f['sub']}" if f and f.get("sub") else "") if f else "sin medir todavía"

    # Base: Python y paquetes
    item("python", "Base", "Python", True, f"{sys.version.split()[0]} en {sys.executable}")
    item("psutil", "Base", "Paquete psutil", psutil is not None, "datos del PC" if psutil else "falta: sin él no hay datos",
         "" if psutil else " ".join(_pip("psutil")), psutil is None)
    item("Pillow", "Base", "Paquete Pillow", Image is not None, "iconos" if Image else "falta: sin él no hay ventana ni iconos",
         "" if Image else " ".join(_pip("Pillow")), Image is None)
    tk_arreglo = ("reinstala Python marcando «tcl/tk and IDLE»" if WIN else "brew install python-tk" if MAC
                  else "sudo apt install python3-tk")
    item("tkinter", "Base", "tkinter (ventana flotante)", tk is not None, "ventana flotante" if tk else "falta: solo funciona el panel",
         "" if tk else tk_arreglo)
    if Image is not None:
        f = emoji_font()
        item("emoji", "Base", "Fuente de emoji", f is not None, "iconos del sistema" if f else "falta: los iconos salen como puntos",
             "" if f else ("sudo apt install fonts-noto-color-emoji" if not WIN and not MAC else ""))
    # PC
    t = filas.get("cput", {}).get("txt", "n/d")
    item("cput", "PC", "Temperatura de la CPU", None if t == "n/d" else True, medido("cput"),
         "instala LibreHardwareMonitor y activa Opciones › Remote Web Server (puerto 8085)" if WIN and t == "n/d" else "")
    nv = shutil.which("nvidia-smi")
    item("gpu", "PC", "GPU NVIDIA", True if nv else None, medido("gput") if nv else "sin nvidia-smi (solo tarjetas NVIDIA)")
    # Cuotas de IA
    for suf, carpeta, nombre in cuentas("claude"):
        cred = os.path.exists(os.path.join(carpeta, ".credentials.json"))
        txt = filas.get("claude5" + suf, {}).get("txt", "")
        item("claude" + suf, "IA", "Claude" + (f" · {nombre}" if nombre else ""), cred and txt not in ("error", "sin datos", "token vencido"),
             medido("claude5" + suf) if cred else f"sin sesión en {carpeta}",
             "" if cred else (f"en una terminal: CLAUDE_CONFIG_DIR={carpeta} claude" if suf else "abre `claude` en una terminal e inicia sesión"))
    for suf, carpeta, nombre in cuentas("codex"):
        hay = os.path.isdir(os.path.join(carpeta, "sessions"))
        item("codex" + suf, "IA", "Codex (ChatGPT)" + (f" · {nombre}" if nombre else ""), True if hay else (False if suf else None),
             medido("codex5" + suf) if hay else f"sin sesiones en {carpeta}",
             "" if hay else ("instala Codex CLI (npm i -g @openai/codex), inicia sesión y úsalo una vez"
                             + (f" con CODEX_HOME={carpeta}" if suf else "")))
    agy = shutil.which("agy")
    item("agy", "IA", "Gemini / Antigravity", True if agy else None, medido("gemini5") if agy else "Antigravity CLI no instalado",
         "" if agy else "instala Antigravity CLI (antigravity.google) e inicia sesión")
    cx = colab_exe()
    ctxt = filas.get("colab", {})
    sin_login = "inicia sesión" in ctxt.get("sub", "")
    item("colab", "IA", "Google Colab", (False if sin_login else True) if cx else None,
         medido("colab") if cx else "google-colab-cli no instalado",
         ("en una terminal: " + cx + " usage  (pega el código que te da Google)") if cx and sin_login
         else "" if cx else "botón Instalar: crea ~/tools/colab-cli e instala google-colab-cli", not cx)
    hay_key = bool(CFG.get("openrouter_api_key"))
    item("or", "IA", "OpenRouter", True if hay_key and filas.get("or", {}).get("txt") != "error" else (False if hay_key else None),
         medido("or") if hay_key else "sin clave",
         "" if hay_key else "pon tu clave en la opción del plugin «Clave de OpenRouter» (se guarda cifrada)")
    nv_key = bool(CFG.get("nvidia_api_key"))
    nv_txt = filas.get("nv", {}).get("txt", "")
    item("nvidia", "IA", "NVIDIA (build.nvidia.com)",
         (nv_txt not in ("clave rechazada", "0 modelos")) if nv_key else None,
         medido("nv") if nv_key else "sin clave",
         "" if nv_key and nv_txt != "clave rechazada" else
         "crea una clave en build.nvidia.com/settings/api-keys y guárdala en una terminal con: opencode auth login -p nvidia "
         "(o en la opción del plugin «Clave de NVIDIA»)")
    import multimedia
    riva = multimedia.python_voz() is not None
    item("riva", "IA", "Voz con NVIDIA (Magpie TTS)", True if riva else None,
         "herramienta hablar lista" + ("" if nv_key else " (falta la clave de NVIDIA)") if riva
         else "sin instalar (solo para la herramienta hablar)",
         "" if riva else f"botón Instalar: crea {multimedia.ENTORNO} e instala nvidia-riva-client", not riva)
    oc = shutil.which("opencode")
    item("opencode", "IA", "opencode (delegar a NVIDIA y otros)", True if oc else None,
         "instalado: elige su modelo abajo, en el reparto" if oc else "opencode no instalado",
         "" if oc else "instala opencode: npm i -g opencode-ai")
    # VPS
    host = CFG.get("vps_host", "")
    v = filas.get("vhealth", {}).get("txt", "")
    item("vps", "VPS", "Servidor (SSH)", None if not host else (v not in ("SIN CONEXIÓN", "sin ssh")),
         medido("vhealth") if host else "sin configurar",
         "escribe abajo el alias de tu ~/.ssh/config" if not host
         else "" if v != "SIN CONEXIÓN" else f"prueba en una terminal: ssh {host}  (debe entrar sin pedir contraseña)")
    return out


def instalar(id_):
    """Instala lo que el diagnóstico marca como instalable. Devuelve (ok, salida resumida)."""
    if id_ in ("psutil", "Pillow"):
        cmds = [_pip(id_)]
    elif id_ == "riva":
        import multimedia
        cmds = multimedia.comandos_instalar()
    elif id_ == "colab":
        py = os.path.join(COLAB_DIR, "Scripts" if WIN else "bin", "python.exe" if WIN else "python")
        cmds = ([] if os.path.exists(py) else [[sys.executable, "-m", "venv", COLAB_DIR]]) + \
               [[py, "-m", "pip", "install", "--disable-pip-version-check", "google-colab-cli"]]
    else:
        return False, f"no sé instalar «{id_}»"
    salida = []
    for c in cmds:
        r = subprocess.run(c, capture_output=True, text=True, timeout=600, creationflags=NO_WIN,
                           encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)
        salida.append((r.stdout + r.stderr).strip().splitlines()[-3:])
        if r.returncode != 0:
            return False, "\n".join(sum(salida, []))
    return True, "\n".join(sum(salida, []))


def _leer_cfg_archivo():
    try:
        return json.load(open(CFG_FILE, encoding="utf-8"))
    except Exception:
        return dict(CFG_DEFECTO)


def _guardar_cfg_archivo(d):
    tmp = CFG_FILE + ".tmp"
    json.dump(d, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    os.replace(tmp, CFG_FILE)


def config_set(clave, valor):
    tipo = CLAVES_EDITABLES.get(clave)
    if not tipo:
        return f"no se puede cambiar «{clave}» desde aquí"
    try:
        if tipo is bool:
            if valor.strip().lower() not in ("true", "false", "sí", "si", "no", "1", "0"):
                return f"«{valor}»: usa true o false"
            v = valor.strip().lower() in ("true", "sí", "si", "1")
        else:
            v = tipo(valor.strip()) if tipo is not str else valor.strip()
    except ValueError:
        return f"«{valor}» no es un número"
    if clave == "intervalo_remoto_s" and v < 15:
        return "el intervalo mínimo es 15 s"
    if tipo is float and v == int(v):
        v = int(v)
    d = _leer_cfg_archivo()
    d[clave] = v
    _guardar_cfg_archivo(d)
    return ""


def cuenta(accion, tipo, nombre, carpeta=""):
    if tipo not in ("claude", "codex"):
        return "tipo de cuenta: claude o codex"
    nombre = nombre.strip()
    if not nombre or len(nombre) > 20 or not re.fullmatch(r"[\w .-]+", nombre):
        return "nombre: hasta 20 letras, números, espacios, punto o guion"
    d = _leer_cfg_archivo()
    lista = [c for c in d.get(f"cuentas_{tipo}", []) if c.get("nombre") != nombre]
    if accion == "del" and len(lista) == len(d.get(f"cuentas_{tipo}", [])):
        return f"no hay una cuenta extra «{nombre}»"
    if accion == "add":
        if not carpeta.strip():
            return "falta la carpeta de la cuenta"
        lista.append({"nombre": nombre, "dir": carpeta.strip()})
    d[f"cuentas_{tipo}"] = lista
    _guardar_cfg_archivo(d)
    return ""


def _entorno_cuenta(carpeta):
    """Entorno para `claude` con otra cuenta: su carpeta y nada de la sesión de Claude Code que lanzó esto."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE_CODE_", "CLAUDECODE", "ANTHROPIC_"))}
    env["CLAUDE_CONFIG_DIR"] = carpeta
    return env


def sesion_claude(carpeta):
    """¿Hay una sesión de Claude iniciada en esa carpeta? Lo pregunta a `claude auth status` (también ve el Llavero
    de macOS); sin `claude`, mira si está su archivo de credenciales."""
    exe = shutil.which("claude")
    if exe:
        try:
            r = subprocess.run([exe, "auth", "status"], capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=30, creationflags=NO_WIN, env=_entorno_cuenta(carpeta))
            return bool(json.loads(r.stdout[r.stdout.index("{"):]).get("loggedIn"))
        except Exception:
            pass
    return os.path.exists(os.path.join(carpeta, ".credentials.json"))


def preparar_cuenta_claude(nombre):
    """/monitor cuenta <Nombre>: crea la carpeta de la cuenta y abre una terminal con `claude` apuntando a ella para
    que la persona inicie sesión. Si ya hay sesión, la vincula al momento."""
    nombre = nombre.strip()
    if not nombre or len(nombre) > 20 or not re.fullmatch(r"[\w-]+", nombre):
        return {"error": "nombre: una palabra de hasta 20 letras, números o guiones (ej.: Trabajo)"}
    carpeta = os.path.join(HOME, ".claude-" + nombre.lower())
    if os.path.normcase(carpeta) == os.path.normcase(cuentas("claude")[0][1]):
        return {"error": "esa es la carpeta de tu cuenta principal"}
    os.makedirs(carpeta, exist_ok=True)
    comando = (f"$env:CLAUDE_CONFIG_DIR = '{carpeta}'; claude" if WIN else f"CLAUDE_CONFIG_DIR='{carpeta}' claude")
    out = {"nombre": nombre, "carpeta": carpeta, "comando": comando, "abierta": False}
    if sesion_claude(carpeta):
        err = cuenta("add", "claude", nombre, carpeta)
        return {**out, "error": err} if err else {**out, "vinculada": True}
    if not shutil.which("claude"):
        return {**out, "error": "no encuentro `claude` en el PATH: instala Claude Code en la terminal primero"}
    aviso = (f"Cuenta {nombre} para el Monitor: sigue los pasos de Claude Code (tema y luego iniciar sesion) y entra "
             "con tu OTRA cuenta de Claude; si no te lo pide, escribe /login. Al terminar cierra esta ventana: "
             "el Monitor la vincula solo.")
    try:
        if WIN:
            script = f"Write-Host \"{aviso}\" -ForegroundColor Cyan; claude"
            subprocess.Popen(["powershell.exe", "-NoExit", "-NoProfile", "-Command", script],
                             creationflags=0x00000010, env=_entorno_cuenta(carpeta), cwd=HOME)  # CREATE_NEW_CONSOLE
            out["abierta"] = True
        elif MAC:
            linea = f"echo '{aviso}'; CLAUDE_CONFIG_DIR='{carpeta}' claude"
            r = subprocess.run(["osascript", "-e", f'tell application "Terminal" to do script "{linea}"', "-e",
                                'tell application "Terminal" to activate'], capture_output=True, timeout=15)
            out["abierta"] = r.returncode == 0
        else:
            for term in ("x-terminal-emulator", "gnome-terminal", "konsole", "xterm"):
                if shutil.which(term):
                    linea = f"echo '{aviso}'; claude; exec $SHELL"
                    args = ["--", "bash", "-c", linea] if term == "gnome-terminal" else ["-e", "bash", "-c", linea]
                    subprocess.Popen([term, *args], env=_entorno_cuenta(carpeta), start_new_session=True)
                    out["abierta"] = True
                    break
    except Exception as e:
        out["aviso_terminal"] = f"no pude abrir la terminal ({type(e).__name__})"
    return out


def esperar_cuenta_claude(nombre, carpeta):
    """La consulta que repite el mod mientras la persona inicia sesión: vincula la cuenta en cuanto hay sesión."""
    if not sesion_claude(carpeta):
        return {"vinculada": False}
    err = cuenta("add", "claude", nombre, carpeta)
    return {"vinculada": not err, "error": err or None}


# ---------------- Control desde el mod de Claude ----------------
# ---------- modelos disponibles y reparto de trabajo ----------
MODELOS_FILE = os.path.join(DATOS, "modelos.json")
# Precio por millón de tokens (entrada, salida). Los planes descuentan cupo en proporción al costo de los tokens,
# así que el precio sirve para comparar cuánto gasta cada modelo dentro de una misma cuenta.
PRECIOS = {  # Anthropic: tabla oficial de la API. Gemini: guías de terceros (dic-2026), no la página oficial.
    "claude-mythos-5-2": (8, 40), "claude-fable-5-2": (8, 40), "claude-mythos-5-1": (10, 50),
    "claude-fable-5-1": (10, 50), "claude-fable-5": (10, 50), "claude-opus-5-5": (4, 20), "claude-opus-5": (5, 25),
    "claude-opus-4-8": (5, 25), "claude-opus-4-7": (5, 25), "claude-opus-4-6": (5, 25), "claude-sonnet-5-5": (2, 10),
    "claude-sonnet-5": (2, 10), "claude-sonnet-4-6": (3, 15), "claude-haiku-5-5": (0.1, 0.5),
    "gemini-4-carbon": (4, 20), "gemini-4-neon": (3, 15), "gemini-4-hydrogen": (1.5, 7.5),
}
USOS = {  # para qué sirve cada familia (de la descripción de cada empresa)
    "orchestrator": "orquestador propio de Antigravity",
    "mythos": "lo más capaz: tareas largas y muy difíciles", "fable": "lo más capaz: tareas largas y muy difíciles",
    "opus": "orquestar, revisar, decisiones difíciles", "sonnet": "código y trabajo diario",
    "haiku": "tareas simples, leer y resumir mucho", "carbon": "el más capaz de Gemini 4",
    "neon": "equilibrado: código, investigación, redacción", "hydrogen": "rápido y barato",
}
REPARTO_DEFECTO = {"umbral_pct": 30, "orquestador": "claude-opus-5-5", "subagente": "claude-sonnet-5-5",
                   "codex": "", "gemini": "gemini-4-neon-medium", "agy_claude": "claude-sonnet-5-5-medium",
                   "claude": "claude-sonnet-5-5", "opencode": "",
                   "alcance": "", "proyectos": []}
# alcance de las reglas: "" sin elegir, todas, proyecto (solo las carpetas de «proyectos»), sesion o ninguna
ESFUERZOS = ("low", "medium", "high", "xhigh")


def _familia(mid):
    for f in USOS:
        if f in mid:
            return f
    return ""


def _precio(mid):
    base = re.sub(r"-(low|medium|high|xhigh)$", "", mid)
    return PRECIOS.get(base)


def nivel_consumo(mid, desc=""):
    """muy bajo / bajo / medio / alto / muy alto, comparado con Claude Sonnet 5.5 (2/10 $)."""
    p = _precio(mid)
    if p:
        r = p[1] / 10
        return "muy bajo" if r < 0.3 else "bajo" if r < 0.9 else "medio" if r < 1.6 else "alto" if r < 3 else "muy alto"
    d = (mid + " " + desc).lower()  # Codex no publica precios: se estima por su propia descripción
    if any(w in d for w in ("luna", "affordable", "easier", "simpler")):
        return "bajo"
    if any(w in d for w in ("astra", "complex", "professional")):
        return "alto"
    if any(w in d for w in ("sol", "terra", "everyday", "efficient", "balanced")):
        return "medio"
    return "sin dato"


def _version(mid):
    m = re.search(r"-(\d+)(?:-(\d+))?(?:-\d{8})?$", mid)
    return (int(m.group(1)), int(m.group(2) or 0)) if m else (0, 0)


def puede_orquestar(mid):
    """Opus 5.5 o superior, Fable/Mythos 5.2 o superior, y modelos principales de Antigravity."""
    f = _familia(mid)
    if f in ("orchestrator", "carbon", "neon"):
        return True
    return (f == "opus" and _version(mid) >= (5, 5)) or (f in ("fable", "mythos") and _version(mid) >= (5, 2))


def _modelos_claude():
    try:
        o = json.load(open(os.path.join(HOME, ".claude", ".credentials.json"), encoding="utf-8"))["claudeAiOauth"]
        rq = urllib.request.Request("https://api.anthropic.com/v1/models?limit=100", headers={
            "Authorization": "Bearer " + o["accessToken"], "anthropic-beta": "oauth-2025-04-20",
            "anthropic-version": "2023-06-01", "User-Agent": "monitor-widget"})
        with urllib.request.urlopen(rq, timeout=15) as r:
            datos = json.loads(r.read()).get("data", [])
        return [(m["id"], m.get("display_name") or m["id"], "") for m in datos], ""
    except Exception as e:
        return [], f"no se pudo leer la lista de Anthropic ({type(e).__name__})"


def _modelos_codex():
    exe = shutil.which("codex")
    if not exe:
        return [], "Codex no instalado"
    try:
        r = subprocess.run([exe, "debug", "models"], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=60, creationflags=NO_WIN)
        d = json.JSONDecoder().raw_decode(r.stdout[r.stdout.index('{"models"'):])[0]
        return [(m["slug"], m.get("display_name") or m["slug"], m.get("description", ""))
                for m in d["models"] if m.get("visibility") == "list"], ""
    except Exception as e:
        return [], f"no se pudo leer la lista de Codex ({type(e).__name__})"


def _modelos_agy():
    exe = shutil.which("agy")
    if not exe:
        return [], "Antigravity (agy) no instalado"
    try:
        r = subprocess.run([exe, "models"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=60, creationflags=NO_WIN)
        filas = [l.split("\t") for l in r.stdout.splitlines() if "\t" in l]
        return [(f[0].strip(), f[1].strip(), "") for f in filas], ""
    except Exception as e:
        return [], f"no se pudo leer la lista de Antigravity ({type(e).__name__})"


def _modelos_opencode():
    """Modelos que opencode puede usar (sus proveedores con sesión o clave), con su costo por millón de tokens.
    Los de NVIDIA: solo los que respondieron con tu clave."""
    exe = shutil.which("opencode")
    if not exe:
        return [], "opencode no instalado"
    try:
        import trabajos
        env = trabajos.entorno_opencode(dict(os.environ, MONITOR_NVIDIA_KEY=CFG.get("nvidia_api_key", "")),
                                        nvidia_modelos().get("extra_opencode"))
        r = subprocess.run([exe, "models"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=90, creationflags=NO_WIN, env=env, stdin=subprocess.DEVNULL)
        ids = [l.strip() for l in r.stdout.splitlines() if re.fullmatch(r"[\w.\-]+(?:/[\w.\-]+){1,2}", l.strip())]
        nv = set(nvidia_modelos().get("funcionan") or [])
        _, cat = _catalogo_opencode()
        out = []
        rapidos = nvidia_modelos().get("funcionan") or []  # ordenados del más rápido al más lento
        ids.sort(key=lambda m: (not m.startswith("nvidia/"), not m.startswith("opencode/"),
                                rapidos.index(m[7:]) if m[7:] in rapidos else 0, m))
        for mid in ids:
            prov, _, nombre = mid.partition("/")
            if prov == "nvidia" and nombre not in nv:
                continue
            info = (cat.get(prov) or {}).get("models", {}).get(nombre) or {}
            c = info.get("cost")
            # Gratis solo si el catálogo lo dice (costo 0) o es NVIDIA; sin dato de precio se trata como de pago
            precio = (float(c.get("input") or 0), float(c.get("output") or 0)) if isinstance(c, dict) else None
            gratis = prov == "nvidia" or precio == (0.0, 0.0)
            seg = (nvidia_modelos().get("segundos") or {}).get(nombre)
            uso = (f"gratis (NVIDIA, ~40 peticiones por minuto{f', respondió en {seg:g} s' if seg else ''})"
                   if prov == "nvidia" else "gratis") if gratis else \
                (f"{precio[0]:g}/{precio[1]:g} $ por M de tokens" if precio else "de pago, precio desconocido")
            out.append((mid, info.get("name") or nombre, uso, None if gratis else (precio or (0.0, 0.0))))
        return out, ""
    except Exception as e:
        return [], f"no se pudo leer la lista de opencode ({type(e).__name__})"


def nivel_opencode(precio):
    if precio is None:
        return "gratis"
    if precio == (0.0, 0.0):
        return "sin dato"
    r = precio[1] / 10
    return "muy bajo" if r < 0.3 else "bajo" if r < 0.9 else "medio" if r < 1.6 else "alto" if r < 3 else "muy alto"


def modelo_opencode(mid):
    """El modelo de opencode de la lista (o None): {id, nombre, consumo, precio, pago}."""
    return next((x for x in modelos().get("opencode") or [] if x["id"] == mid), None)


def modelos(refrescar=False):
    """Modelos a los que tiene acceso cada cuenta, con su consumo relativo. Se guarda 1 día en modelos.json."""
    try:
        cache = json.load(open(MODELOS_FILE, encoding="utf-8"))
        # al día: menos de 1 día, ya con opencode y posterior a la última prueba de los modelos de NVIDIA
        if (not refrescar and time.time() - cache.get("epoch", 0) < 86400 and "opencode" in cache
                and cache.get("epoch", 0) >= nvidia_modelos().get("epoch", 0)):
            return cache
    except Exception:
        pass
    out = {"epoch": time.time(), "avisos": []}
    for empresa, fn in (("claude", _modelos_claude), ("codex", _modelos_codex), ("agy", _modelos_agy)):
        lista, aviso = fn()
        if aviso:
            out["avisos"].append(aviso)
        out[empresa] = [{"id": i, "nombre": n, "consumo": nivel_consumo(i, d),
                         "precio": _precio(i), "uso": USOS.get(_familia(i), "") or d[:60],
                         "orquestador": empresa in ("claude", "agy") and puede_orquestar(i)} for i, n, d in lista]
    lista, aviso = _modelos_opencode()
    if aviso and shutil.which("opencode"):
        out["avisos"].append(aviso)
    out["opencode"] = [{"id": i, "nombre": n, "consumo": nivel_opencode(p), "precio": list(p) if p else None,
                        "uso": u, "pago": p is not None, "orquestador": False} for i, n, u, p in lista]
    if out["claude"] or out["codex"] or out["agy"] or out["opencode"]:
        json.dump(out, open(MODELOS_FILE, "w", encoding="utf-8"), ensure_ascii=False)
    return out


def cuentas_claude_delegables():
    """En Claude Code solo las cuentas extra; desde Antigravity también la cuenta principal (~/.claude) si tiene sesión."""
    todas = cuentas("claude")
    extra = todas[1:]
    if os.environ.get("MONITOR_HOST") == "antigravity" and todas:
        _, carpeta_p, _ = todas[0]
        if sesion_claude(carpeta_p):
            return [("", carpeta_p, "principal")] + extra
    return extra


def cuenta_delegar(ia, nombre):
    """Cuenta con la que corre un trabajo: (nombre, carpeta). Vacío = la principal.
    Codex y Claude tienen cuentas extra (en Antigravity también vale la principal de Claude); Antigravity usa la
    sesión abierta en agy."""
    import trabajos
    nombre = (nombre or "").strip()
    if ia == "opencode":  # sin cuentas: usa los proveedores que tenga opencode (y la clave de NVIDIA del plugin)
        return "", ""
    disp = cuentas_claude_delegables() if ia == "claude" else (cuentas(ia)[1:] if ia == "codex" else [])
    if ia == "claude":
        if nombre.lower() in ("", "principal"):
            for _, carpeta_p, n_p in disp:
                if n_p == "principal":
                    return "principal", carpeta_p
            if len(disp) == 1:  # una sola cuenta disponible: esa
                return disp[0][2], disp[0][1]
            raise trabajos.Error("di con qué cuenta de Claude: "
                                 + (", ".join(n for _, _, n in disp) or "no hay ninguna con sesión; inicia sesión en `claude` o añádela en Configurar"))
    elif nombre.lower() in ("", "principal"):
        return "", ""
    if ia not in ("codex", "claude"):
        raise trabajos.Error("Antigravity usa la cuenta con la que está abierta la sesión de agy: no se elige cuenta")
    for _, carpeta, n in disp:
        if n.lower() == nombre.lower():
            return n, carpeta
    nom = "Codex" if ia == "codex" else "Claude"
    raise trabajos.Error(f"no hay una cuenta de {nom} «{nombre}». Cuentas: "
                         + ", ".join((["principal"] if ia == "codex" else []) + [n for _, _, n in disp]))


def estimar_trabajo(ia, modelo, proyecto, archivos, encargo, cuenta_nom=""):
    """Antes de delegar: cuánto cupo gastará el trabajo en esa cuenta, si alcanza y, si no, qué parte cabe
    ahora y dónde cabría el resto."""
    import trabajos, cupo
    if ia not in trabajos.IAS:
        raise trabajos.Error("ia: " + trabajos.NOMBRES_IA)
    if ia == "opencode":
        return estimar_opencode(modelo, proyecto, archivos, encargo)
    proyecto = os.path.normpath(os.path.abspath(os.path.expanduser(proyecto or "")))
    if not os.path.isdir(proyecto):
        raise trabajos.Error(f"no existe la carpeta del proyecto: {proyecto}")
    archivos = [a.strip().replace("\\", "/") for a in archivos if a.strip()]
    if not archivos:
        raise trabajos.Error("di qué archivos o carpetas tocará el trabajo")
    try:
        cuotas = json.load(open(CUOTAS_FILE, encoding="utf-8")).get("cuotas", {})
    except Exception:
        cuotas = {}
    m, rep_, hist = modelos(), reparto(), trabajos.todos(DATOS)
    cache = os.path.join(DATOS, "cupo.json")

    def una(ia_, modelo_, nombre, carpeta, archivos_):
        modelo_ = (modelo_ or rep_.get(ia_) or "").strip()
        lista = m.get({"codex": "codex", "claude": "claude"}.get(ia_, "agy")) or []
        nivel = next((x["consumo"] for x in lista if x["id"] == modelo_), "medio")
        suf_est = "" if not nombre or nombre == "principal" else "@" + nombre
        e = cupo.estimar(cuotas, ia_, modelo_, nivel, suf_est,
                         carpeta or cuentas("codex")[0][1], cache, hist, proyecto, archivos_, encargo)
        return {"ia": ia_, "cuenta": nombre or ("principal" if ia_ == "codex" else "Antigravity"),
                "modelo": modelo_ or "el de Codex", **e}

    nombre, carpeta = cuenta_delegar(ia, cuenta_nom)
    est = una(ia, modelo, nombre, carpeta, archivos)
    if est.get("despues"):  # dónde cabría lo que no cabe aquí, con el modelo de /monitor setup
        otras = []
        if shutil.which("codex"):
            otras += [("codex", n, c) for _, c, n in cuentas("codex")]
        if shutil.which("agy"):
            otras += [("gemini", "", ""), ("agy_claude", "", "")]
        if shutil.which("claude"):
            otras += [("claude", n, c) for _, c, n in cuentas_claude_delegables()]
        est["el_resto_cabe_en"] = []
        for ia2, n2, c2 in otras:
            if (ia2, n2) == (ia, nombre):
                continue
            e2 = una(ia2, "", n2, c2, est["despues"])
            if e2.get("alcanza") == "sí":
                est["el_resto_cabe_en"].append({k: e2[k] for k in ("ia", "cuenta", "modelo", "estimado_pct")})
    return est


def modelo_opencode_elegido(modelo):
    """El modelo de opencode a usar: el pedido, el de /monitor setup o el primero gratis (NVIDIA primero)."""
    modelo = (modelo or reparto().get("opencode") or "").strip()
    if modelo:
        return modelo
    lista = modelos().get("opencode") or []
    gratis = [x["id"] for x in lista if not x["pago"]]
    return next((m for m in gratis if m.startswith("nvidia/")), gratis[0] if gratis else "")


def revisar_opencode(modelo):
    """Error (texto) si no se puede delegar a ese modelo de opencode; "" si se puede."""
    if not modelo:
        return "no hay modelos de opencode: instala opencode y pon tu clave de NVIDIA (o inicia sesión en opencode)"
    x = modelo_opencode(modelo)
    if not x:
        return f"opencode no tiene el modelo «{modelo}» (o con tu clave de NVIDIA no respondió). Mira opciones_delegar"
    if x["pago"] and not CFG.get("opencode_pago"):
        return (f"«{modelo}» cobra por uso ({x['uso']}) con tu clave de API, aparte de tus planes. Usa uno gratis, "
                "o actívalos en /monitor setup («Permitir modelos de pago en opencode»)")
    return ""


def estimar_opencode(modelo, proyecto, archivos, encargo):
    import cupo, trabajos
    modelo = modelo_opencode_elegido(modelo)
    err = revisar_opencode(modelo)
    if err:
        raise trabajos.Error(err)
    x = modelo_opencode(modelo)
    hist = [t for t in trabajos.todos(DATOS) if t.get("ia") == "opencode" and t.get("tokens")]
    u = cupo.unidades(proyecto, archivos, encargo)[0] if os.path.isdir(proyecto or "") else 0
    por_u = sorted(t["tokens"] / max(t.get("unidades") or 1, 1) for t in hist)
    tok = int(por_u[len(por_u) // 2] * max(u, 1)) if por_u else None
    est = {"ia": "opencode", "cuenta": "opencode", "modelo": modelo, "alcanza": "sí",
           "tokens_estimados": tok,
           "nota": ("sin tope de tokens" + (": NVIDIA limita a ~40 peticiones por minuto; si se corta, continúalo"
                                            if modelo.startswith("nvidia/") else "")) if not x["pago"]
           else f"cobra por uso: {x['uso']}"}
    if x["pago"] and tok:
        est["costo_estimado_usd"] = round(tok / 1e6 * (x["precio"][0] * 0.8 + x["precio"][1] * 0.2), 2)
    if not hist:
        est["nota"] += ". Aún no hay trabajos con opencode para estimar los tokens"
    return est


def opciones_delegar():
    """Para preguntar antes de delegar: por IA instalada, sus cuentas con el cupo que queda y sus modelos."""
    try:
        cuotas = json.load(open(CUOTAS_FILE, encoding="utf-8")).get("cuotas", {})
    except Exception:
        cuotas = {}

    def cupo(k5, k7):
        q5, q7 = (cuotas.get(k5) or {}).get("queda_pct"), (cuotas.get(k7) or {}).get("queda_pct")
        return {"queda_5h_pct": q5, "queda_semana_pct": q7}

    m, r = modelos(), reparto()

    def lista(xs):
        return [{"id": x["id"], "consumo": x["consumo"], "uso": x["uso"]} for x in xs]

    agy = m.get("agy") or []
    out = {}
    if shutil.which("codex"):
        out["codex"] = {"cuentas": [{"cuenta": n or "principal", **cupo("codex5" + s, "codex7" + s)}
                                    for s, _, n in cuentas("codex")],
                        "modelos": lista(m.get("codex") or []), "modelo_por_defecto": r.get("codex") or "el de Codex"}
    if shutil.which("agy"):
        out["gemini"] = {"cuentas": [{"cuenta": "Antigravity", **cupo("gemini5", "gemini7")}],
                         "modelos": lista([x for x in agy if x["id"].startswith("gemini")]),
                         "modelo_por_defecto": r.get("gemini")}
        out["agy_claude"] = {"cuentas": [{"cuenta": "Antigravity", **cupo("agy3p5", "agy3p7")}],
                             "modelos": lista([x for x in agy if x["id"].startswith("claude-")]),
                             "modelo_por_defecto": r.get("agy_claude")}
    disp_cl = cuentas_claude_delegables()
    if disp_cl and shutil.which("claude"):  # cuentas tuyas de Claude (en Antigravity incluye la principal si tiene sesión)
        out["claude"] = {"cuentas": [{"cuenta": n, **cupo("claude5" + s, "claude7" + s)} for s, _, n in disp_cl],
                         "modelos": lista(m.get("claude") or []), "modelo_por_defecto": r.get("claude")}
    oc = m.get("opencode") or []
    if shutil.which("opencode") and oc:  # sin cupo: los gratis no tienen tope; los de pago cobran por uso
        out["opencode"] = {
            "cuentas": [{"cuenta": "opencode", "cupo": "sin tope de tokens en los modelos gratis"
                         + (" (NVIDIA: ~40 peticiones por minuto)" if any(x["id"].startswith("nvidia/") for x in oc) else "")}],
            "modelos": [{"id": x["id"], "consumo": x["consumo"], "uso": x["uso"]} for x in oc
                        if not x["pago"] or CFG.get("opencode_pago")],
            "modelo_por_defecto": modelo_opencode_elegido(""),
            "nota": "solo lee y edita archivos en su copia (sin terminal ni web)"
                    + ("" if CFG.get("opencode_pago") else "; los modelos de pago están apagados en /monitor setup")}
    return out


def reparto():
    return {**REPARTO_DEFECTO, **(CFG.get("reparto") or {})}


def reparto_proyecto(accion, carpeta):
    """Añade o quita una carpeta de proyecto donde valen las reglas (alcance «proyecto»)."""
    carpeta = os.path.normpath(os.path.abspath(os.path.expanduser(carpeta.strip()))) if carpeta.strip() else ""
    if not carpeta:
        return "falta la carpeta del proyecto"
    d = _leer_cfg_archivo()
    r = {**REPARTO_DEFECTO, **(d.get("reparto") or {})}
    clave = os.path.normcase(carpeta)
    lista = [p for p in r.get("proyectos") or [] if os.path.normcase(p) != clave]
    if accion == "add":
        lista.append(carpeta)
    d["reparto"] = {**r, "proyectos": lista}
    _guardar_cfg_archivo(d)
    return ""


def reparto_set(clave, valor):
    if clave not in REPARTO_DEFECTO or clave == "proyectos":
        return f"no existe el ajuste de reparto «{clave}»"
    valor = valor.strip()
    if clave == "umbral_pct":
        try:
            valor = int(float(valor))
        except ValueError:
            return f"«{valor}» no es un número"
        if not 5 <= valor <= 90:
            return "el umbral va de 5 a 90 %"
    elif clave == "alcance":
        if valor not in ("", "todas", "proyecto", "sesion", "ninguna"):
            return "alcance: todas, proyecto, sesion o ninguna"
    elif valor and not re.fullmatch(r"\w[\w.\-]*(?:/\w[\w.\-]*){1,2}" if clave == "opencode" else r"[\w.\-]+", valor):
        return "nombre de modelo no válido" + (" (opencode: proveedor/modelo)" if clave == "opencode" else "")
    elif clave == "orquestador" and not puede_orquestar(valor):
        return "el orquestador debe ser Opus 5.5 o superior, Fable o Mythos"
    d = _leer_cfg_archivo()
    d["reparto"] = {**REPARTO_DEFECTO, **(d.get("reparto") or {}), clave: valor}
    _guardar_cfg_archivo(d)
    return ""


def procesos():
    """Procesos de este widget que corren ahora (cualquier copia de widget.pyw), sin contar este."""
    out = []
    for p in psutil.process_iter(["pid", "cmdline"]):
        try:
            cmd = p.info["cmdline"] or []
        except Exception:
            continue
        if p.info["pid"] == os.getpid() or "--ctl" in cmd:
            continue
        if any(os.path.basename(c) == "widget.pyw" for c in cmd) and "python" in os.path.basename(cmd[0]).lower():
            out.append({"pid": p.info["pid"], "solo_datos": "--solo-datos" in cmd})
    return out


def lanzar(solo_datos):
    """Arranca el widget desacoplado de quien lo llama: sigue vivo aunque se cierre Claude."""
    exe = sys.executable
    if WIN:  # pythonw: sin ventana de consola
        w = os.path.join(os.path.dirname(exe), "pythonw.exe")
        exe = w if os.path.exists(w) else exe
    args = [exe, os.path.abspath(__file__)] + (["--solo-datos"] if solo_datos else [])
    kw = dict(cwd=BASE, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if WIN:
        kw["creationflags"] = 0x00000008 | 0x00000200 | NO_WIN  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    subprocess.Popen(args, **kw)


def matar(pids):
    for pid in pids:
        try:
            psutil.Process(pid).kill()
        except Exception:
            pass


def ctl(accion, mantener_datos=False, args=()):
    """Devuelve el estado como JSON tras aplicar la acción."""
    args = list(args)
    info = {"plataforma": sys.platform, "python": sys.executable, "datos": DATOS, "config": CFG_FILE,
            "estado": ESTADO_FILE, "logos": os.path.join(BASE, "logos"), "faltan": FALTAN}
    if psutil is None:
        return {**info, "error": "falta el paquete psutil"}
    lista = procesos()
    ventanas = [p["pid"] for p in lista if not p["solo_datos"]]
    datos = [p["pid"] for p in lista if p["solo_datos"]]
    if accion == "ventana-on":
        if tk is None or Image is None:
            return {**info, "error": "faltan paquetes para la ventana: " + ", ".join(FALTAN)}
        matar(datos)  # la ventana ya recolecta: no consultar las cuotas dos veces
        if not ventanas:
            lanzar(False)
    elif accion == "ventana-off":
        matar(ventanas)
        if mantener_datos and not datos:
            lanzar(True)
    elif accion == "datos-on":
        if not lista:
            lanzar(True)
    elif accion == "parar":
        matar(ventanas + datos)
    elif accion == "reiniciar":  # aplicar opciones nuevas del plugin: relanzar con el mismo modo
        matar(ventanas + datos)
        time.sleep(0.5)
        if ventanas:
            lanzar(False)
        elif datos:
            lanzar(True)
    elif accion == "actualizar":
        open(BANDERA, "w").close()
        return {**info, "ok": True}
    elif accion == "iconos":
        exportar_iconos()
        return {**info, "ok": True, "iconos_dir": os.path.join(DATOS, "iconos")}
    elif accion == "diagnostico":
        return {**info, "diagnostico": diagnostico(), "valores": {k: CFG.get(k) for k in CLAVES_EDITABLES},
                "cuentas": {t: [{"nombre": n, "dir": c} for _, c, n in cuentas(t)[1:]] for t in ("claude", "codex")}}
    elif accion == "instalar":
        ok, salida = instalar(args[0] if args else "")
        return {**info, "ok": ok, "salida": salida}
    elif accion == "config-set":
        err = config_set(*(args + ["", ""])[:2])
        return {**info, "ok": not err, "error": err or None}
    elif accion == "cuenta-preparar":  # Nombre
        return {**info, "ok": True, **preparar_cuenta_claude((args + [""])[0])}
    elif accion == "cuenta-esperar":  # Nombre carpeta
        return {**info, "ok": True, **esperar_cuenta_claude(*(args + ["", ""])[:2])}
    elif accion in ("cuenta-add", "cuenta-del"):
        err = cuenta(accion[7:], *(args + ["", "", ""])[:3])
        return {**info, "ok": not err, "error": err or None}
    elif accion == "modelos":
        cargar_cfg()
        return {**info, "modelos": modelos("--refrescar" in sys.argv), "reparto": reparto()}
    elif accion == "reparto-set":
        err = reparto_set(*(args + ["", ""])[:2])
        return {**info, "ok": not err, "error": err or None}
    elif accion in ("reparto-proyecto-add", "reparto-proyecto-del"):
        err = reparto_proyecto(accion[-3:], (args + [""])[0])
        return {**info, "ok": not err, "error": err or None}
    elif accion == "estimar-cupo":  # ia modelo proyecto "a|b|carpeta/" encargo [cuenta]
        import trabajos
        ia, modelo, proyecto, archivos, encargo, cuenta_nom = (args + [""] * 6)[:6]
        cargar_cfg()
        try:
            return {**info, "ok": True, "estimacion": estimar_trabajo(ia, modelo, proyecto, archivos.split("|"),
                                                                        encargo, cuenta_nom)}
        except trabajos.Error as e:
            return {**info, "ok": False, "error": str(e)}
    elif accion == "opciones-delegar":
        cargar_cfg()
        return {**info, "ok": True, "opciones": opciones_delegar()}
    elif accion in ("voz", "voces", "transcribir"):  # voz: texto voz idioma salida | transcribir: archivo indicacion
        import multimedia
        cargar_cfg()
        clave = CFG.get("nvidia_api_key", "")
        try:
            if accion == "voces":
                return {**info, "ok": True, "voces": multimedia.voces(clave)}
            if accion == "voz":
                texto, voz, idioma, salida = (args + [""] * 4)[:4]
                return {**info, "ok": True, **multimedia.hablar(clave, texto, voz, idioma, salida,
                                                                os.path.join(DATOS, "multimedia"))}
            archivo, indicacion = (args + ["", ""])[:2]
            return {**info, "ok": True, **multimedia.transcribir(clave, archivo, indicacion)}
        except multimedia.Error as e:
            return {**info, "ok": False, "error": str(e)}
    elif accion.startswith("trabajo") or accion == "_guardian":
        import trabajos
        try:
            if accion == "_guardian":
                trabajos.guardian(DATOS, args[0])
                return {**info, "ok": True}
            if accion == "trabajo-delegar":  # ia modelo proyecto "a|b|carpeta/" encargo [cuenta]
                ia, modelo, proyecto, archivos, encargo, cuenta_nom = (args + [""] * 6)[:6]
                cargar_cfg()
                try:  # la estimación avisa, no frena: la persona ya eligió cuenta y modelo
                    est = estimar_trabajo(ia, modelo, proyecto, archivos.split("|"), encargo, cuenta_nom)
                except Exception:
                    est = None
                cuenta_nom, cuenta_dir = cuenta_delegar(ia, cuenta_nom)
                if ia == "opencode":
                    modelo = modelo_opencode_elegido(modelo)
                    if revisar_opencode(modelo):
                        raise trabajos.Error(revisar_opencode(modelo))
                extra = {"estimado_pct": est.get("estimado_pct"), "alcanza": est.get("alcanza")} if est else None
                t = trabajos.delegar(DATOS, ia, modelo, encargo, archivos.split("|"), proyecto, reparto(),
                                     cuenta_nom, cuenta_dir, extra)
                r = {**info, "ok": True, "trabajo": trabajos.resumen(t)}
                if est and est.get("alcanza") in ("no", "justo") and est.get("estimado_pct"):
                    r["aviso_cupo"] = (f"Puede que no alcance el cupo: se estima {est['estimado_pct']}, queda "
                                       f"{est['queda_pct']}. Si responde «usage limit», delega lo que falte a otra cuenta.")
                return r
            if accion == "trabajo-continuar":  # id ia modelo [cuenta]
                tid, ia, modelo, cuenta_nom = (args + [""] * 4)[:4]
                cargar_cfg()
                cuenta_nom, cuenta_dir = cuenta_delegar(ia, cuenta_nom)
                if ia == "opencode":
                    modelo = modelo_opencode_elegido(modelo)
                    if revisar_opencode(modelo):
                        raise trabajos.Error(revisar_opencode(modelo))
                t = trabajos.continuar(DATOS, tid, ia, modelo, reparto(), cuenta_nom, cuenta_dir)
                return {**info, "ok": True, "trabajo": trabajos.resumen(t)}
            if accion == "trabajos":
                return {**info, "ok": True, "trabajos": trabajos.estado(DATOS)}
            if accion == "trabajo":
                return {**info, "ok": True, "trabajo": trabajos.estado(DATOS, args[0] if args else "")}
            if accion == "trabajo-diff":
                return {**info, "ok": True, "diff": trabajos.diff(DATOS, args[0] if args else "")}
            if accion == "trabajo-aplicar":
                hechos, cupo_ = trabajos.aplicar(DATOS, args[0] if args else "", "forzar" in args[1:])
                return {**info, "ok": True, "aplicados": hechos, **cupo_}
            if accion == "trabajo-descartar":
                trabajos.descartar(DATOS, args[0] if args else "")
                return {**info, "ok": True}
            return {**info, "error": f"acción desconocida: {accion}"}
        except trabajos.Error as e:
            return {**info, "ok": False, "error": str(e)}
    elif accion != "status":
        return {**info, "error": f"acción desconocida: {accion}"}
    if accion != "status":
        time.sleep(1.5)
        lista = procesos()
    return {**info, "ventana": any(not p["solo_datos"] for p in lista),
            "recolector": bool(lista), "pids": [p["pid"] for p in lista]}


if __name__ == "__main__":
    if "--ctl" in sys.argv:
        i = sys.argv.index("--ctl")
        accion = sys.argv[i + 1] if len(sys.argv) > i + 1 else "status"
        resto = [a for a in sys.argv[i + 2:] if a not in ("--mantener-datos", "--refrescar")]
        print(json.dumps(ctl(accion, "--mantener-datos" in sys.argv, resto), ensure_ascii=False))
        sys.exit(0)
    if psutil is None:
        sys.exit("falta el paquete psutil: pip install psutil")
    threading.Thread(target=loop_estado, daemon=True).start()
    if "--solo-datos" in sys.argv:  # sin ventana: solo recoge datos para el panel de Claude
        threading.Thread(target=poll_local, daemon=True).start()
        threading.Thread(target=poll_remote, daemon=True).start()
        while True:
            time.sleep(3600)
    App().root.mainloop()
