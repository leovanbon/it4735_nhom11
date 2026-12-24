void setup() {
  Serial.begin(115200);
}

void loop() {
  Serial.println("ESP32 boot OK");
  delay(1000);
}
