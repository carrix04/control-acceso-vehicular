# Sistema IoT de Control de Acceso Vehicular mediante Visión Computacional

Proyecto integrador de **Internet de las Cosas** (TID-2505), TecNM / Instituto Tecnológico de Ciudad Guzmán.

**Autores:** Carlos Eduardo González Pérez (22290870) · Jairo Bernal Contreras (22290871)

## Arquitectura

```
HC-SR04 x2 ─► ESP32-S3 ◄── USB serial 115200 ──► MacBook (Python + EasyOCR) ── HTTPS ──► Firebase ◄── Panel web
Servo     ◄─┘                                      ▲
                                      iPhone (Cámara de Continuidad, USB)
```

## Conexiones

| Componente | Conexión |
|---|---|
| HC-SR04 entrada | TRIG → GPIO 1, ECHO → GPIO 2 (con divisor) |
| HC-SR04 salida | TRIG → GPIO 41, ECHO → GPIO 42 (con divisor) |
| Servo | Señal → GPIO 21, 5 V |
| Tierra | GND común |

Divisor de cada ECHO: `ECHO ── 1 kΩ ──┬── GPIO` y desde ese mismo punto `── 1 kΩ ── 1 kΩ ── GND` (≈ 3.33 V).

## 1. Firmware

1. Arduino IDE: instalar el paquete **esp32** y la biblioteca **ESP32Servo**.
2. Abrir `control_acceso_serial/control_acceso_serial.ino`, placa **ESP32S3 Dev Module**.
3. `Tools > USB CDC On Boot`:
   - **Enabled** si el cable va al puerto USB nativo (VID:PID `303A:1001`).
   - **Disabled** si va al puerto UART con chip puente (otro VID, p. ej. `1A86:....`).
4. Subir. Si falla con `No serial data received`: mantener `BOOT`, pulsar y soltar `RST`, soltar `BOOT` y subir. Después pulsar `RST`.
5. Cerrar el Monitor Serie antes de usar Python.

## 2. Python

```bash
source venv/bin/activate
pip install -r requirements.txt
cp -n config.ejemplo.json config.json   # editar URL, puerto y cámara
python leer_placa_usb.py --puertos
python leer_placa_usb.py --probar-serial
python leer_placa_usb.py --probar-camaras       # revisar camara_0.jpg, camara_1.jpg
python leer_placa_usb.py
```

Detener con `Ctrl+C` (cierra la pluma).

## Protocolo serial

| Dirección | Mensaje |
|---|---|
| ESP32 → PC | `S1:12.4,S2:999.0` cada ~200 ms (999.0 = sin eco) |
| PC → ESP32 | `ABRIR` / `CERRAR` |
| ESP32 → PC | `OK ABRIR` / `OK CERRAR` |

## Firebase

- `placas_autorizadas/{PLACA}` → nombre del propietario (usar datos ficticios).
- `accesos/{id}` → `{ fecha_hora, placa, propietario, estado }`.

Si Firebase no responde, se usa la última copia local de placas y el registro queda en el CSV (no se reenvía después).

## Limitaciones

- Reglas de Firebase abiertas y panel sin autenticación.
- La validación exige coincidencia exacta; solo tolera caracteres que el OCR confunde (O/D/Q/0, I/L/1, Z/2, S/5, B/8), así que placas que difieran solo en ellos se consideran iguales.

## Declaración de uso de IA generativa

[Completar: partes elaboradas con apoyo de IA generativa y revisadas por el equipo.]
