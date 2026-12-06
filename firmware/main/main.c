// RetroHub ESP32-Bluetooth-Empfänger
//
// Controller (DualSense, DualShock 4, Xbox, Switch Pro, 8BitDo …) koppeln sich per Bluetooth
// mit diesem ESP32. Die Eingaben gehen per UDP an den RetroHub-Server, der daraus virtuelle
// Gamepads macht. Rumble und Spieler-LEDs kommen zurück.
#include <stdlib.h>

#include <btstack_port_esp32.h>
#include <btstack_run_loop.h>
#include <btstack_stdio_esp32.h>
#include <uni.h>

#include "nvs_flash.h"
#include "sdkconfig.h"

#include "rh_shared.h"

#ifndef CONFIG_BLUEPAD32_PLATFORM_CUSTOM
#error "CONFIG_BLUEPAD32_PLATFORM_CUSTOM muss gesetzt sein (sdkconfig.defaults)"
#endif

int app_main(void) {
    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        nvs_flash_erase();
        nvs_flash_init();
    }

    // Netzwerk zuerst (eigener Task auf CPU1)
    rh_net_start();

#if defined(CONFIG_ESP_CONSOLE_UART) && !defined(CONFIG_BLUEPAD32_USB_CONSOLE_ENABLE) && !CONFIG_RH_NET_WIFI
    // In der WLAN-Variante gehört die serielle Eingabe Improv (WLAN-Einrichtung)
    btstack_stdio_init();
#endif
    btstack_init();
    uni_platform_set_custom(rh_get_platform());
    uni_init(0, NULL);

    // kehrt nicht zurück
    btstack_run_loop_execute();
    return 0;
}
