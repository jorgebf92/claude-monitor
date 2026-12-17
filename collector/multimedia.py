"""Voz y transcripción con modelos gratis de NVIDIA (build.nvidia.com), con la clave del usuario.

- hablar: texto -> WAV con Magpie TTS Multilingual por gRPC (paquete nvidia-riva-client).
  El paquete vive en su propio entorno (~/tools/riva-tts): trae protobuf y grpcio nuevos que
  romperían otros paquetes del Python del usuario. Este archivo se corre ahí con --tts / --voces.
- transcribir: audio o video -> texto con Nemotron 3 Nano Omni (chat con input_audio).
La clave nunca se escribe ni se devuelve: va por variable de entorno y los errores la tapan.
"""
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ENTORNO = os.path.join(os.path.expanduser("~"), "tools", "riva-tts")

MAGPIE_FUNCION = "877104f7-e885-42b9-8de8-f6e4c6303969"  # Magpie TTS Multilingual en NVCF
MAGPIE_HOST = "grpc.nvcf.nvidia.com:443"
OMNI = "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"
CHAT_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
HZ = 44100
LIMITE_MB = 20  # audio más grande que esto (ya en wav) no se manda en una petición


class Error(Exception):
    pass


def _tapar(texto, clave):
    return str(texto).replace(clave, "***") if clave else str(texto)


def python_voz():
    """El Python del entorno de voz, o None si no está instalado."""
    for c in (os.path.join(ENTORNO, "Scripts", "python.exe"), os.path.join(ENTORNO, "bin", "python")):
        if os.path.exists(c):
            return c
    return None


def comandos_instalar():
    """Crea ~/tools/riva-tts e instala ahí nvidia-riva-client (no toca el Python del usuario)."""
    py = python_voz() or os.path.join(ENTORNO, "Scripts" if os.name == "nt" else "bin",
                                      "python.exe" if os.name == "nt" else "python")
    return ([] if python_voz() else [[sys.executable, "-m", "venv", ENTORNO]]) + \
           [[py, "-m", "pip", "install", "--disable-pip-version-check", "nvidia-riva-client"]]


def _en_entorno(modo, clave, datos, timeout=120):
    py = python_voz()
    if not py:
        raise Error("falta el entorno de voz: abre /monitor setup y pulsa Instalar en «Voz con NVIDIA»")
    try:
        r = subprocess.run([py, "-I", os.path.abspath(__file__), modo], input=json.dumps(datos),
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                           env=dict(os.environ, MONITOR_NVIDIA_KEY=clave),
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise Error("NVIDIA tardó demasiado en responder")
    linea = (r.stdout.strip().splitlines() or [""])[-1]
    try:
        out = json.loads(linea)
    except ValueError:
        raise Error("el entorno de voz falló: " + _tapar(r.stderr.strip()[-300:], clave))
    if not out.get("ok"):
        raise Error(out.get("error") or "falló sin decir por qué")
    out.pop("ok", None)
    return out


def _riva(clave):
    import riva.client
    auth = riva.client.Auth(None, True, MAGPIE_HOST,
                            [["function-id", MAGPIE_FUNCION], ["authorization", "Bearer " + clave]])
    return riva.client, auth, riva.client.SpeechSynthesisService(auth)


def _voces_local(clave):
    riva, auth, tts = _riva(clave)
    try:
        cfg = tts.stub.GetRivaSynthesisConfig(riva.proto.riva_tts_pb2.RivaSynthesisConfigRequest(),
                                              metadata=auth.get_auth_metadata())
    except Exception as e:
        raise Error("NVIDIA no respondió la lista de voces: " + _tapar(e, clave)[:300])
    out = {}
    for m in cfg.model_config:
        for sub in m.parameters.get("subvoices", "").split(","):
            nombre = sub.split(":")[0]
            if "." not in nombre:
                continue
            lang, voz = nombre.split(".", 1)
            out.setdefault(lang[:2].lower() + lang[2:], []).append(voz)
    return out


def _tts_local(clave, texto, nombre, idioma, salida):
    riva, _auth, tts = _riva(clave)
    try:
        r = tts.synthesize(texto, voice_name=nombre, language_code=idioma, sample_rate_hz=HZ)
    except Exception as e:
        msg = _tapar(e, clave)
        if "voice" in msg.lower() or "not found" in msg.lower():
            try:
                disp = _voces_local(clave).get(idioma, [])
            except Error:
                disp = []
            raise Error(f"no existe la voz «{nombre.split('.', 2)[-1]}» en {idioma}."
                        + (" Voces: " + ", ".join(disp) if disp else ""))
        raise Error("Magpie TTS falló: " + msg[:400])
    import wave
    with wave.open(salida, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(HZ)
        w.writeframes(r.audio)
    return len(r.audio)


def voces(clave):
    """{"es-US": ["Isabela", "Isabela.Happy", ...], ...}"""
    if not clave:
        raise Error("falta la clave de NVIDIA: en una terminal, opencode auth login -p nvidia")
    return _en_entorno("--voces", clave, {})["voces"]


def hablar(clave, texto, voz="", idioma="", salida="", carpeta=""):
    if not clave:
        raise Error("falta la clave de NVIDIA: en una terminal, opencode auth login -p nvidia")
    texto = (texto or "").strip()
    if not texto:
        raise Error("di qué texto leer")
    idioma = (idioma or "es-US").strip()
    voz = (voz or "Diego").strip()
    nombre = voz if voz.lower().startswith("magpie-multilingual.") else f"Magpie-Multilingual.{idioma.upper()}.{voz}"
    if not salida:
        salida = os.path.join(carpeta, time.strftime("voz-%Y%m%d-%H%M%S.wav"))
    salida = os.path.abspath(os.path.expanduser(salida))
    os.makedirs(os.path.dirname(salida), exist_ok=True)
    t0 = time.time()
    n = _en_entorno("--tts", clave, {"texto": texto, "nombre": nombre, "idioma": idioma, "salida": salida})["bytes"]
    return {"archivo": salida, "voz": nombre, "idioma": idioma,
            "duracion_s": round(n / 2 / HZ, 2), "tardo_s": round(time.time() - t0, 2)}


def _a_wav(archivo):
    """Devuelve (bytes, formato) listos para mandar; convierte con ffmpeg lo que no sea wav/mp3."""
    ext = os.path.splitext(archivo)[1].lower()
    if ext in (".wav", ".mp3"):
        return open(archivo, "rb").read(), ext[1:]
    ff = shutil.which("ffmpeg")
    if not ff:
        raise Error(f"no sé leer {ext or 'ese archivo'} sin ffmpeg: instala ffmpeg o pasa un .wav o .mp3")
    tmp = os.path.join(tempfile.mkdtemp(prefix="monitor-"), "audio.wav")
    try:
        r = subprocess.run([ff, "-v", "error", "-y", "-i", archivo, "-vn", "-ac", "1", "-ar", "16000", tmp],
                           capture_output=True, text=True, timeout=90)
        if "does not contain any stream" in (r.stderr or ""):
            raise Error("el archivo no tiene audio")
        if r.returncode != 0 or not os.path.exists(tmp):
            raise Error("ffmpeg no pudo sacar el audio: " + (r.stderr or "")[-300:])
        return open(tmp, "rb").read(), "wav"
    finally:
        shutil.rmtree(os.path.dirname(tmp), ignore_errors=True)


def transcribir(clave, archivo, indicacion=""):
    if not clave:
        raise Error("falta la clave de NVIDIA: en una terminal, opencode auth login -p nvidia")
    archivo = os.path.abspath(os.path.expanduser(archivo or ""))
    if not os.path.isfile(archivo):
        raise Error(f"no existe el archivo: {archivo}")
    datos, fmt = _a_wav(archivo)
    if len(datos) > LIMITE_MB * 1024 * 1024:
        raise Error(f"el audio pesa {len(datos) // (1024 * 1024)} MB: córtalo en partes de menos de {LIMITE_MB} MB")
    pedido = ("Transcribe exactamente este audio, en su idioma original. Solo la transcripción."
              + (" " + indicacion.strip() if indicacion and indicacion.strip() else ""))
    # Sin razonamiento: con él a veces se enreda y gasta todos los tokens sin responder (1 de 3 pruebas);
    # sin él responde igual de bien en ~1 s (3 de 3).
    cuerpo = {"model": OMNI, "max_tokens": 4000, "chat_template_kwargs": {"enable_thinking": False}, "messages": [{"role": "user", "content": [
        {"type": "text", "text": pedido},
        {"type": "input_audio", "input_audio": {"data": base64.b64encode(datos).decode(), "format": fmt}}]}]}
    req = urllib.request.Request(CHAT_URL, json.dumps(cuerpo).encode(),
                                 {"Authorization": "Bearer " + clave, "Content-Type": "application/json"})
    t0 = time.time()
    try:
        r = json.loads(urllib.request.urlopen(req, timeout=500).read())
    except urllib.error.HTTPError as e:
        cuerpo_err = e.read()[:300].decode(errors="replace")
        raise Error(f"NVIDIA respondió {e.code}: " + _tapar(cuerpo_err, clave))
    except Exception as e:
        raise Error("no se pudo hablar con NVIDIA: " + _tapar(e, clave)[:300])
    eleccion = (r.get("choices") or [{}])[0]
    texto = ((eleccion.get("message") or {}).get("content") or "").strip()
    if not texto:
        raise Error("el modelo no devolvió texto (" + str(eleccion.get("finish_reason")) + "): prueba con un audio más corto")
    return {"archivo": archivo, "texto": texto, "modelo": OMNI, "tardo_s": round(time.time() - t0, 2)}


if __name__ == "__main__":  # dentro del entorno de voz: lo llama _en_entorno
    _clave = os.environ.get("MONITOR_NVIDIA_KEY", "")
    try:
        _d = json.loads(sys.stdin.read() or "{}")
        if sys.argv[1:] == ["--voces"]:
            print(json.dumps({"ok": True, "voces": _voces_local(_clave)}))
        elif sys.argv[1:] == ["--tts"]:
            print(json.dumps({"ok": True, "bytes": _tts_local(_clave, _d["texto"], _d["nombre"], _d["idioma"],
                                                              _d["salida"])}))
        else:
            print(json.dumps({"ok": False, "error": "modo desconocido"}))
    except Error as _e:
        print(json.dumps({"ok": False, "error": str(_e)}))
    except Exception as _e:
        print(json.dumps({"ok": False, "error": _tapar(f"{type(_e).__name__}: {_e}", _clave)[:400]}))
