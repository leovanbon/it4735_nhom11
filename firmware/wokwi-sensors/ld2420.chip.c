#include "wokwi-api.h"

static pin_t output;
static uint32_t presence_attr;

static void update_output(void *user_data) {
  (void)user_data;
  pin_write(output, attr_read(presence_attr) != 0);
}

void chip_init(void) {
  output = pin_init("OT2", OUTPUT_LOW);
  presence_attr = attr_init("presence", 0);
  timer_config_t config = { .callback = update_output };
  timer_start(timer_init(&config), 10000, true);
}
