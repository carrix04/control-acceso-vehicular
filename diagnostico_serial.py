"""Reinicia el ESP32 por RTS (como al subir un sketch) y muestra todo lo que envie."""
import time
import serial
from leer_placa_usb import CONFIG, cargar_config, detectar_puerto

cargar_config()
puerto = CONFIG["puerto"] or detectar_puerto()
s = serial.Serial()
s.port, s.baudrate, s.timeout = puerto, 115200, 0.2
s.dtr = False          # GPIO0 libre: arranque normal
s.rts = False
s.open()
time.sleep(0.2)
s.reset_input_buffer()
s.rts = True           # reset activo
time.sleep(0.2)
s.rts = False          # suelta el reset
print(f"Reiniciado {puerto}. Escuchando 8 segundos...\n")

datos = b""
fin = time.time() + 8
while time.time() < fin:
    d = s.read(256)
    datos += d
    print(d.decode(errors="replace"), end="", flush=True)
s.close()
print(f"\n\nBytes recibidos: {len(datos)}")
