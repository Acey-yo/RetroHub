idf_component_register(
    SRCS "main.c" "rh_platform.c" "rh_net.c" "rh_improv.c" "rh_ota.c"
    INCLUDE_DIRS "."
    REQUIRES bluepad32 btstack nvs_flash esp_netif esp_eth esp_wifi esp_event driver esp_timer app_update)
