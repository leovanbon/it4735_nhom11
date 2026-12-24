#include "wokwi-api.h"
#include <stdint.h>

static uart_dev_t uart;
static uint32_t ppm_attr;
static uint8_t request[9];
static uint8_t response[9];
static uint8_t length;

static uint8_t checksum(const uint8_t *frame) {
  uint8_t sum = 0;
  for (int i = 1; i < 8; i++) {
    sum += frame[i];
  }
  return (uint8_t)-sum;
}

static void receive_byte(void *user_data, uint8_t byte) {
  (void)user_data;
  if (length == 0 && byte != 0xff) {
    return;
  }
  request[length++] = byte;
  if (length < sizeof(request)) {
    return;
  }
  length = 0;
  // Only implement command 0x86, the UART CO2 read used by the demo.
  if (request[1] != 1 || request[2] != 0x86 || request[8] != checksum(request)) {
    return;
  }
  const uint32_t ppm = attr_read(ppm_attr);
  response[0] = 0xff;
  response[1] = 0x86;
  response[2] = ppm >> 8;
  response[3] = ppm & 0xff;
  response[8] = checksum(response);
  uart_write(uart, response, sizeof(response));
}

void chip_init(void) {
  ppm_attr = attr_init("ppm", 650);
  const uart_config_t config = {
    .rx = pin_init("RXD", INPUT),
    .tx = pin_init("TXD", INPUT_PULLUP),
    .baud_rate = 9600,
    .rx_data = receive_byte,
  };
  uart = uart_init(&config);
}
