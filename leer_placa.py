import urllib.request
import json
import numpy as np
import cv2
import easyocr
import re
import csv
import time
from datetime import datetime
import os
from difflib import SequenceMatcher

# ==========================================
# 1. CONFIGURACIÓN DE CÁMARA, SENSORES Y FIREBASE
# ==========================================
IP_CAMARA = "192.168.204.109"
URL_CAPTURA = f"http://{IP_CAMARA}/capture"
URL_SENSORES = f"http://{IP_CAMARA}/sensores"
URL_PLUMA = f"http://{IP_CAMARA}/pluma"
FIREBASE_URL = "https://estacionamiento-iot-ef761-default-rtdb.firebaseio.com"

DISTANCIA_DETECCION_CM = 15.0  # Distancia para detectar carrito (ajusta segun tu carril)

ARCHIVO_LOG = "bitacora_accesos.csv"
if not os.path.exists(ARCHIVO_LOG):
    with open(ARCHIVO_LOG, mode="w", newline="") as f:
        csv.writer(f).writerow(["Fecha_Hora", "Placa", "Propietario", "Estado"])

# ==========================================
# 2. FUNCIONES DE HARDWARE, PROCESAMIENTO Y RED
# ==========================================
def leer_sensores():
    try:
        req = urllib.request.urlopen(URL_SENSORES, timeout=2)
        datos = json.loads(req.read().decode("utf-8"))
        return float(datos.get("dist_entrada", 999.0)), float(datos.get("dist_salida", 999.0))
    except Exception:
        return 999.0, 999.0

def mover_pluma(accion):
    try:
        urllib.request.urlopen(f"{URL_PLUMA}?estado={accion}", timeout=4)
        print(f"  [Pluma]: {accion.upper()}")
    except Exception as e:
        print(f"  [Error al mover pluma ({accion})]: {e}")

def preparar_imagen(img):
    return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

def normalizar_caracteres(texto):
    mapa = str.maketrans({
        'O': '0', 'Q': '0', 'D': '0',
        'I': '1', 'L': '1',
        'Z': '2',
        'S': '5',
        'B': '8'
    })
    return texto.translate(mapa)

def similitud(a, b):
    return SequenceMatcher(None, a, b).ratio()

def capturar_con_reintentos(intentos=3):
    for i in range(1, intentos + 1):
        try:
            req = urllib.request.urlopen(URL_CAPTURA, timeout=6)
            arr = np.asarray(bytearray(req.read()), dtype=np.uint8)
            img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
            if img is not None:
                return img
        except Exception as e:
            print(f"  [Reintento camara {i}/{intentos}]: {e}")
            time.sleep(0.4)
    return None

# ==========================================
# 3. INICIALIZACIÓN DEL SISTEMA
# ==========================================
print("Cargando modelo EasyOCR...")
reader = easyocr.Reader(["en"], gpu=False)
mover_pluma("cerrar")
print("Sistema automatizado listo. Esperando vehiculos en Sensor 1...")

autorizadas_cache = {}
ultima_sync = 0
conteo_entrada = 0

# ==========================================
# 4. MÁQUINA DE ESTADOS AUTOMÁTICA
# ==========================================
while True:
    try:
        dist_entrada, _ = leer_sensores()

        # Filtro anti-ruido: ignora lecturas < 2.0 cm y exige 2 detecciones seguidas
        if 2.0 <= dist_entrada <= DISTANCIA_DETECCION_CM:
            conteo_entrada += 1
        else:
            conteo_entrada = 0

        # Paso 1: Detectar vehículo frente al Sensor 1 (Llegada)
        if conteo_entrada >= 2:
            conteo_entrada = 0
            print(f"\n>>> Vehiculo detectado a {dist_entrada} cm. Estabilizando...")
            time.sleep(0.8)

            # Paso 2: Capturar foto
            img = capturar_con_reintentos(intentos=3)
            if img is None:
                print("Error: No se pudo capturar imagen. Reintentando en el siguiente ciclo.")
                time.sleep(2)
                continue

            cv2.imwrite("ultima_captura.jpg", img)
            img_proc = preparar_imagen(img)
            cv2.imwrite("ultima_procesada.jpg", img_proc)

            # Paso 3: Leer placa con OCR
            resultados = reader.readtext(
                img_proc,
                detail=0,
                allowlist="ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
            )
            texto = "".join(resultados).upper()
            placa_limpia = re.sub(r"[^A-Z0-9]", "", texto)
            placa_norm = normalizar_caracteres(placa_limpia)

            estado = "DENEGADO"
            propietario = "No registrado"
            placa_final = placa_limpia if placa_limpia else "NO_LEGIBLE"

            # Paso 4: Validar en Firebase (caché de 30s)
            if time.time() - ultima_sync > 30 or not autorizadas_cache:
                resp_auth = urllib.request.urlopen(f"{FIREBASE_URL}/placas_autorizadas.json", timeout=8)
                autorizadas_cache = json.loads(resp_auth.read().decode("utf-8")) or {}
                ultima_sync = time.time()

            for placa_db, nombre in autorizadas_cache.items():
                placa_objetivo = placa_db.upper().strip()
                objetivo_norm = normalizar_caracteres(placa_objetivo)

                if (
                    placa_objetivo in placa_limpia
                    or objetivo_norm in placa_norm
                    or similitud(objetivo_norm, placa_norm) >= 0.72
                ):
                    estado = "CONCEDIDO"
                    propietario = nombre
                    placa_final = placa_objetivo
                    break

                largo = len(placa_objetivo)
                if len(placa_norm) >= largo:
                    for i in range(len(placa_norm) - largo + 1):
                        subcadena = placa_norm[i:i + largo]
                        if similitud(objetivo_norm, subcadena) >= 0.72:
                            estado = "CONCEDIDO"
                            propietario = nombre
                            placa_final = placa_objetivo
                            break
                if estado == "CONCEDIDO":
                    break

            ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            # Paso 5: Subir registro a Firebase y guardar en CSV
            datos_registro = json.dumps({
                "fecha_hora": ahora,
                "placa": placa_final,
                "propietario": propietario,
                "estado": estado
            }).encode("utf-8")

            peticion_post = urllib.request.Request(
                f"{FIREBASE_URL}/accesos.json",
                data=datos_registro,
                headers={"Content-Type": "application/json"},
                method="POST"
            )
            urllib.request.urlopen(peticion_post, timeout=8)

            with open(ARCHIVO_LOG, mode="a", newline="") as f:
                csv.writer(f).writerow([ahora, placa_final, propietario, estado])

            print(f"Lectura cruda: {resultados}")
            print(f"Placa limpia:  {placa_final} | Propietario: {propietario} | Estado: {estado}")

            # Paso 6: Control de pluma según resultado
            if estado == "CONCEDIDO":
                mover_pluma("abrir")
                time.sleep(0.5)  # Evita interferencia eléctrica del servo al subir
                print("Pluma abierta. Esperando hasta que el vehiculo pase por el Sensor 2...")

                ultimo_aviso = time.time()
                while True:
                    _, dist_salida = leer_sensores()
                    if 0.5 <= dist_salida <= 20.0:
                        print(f"  [Sensor 2]: Vehiculo detectado ({dist_salida} cm). Cerrando...")
                        break
                    if time.time() - ultimo_aviso >= 3.0:
                        print(f"  (Esperando Sensor 2... lectura actual: {dist_salida} cm)")
                        ultimo_aviso = time.time()
                    time.sleep(0.05)

                mover_pluma("cerrar")

                # Evita que vuelva a leer el mismo objeto si sigue frente al Sensor 1
                print("Esperando a que ambos sensores queden libres...")
                while True:
                    d_ent, d_sal = leer_sensores()
                    if d_ent > 20.0 and d_sal > 20.0:
                        break
                    time.sleep(0.25)

                mover_pluma("cerrar")

                # Evita que vuelva a leer el mismo objeto si sigue frente al Sensor 1
                print("Esperando a que ambos sensores queden libres...")
                while True:
                    d_ent, d_sal = leer_sensores()
                    if d_ent > (DISTANCIA_DETECCION_CM + 5) and d_sal > (DISTANCIA_DETECCION_CM + 5):
                        break
                    time.sleep(0.25)
            else:
                print("Acceso denegado. Esperando a que el vehiculo se retire del Sensor 1...")
                while True:
                    d_ent, _ = leer_sensores()
                    if d_ent > (DISTANCIA_DETECCION_CM + 5):
                        break
                    time.sleep(0.3)

            time.sleep(0.6)  # Pausa breve tras bajar la pluma para evitar ruido eléctrico del servo
            print("Carril libre. Listo para el siguiente vehiculo.")

        time.sleep(0.1)

    except KeyboardInterrupt:
        print("\nDeteniendo sistema y cerrando pluma...")
        mover_pluma("cerrar")
        break
    except Exception as e:
        print(f"Error en el ciclo: {e}")
        time.sleep(1)