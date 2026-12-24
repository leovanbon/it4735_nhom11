constexpr int BUTTON_PIN = 0;
constexpr int RELAY_PIN = 26;
constexpr int RELAY_ON = LOW;
constexpr int RELAY_OFF = (RELAY_ON == LOW) ? HIGH : LOW;

bool fanOn = false;
int lastReading = HIGH;
int stableButton = HIGH;
unsigned long changedAt = 0;

void setup() {
  pinMode(BUTTON_PIN, INPUT_PULLUP);
  pinMode(RELAY_PIN, OUTPUT);
  digitalWrite(RELAY_PIN, RELAY_OFF);
  Serial.begin(115200);
  Serial.println("Fan control ready (BOOT, GPIO26, active LOW)");
}

void loop() {
  const int reading = digitalRead(BUTTON_PIN);
  if (reading != lastReading) {
    lastReading = reading;
    changedAt = millis();
  }

  if (reading != stableButton && millis() - changedAt >= 30) {
    stableButton = reading;
    if (stableButton == LOW) {
      fanOn = !fanOn;
      digitalWrite(RELAY_PIN, fanOn ? RELAY_ON : RELAY_OFF);
      Serial.println(fanOn ? "Fan ON" : "Fan OFF");
    }
  }
}
