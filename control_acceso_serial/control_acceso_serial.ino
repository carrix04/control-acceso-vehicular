// Control de acceso vehicular - ESP32-S3 por USB serial (sin camara ni Wi-Fi)
// Envia:  S1:<cm>,S2:<cm>   cada 200 ms   (999.0 = sin eco)
// Recibe: ABRIR | CERRAR    (terminados en salto de linea)
#include <ESP32Servo.h>

const int TRIG_ENTRADA = 1;
const int ECHO_ENTRADA = 2;
const int TRIG_SALIDA  = 41;
const int ECHO_SALIDA  = 42;
const int PIN_SERVO    = 21;

const unsigned long PERIODO_MS = 200;

Servo pluma;
String comando;
unsigned long ultimoEnvio = 0;

float medirCM(int trig, int echo) {
  digitalWrite(trig, LOW);
  delayMicroseconds(2);
  digitalWrite(trig, HIGH);
  delayMicroseconds(10);
  digitalWrite(trig, LOW);
  unsigned long us = pulseIn(echo, HIGH, 25000);
  if (us == 0) return 999.0;
  return us * 0.0343 / 2.0;
}

void ejecutar(String c) {
  c.trim();
  c.toUpperCase();
  if (c == "ABRIR")       { pluma.write(90); Serial.println("OK ABRIR"); }
  else if (c == "CERRAR") { pluma.write(0);  Serial.println("OK CERRAR"); }
  else if (c.length())    { Serial.println("ERROR comando desconocido"); }
}

void setup() {
  Serial.begin(115200);
  pinMode(TRIG_ENTRADA, OUTPUT);
  pinMode(ECHO_ENTRADA, INPUT);
  pinMode(TRIG_SALIDA, OUTPUT);
  pinMode(ECHO_SALIDA, INPUT);
  pluma.setPeriodHertz(50);
  pluma.attach(PIN_SERVO, 500, 2400);
  pluma.write(0);                 // siempre inicia cerrada
}

void loop() {
  while (Serial.available()) {
    char ch = Serial.read();
    if (ch == '\n' || ch == '\r') { ejecutar(comando); comando = ""; }
    else if (comando.length() < 16) comando += ch;
  }
  if (millis() - ultimoEnvio >= PERIODO_MS) {
    ultimoEnvio = millis();
    float d1 = medirCM(TRIG_ENTRADA, ECHO_ENTRADA);
    delay(15);                    // evita que un sensor escuche el eco del otro
    float d2 = medirCM(TRIG_SALIDA, ECHO_SALIDA);
    Serial.printf("S1:%.1f,S2:%.1f\n", d1, d2);
  }
}
