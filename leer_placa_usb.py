"""Control de acceso vehicular: ESP32-S3 por USB serial + camara del iPhone + EasyOCR + Firebase.

Uso:
  python leer_placa_usb.py --puertos          # lista los puertos serie
  python leer_placa_usb.py --probar-camaras   # guarda una foto por cada indice de camara
  python leer_placa_usb.py --probar-serial    # muestra sensores y mueve la pluma
  python leer_placa_usb.py                    # sistema completo
"""
import argparse
import csv
import json
import re
import sys
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path

import cv2
import serial
from serial.tools import list_ports

BASE = Path(__file__).resolve().parent
ARCHIVO_CONFIG = BASE / "config.json"
ARCHIVO_LOG = BASE / "bitacora_accesos.csv"
ARCHIVO_CACHE = BASE / "placas_cache.json"

CONFIG = {
    "firebase_url": "",
    "puerto": "",                  # vacio = detectar automaticamente
    "camara": 0,
    "zoom": 1.0,                   # 2.0 = recorte central x2
    "distancia_entrada_cm": 15.0,
    "distancia_salida_cm": 20.0,
    "lecturas_para_cerrar": 2,     # lecturas libres del Sensor 2 (~0.2 s cada una)
}

PATRON = re.compile(r"^S1:(\d+(?:\.\d+)?),S2:(\d+(?:\.\d+)?)$")


def cargar_config():
    if ARCHIVO_CONFIG.exists():
        CONFIG.update(json.loads(ARCHIVO_CONFIG.read_text(encoding="utf-8")))
    CONFIG["firebase_url"] = CONFIG["firebase_url"].rstrip("/")


# ---------------------------------------------------------------- estado en vivo (dashboard)
_pendiente = {}
_candado = threading.Lock()
_evento = threading.Event()
_publicando = False


def publicar(**campos):
    """Anota campos del estado en vivo; un hilo los sube a Firebase (/estado). None borra el campo."""
    if not _publicando:
        return
    with _candado:
        _pendiente.update(campos)
    _evento.set()


def _bucle_publicador():
    url = f"{CONFIG['firebase_url']}/estado.json"
    while True:
        _evento.wait(timeout=1.5)          # sin cambios, igual envia un latido
        _evento.clear()
        with _candado:
            datos = dict(_pendiente)
            _pendiente.clear()
        datos["ts"] = time.time()
        try:
            peticion = urllib.request.Request(url, data=json.dumps(datos).encode("utf-8"),
                                              headers={"Content-Type": "application/json"}, method="PATCH")
            urllib.request.urlopen(peticion, timeout=5).close()
        except Exception:
            pass                           # el dashboard es opcional; nunca detiene el acceso
        time.sleep(0.4)


def iniciar_publicador():
    global _publicando
    _publicando = True
    threading.Thread(target=_bucle_publicador, daemon=True).start()


def detener_publicador():
    publicar(fase="apagado", pluma="cerrada")
    time.sleep(1.2)


# ---------------------------------------------------------------- puerto serie
def detectar_puerto():
    candidatos = [p.device for p in list_ports.comports()
                  if "usbmodem" in p.device or "usbserial" in p.device
                  or "ttyACM" in p.device or "ttyUSB" in p.device]
    if len(candidatos) == 1:
        return candidatos[0]
    sys.exit(f"No pude elegir el puerto (encontrados: {candidatos}). "
             "Escribelo en config.json -> \"puerto\".")


class ESP32:
    """Lee el puerto en un hilo y conserva solo la lectura mas reciente."""

    def __init__(self, puerto):
        self.puerto = puerto
        self.ser = serial.Serial(puerto, 115200, timeout=0.5)
        self._lectura = None          # (numero, d1, d2, instante)
        self._n = 0
        self._vivo = True
        self._cond = threading.Condition()
        threading.Thread(target=self._leer, daemon=True).start()

    def _leer(self):
        while self._vivo:
            try:
                linea = self.ser.readline().decode("ascii", errors="ignore").strip()
            except (serial.SerialException, OSError, TypeError):
                if not self._vivo:
                    break
                print(" [Serial] Se perdio la conexion. Reintentando...")
                self._reconectar()
                continue
            m = PATRON.match(linea)
            if m:
                with self._cond:
                    self._n += 1
                    self._lectura = (self._n, float(m[1]), float(m[2]), time.monotonic())
                    self._cond.notify_all()
            elif linea.startswith(("OK", "ERROR")):
                print(f" [ESP32] {linea}")

    def _reconectar(self):
        try:
            self.ser.close()
        except Exception:
            pass
        while self._vivo:
            time.sleep(1)
            try:
                self.ser = serial.Serial(self.puerto, 115200, timeout=0.5)
                print(" [Serial] Reconectado.")
                return
            except (serial.SerialException, OSError):
                pass

    def siguiente(self, anterior=0, espera=1.0):
        """Devuelve (numero, d1, d2) de una lectura NUEVA, o None si no llega."""
        with self._cond:
            ok = self._cond.wait_for(
                lambda: self._lectura and self._lectura[0] > anterior
                and time.monotonic() - self._lectura[3] < 1.0, timeout=espera)
            return self._lectura[:3] if ok else None

    def enviar(self, comando):
        try:
            self.ser.write(f"{comando}\n".encode("ascii"))
            self.ser.flush()
            print(f" [Pluma] {comando}")
            if comando in ("ABRIR", "CERRAR"):
                publicar(pluma="abierta" if comando == "ABRIR" else "cerrada")
        except (serial.SerialException, OSError) as e:
            print(f" [Error] No se pudo enviar {comando}: {e}")

    def cerrar_puerto(self):
        self._vivo = False
        time.sleep(0.6)
        self.ser.close()


def esperar(esp, condicion, veces=1, aviso=None):
    """Bloquea hasta que condicion(d1, d2) se cumpla en 'veces' lecturas seguidas."""
    n, seguidas, ultimo_aviso = 0, 0, time.monotonic()
    while True:
        lectura = esp.siguiente(n)
        if lectura is None:               # sin datos NO cuenta como carril libre
            seguidas = 0
            print(" (sin datos del ESP32)")
            publicar(esp32=False)
            continue
        n, d1, d2 = lectura
        publicar(s1=d1, s2=d2, esp32=True)
        seguidas = seguidas + 1 if condicion(d1, d2) else 0
        if seguidas >= veces:
            return d1, d2
        if aviso and time.monotonic() - ultimo_aviso >= 3:
            print(f" ({aviso}... S1={d1} cm, S2={d2} cm)")
            ultimo_aviso = time.monotonic()


# ---------------------------------------------------------------- camara
def abrir_camara(indice):
    backend = cv2.CAP_AVFOUNDATION if sys.platform == "darwin" else cv2.CAP_ANY
    cam = cv2.VideoCapture(indice, backend)
    cam.set(cv2.CAP_PROP_FRAME_WIDTH, 1920)
    cam.set(cv2.CAP_PROP_FRAME_HEIGHT, 1080)
    return cam


def capturar(cam, segundos=0.8):
    """Lee durante 'segundos' (estabiliza y vacia el buffer) y devuelve el ultimo frame."""
    ultimo, fin = None, time.monotonic() + segundos
    while time.monotonic() < fin:
        ok, frame = cam.read()
        if ok:
            ultimo = frame
        else:
            time.sleep(0.05)
    return aplicar_zoom(ultimo)


def aplicar_zoom(frame):
    """Recorta el centro segun CONFIG['zoom'] y amplia a 1280 px de ancho o mas."""
    z = float(CONFIG["zoom"])
    if frame is None or z <= 1:
        return frame
    alto, ancho = frame.shape[:2]
    w, h = int(ancho / z), int(alto / z)
    x, y = (ancho - w) // 2, (alto - h) // 2
    recorte = frame[y:y + h, x:x + w]
    escala = max(1.0, 1280 / w)
    return cv2.resize(recorte, None, fx=escala, fy=escala, interpolation=cv2.INTER_CUBIC)


# ---------------------------------------------------------------- validacion
def normalizar(texto):
    return texto.translate(str.maketrans("OQDILZSB", "00011258"))


def limpiar(texto):
    return re.sub(r"[^A-Z0-9]", "", texto.upper())


def validar(textos, autorizadas):
    """Devuelve (estado, placa, propietario). Exige coincidencia exacta.

    Solo se toleran caracteres que el OCR confunde (O/0, I/1, S/5, B/8, Z/2...).
    La placa puede venir partida en varios fragmentos consecutivos.
    """
    partes = [p for p in map(limpiar, textos) if p]
    candidatos = {normalizar("".join(partes[i:j]))
                  for i in range(len(partes)) for j in range(i + 1, len(partes) + 1)}
    for placa_db, nombre in autorizadas.items():
        objetivo = limpiar(placa_db)
        if objetivo and normalizar(objetivo) in candidatos:
            return "CONCEDIDO", objetivo, nombre
    return "DENEGADO", "".join(partes) or "NO_LEGIBLE", "No registrado"


# ---------------------------------------------------------------- Firebase y bitacora
def obtener_autorizadas():
    """Firebase primero; si falla, usa la ultima copia local."""
    try:
        with urllib.request.urlopen(f"{CONFIG['firebase_url']}/placas_autorizadas.json", timeout=5) as r:
            datos = json.loads(r.read().decode("utf-8")) or {}
        ARCHIVO_CACHE.write_text(json.dumps(datos), encoding="utf-8")
        return datos
    except Exception as e:
        print(f" [Firebase] Sin acceso ({e}). Uso la copia local.")
        if ARCHIVO_CACHE.exists():
            return json.loads(ARCHIVO_CACHE.read_text(encoding="utf-8"))
        return {}


def registrar(placa, propietario, estado):
    ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    nuevo = not ARCHIVO_LOG.exists()
    with open(ARCHIVO_LOG, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if nuevo:
            w.writerow(["Fecha_Hora", "Placa", "Propietario", "Estado"])
        w.writerow([ahora, placa, propietario, estado])

    def subir():
        cuerpo = json.dumps({"fecha_hora": ahora, "placa": placa,
                             "propietario": propietario, "estado": estado}).encode("utf-8")
        peticion = urllib.request.Request(f"{CONFIG['firebase_url']}/accesos.json", data=cuerpo,
                                          headers={"Content-Type": "application/json"}, method="POST")
        try:
            urllib.request.urlopen(peticion, timeout=8).close()
        except Exception as e:
            print(f" [Firebase] No se subio el registro (queda en el CSV): {e}")

    threading.Thread(target=subir).start()


# ---------------------------------------------------------------- modos
def probar_camaras():
    for i in range(4):
        cam = abrir_camara(i)
        frame = capturar(cam, 2.0) if cam.isOpened() else None
        cam.release()
        if frame is not None:
            ruta = BASE / f"camara_{i}.jpg"
            cv2.imwrite(str(ruta), frame)
            print(f"Indice {i}: OK {frame.shape[1]}x{frame.shape[0]} -> {ruta.name}")
        else:
            print(f"Indice {i}: sin imagen")


def probar_serial(esp):
    def mostrar(segundos):
        n, fin = 0, time.monotonic() + segundos
        while time.monotonic() < fin:
            lectura = esp.siguiente(n)
            if lectura:
                n, d1, d2 = lectura
                print(f"S1={d1:6.1f} cm   S2={d2:6.1f} cm")
            else:
                print("(sin datos)")

    mostrar(3)
    esp.enviar("ABRIR")
    mostrar(3)
    esp.enviar("CERRAR")
    mostrar(2)


def sistema(esp):
    if not CONFIG["firebase_url"]:
        sys.exit("Falta firebase_url en config.json")
    import easyocr
    print("Cargando EasyOCR...")
    lector = easyocr.Reader(["en"], gpu=False)
    cam = abrir_camara(CONFIG["camara"])
    if capturar(cam, 2.0) is None:
        sys.exit("La camara no entrega imagen. Ejecuta --probar-camaras.")

    cerca = CONFIG["distancia_entrada_cm"]
    salida = CONFIG["distancia_salida_cm"]
    libre = max(cerca, salida) + 5
    autorizadas = obtener_autorizadas()
    ultima_sync = time.monotonic()
    iniciar_publicador()
    publicar(umbral1=cerca, umbral2=salida, fase="esperando", pluma="cerrada")
    esp.enviar("CERRAR")

    try:
        while True:
            print("\nCarril listo. Esperando vehiculo en el Sensor 1...")
            publicar(fase="esperando")
            d1, _ = esperar(esp, lambda a, b: 2.0 <= a <= cerca, veces=2)
            print(f">>> Vehiculo a {d1} cm. Capturando...")
            publicar(fase="capturando", resultado=None, placa=None, propietario=None, ocr=None)
            img = capturar(cam)
            if img is None:
                print("Error de camara; la pluma permanece cerrada.")
                cam.release()
                time.sleep(2)
                cam = abrir_camara(CONFIG["camara"])
                continue
            gris = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            cv2.imwrite(str(BASE / "ultima_captura.jpg"), img)
            cv2.imwrite(str(BASE / "ultima_procesada.jpg"), gris)

            publicar(fase="leyendo")
            textos = lector.readtext(gris, detail=0,
                                     allowlist="ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")

            if time.monotonic() - ultima_sync > 30 or not autorizadas:
                autorizadas = obtener_autorizadas()
                ultima_sync = time.monotonic()

            estado, placa, propietario = validar(textos, autorizadas)
            print(f"OCR: {textos}\nPlaca: {placa} | {propietario} | {estado}")
            registrar(placa, propietario, estado)
            publicar(resultado=estado, placa=placa, propietario=propietario, ocr=textos)

            if estado == "CONCEDIDO":
                esp.enviar("ABRIR")
                publicar(fase="abierta")
                esperar(esp, lambda a, b: 0.5 <= b <= salida, aviso="esperando paso por Sensor 2")
                publicar(fase="pasando")
                print("Paso detectado. Esperando que libere el Sensor 2...")
                esperar(esp, lambda a, b: b > salida + 5, veces=int(CONFIG["lecturas_para_cerrar"]),
                        aviso="vehiculo en Sensor 2")
                esp.enviar("CERRAR")

            publicar(fase="liberando")
            esperar(esp, lambda a, b: a > libre and b > libre, veces=3,
                    aviso="esperando carril libre")
    except KeyboardInterrupt:
        print("\nDeteniendo el sistema...")
    finally:
        esp.enviar("CERRAR")
        detener_publicador()
        cam.release()


def main():
    ap = argparse.ArgumentParser()
    grupo = ap.add_mutually_exclusive_group()
    grupo.add_argument("--puertos", action="store_true")
    grupo.add_argument("--probar-camaras", action="store_true")
    grupo.add_argument("--probar-serial", action="store_true")
    args = ap.parse_args()
    cargar_config()

    if args.puertos:
        for p in list_ports.comports():
            ids = f"VID:PID={p.vid:04X}:{p.pid:04X}" if p.vid else ""
            print(p.device, ids, p.description)
        return
    if args.probar_camaras:
        probar_camaras()
        return

    esp = ESP32(CONFIG["puerto"] or detectar_puerto())
    try:
        print(f"Puerto {esp.puerto}. Esperando al ESP32...")
        if esp.siguiente(0, espera=8) is None:
            sys.exit("El ESP32 no envia lecturas. Revisa el sketch, 'USB CDC On Boot' "
                     "y que el Monitor Serie de Arduino este cerrado.")
        probar_serial(esp) if args.probar_serial else sistema(esp)
    finally:
        esp.cerrar_puerto()


if __name__ == "__main__":
    main()
