#pragma once

#include <Arduino.h>

// Bench settings kept in the ESP32's NVS flash: they survive power cycles,
// resets and *RST, unlike the CONF:* state in RAM.
namespace settingsStore
{
  // The PD-TIA device id this Arduino is wired to; "" when none is stored.
  String pdtiaId();

  // Store the PD-TIA device id; false if the flash write failed. Writing the
  // id that is already stored does not touch the flash.
  bool setPdtiaId(const String &id);
}
