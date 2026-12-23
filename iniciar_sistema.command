#!/bin/bash
# Doble clic para arrancar el control de acceso. Ctrl+C para detenerlo.
cd "$(dirname "$0")" || exit 1
PY="./venv/bin/python"

while true; do
  echo "Esperando el ESP32 por USB..."
  until ls /dev/cu.usbmodem* >/dev/null 2>&1; do sleep 2; done
  sleep 3   # da tiempo a que tambien aparezca la camara del iPhone

  if "$PY" -u leer_placa_usb.py; then
    break   # detenido con Ctrl+C
  fi
  echo
  echo "No se pudo arrancar. Revisa el iPhone y los cables. Reintento en 5 s (Ctrl+C para salir)."
  sleep 5
done
echo "Sistema detenido. Puedes cerrar esta ventana."
