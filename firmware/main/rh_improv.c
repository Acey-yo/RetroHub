// RetroHub – Improv Serial (https://www.improv-wifi.com/serial/)
// Damit fragt die Flash-Seite (ESP Web Tools) nach dem Flashen direkt nach WLAN-Name und Passwort.
// Nur in der WLAN-Variante aktiv; liest dafür die serielle Schnittstelle UART0.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "sdkconfig.h"

#if CONFIG_RH_NET_WIFI

#include "driver/uart.h"
#include "driver/uart_vfs.h"
#include "esp_log.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#include "rh_shared.h"

static const char* TAG = "improv";

#define IMPROV_UART UART_NUM_0
#define IMPROV_VERSION 1

enum { T_STATE = 0x01, T_ERROR = 0x02, T_RPC = 0x03, T_RPC_RESULT = 0x04 };
enum { ST_READY = 0x02, ST_PROVISIONING = 0x03, ST_PROVISIONED = 0x04 };
enum { ERR_NONE = 0x00, ERR_INVALID = 0x01, ERR_UNKNOWN_CMD = 0x02, ERR_CONNECT = 0x03 };
enum { CMD_WIFI = 0x01, CMD_STATE = 0x02, CMD_INFO = 0x03, CMD_SCAN = 0x04 };

static void send_packet(uint8_t type, const uint8_t* data, uint8_t len) {
    // Der Browser liest zeilenweise: ein Paket muss am Zeilenanfang stehen, daher vorn '\n'.
    // uart_write_bytes schreibt den Puffer am Stück, Log-Ausgaben können ihn nicht zerteilen.
    uint8_t buf[12 + 255];
    uint8_t* p = buf + 1;
    buf[0] = '\n';
    memcpy(p, "IMPROV", 6);
    p[6] = IMPROV_VERSION;
    p[7] = type;
    p[8] = len;
    memcpy(p + 9, data, len);
    uint8_t sum = 0;
    for (int i = 0; i < 9 + len; i++)
        sum += p[i];
    p[9 + len] = sum;
    p[10 + len] = '\n';
    uart_write_bytes(IMPROV_UART, (const char*)buf, 12 + len);
}

static void send_state(uint8_t state) {
    send_packet(T_STATE, &state, 1);
}

static void send_error(uint8_t err) {
    send_packet(T_ERROR, &err, 1);
}

// RPC-Ergebnis: [Befehl, Länge, (Länge, Text)*]
static void send_result(uint8_t cmd, const char* const* strs, int n) {
    uint8_t data[250];
    int p = 2;
    for (int i = 0; i < n; i++) {
        size_t l = strlen(strs[i]);
        if (p + 1 + l > sizeof(data))
            break;
        data[p++] = (uint8_t)l;
        memcpy(data + p, strs[i], l);
        p += l;
    }
    data[0] = cmd;
    data[1] = (uint8_t)(p - 2);
    send_packet(T_RPC_RESULT, data, (uint8_t)p);
}

static void handle_rpc(const uint8_t* d, uint8_t len) {
    if (len < 2 || d[1] != len - 2) {
        send_error(ERR_INVALID);
        return;
    }
    const uint8_t cmd = d[0];
    const uint8_t* p = d + 2;
    const uint8_t plen = d[1];

    switch (cmd) {
        case CMD_WIFI: {
            if (plen < 2 || p[0] + 2 > plen || p[0] > 32) {
                send_error(ERR_INVALID);
                return;
            }
            char ssid[33] = {0}, pass[65] = {0};
            uint8_t sl = p[0];
            memcpy(ssid, p + 1, sl);
            uint8_t pl = p[1 + sl];
            if (pl > 64 || 2 + sl + pl > plen) {
                send_error(ERR_INVALID);
                return;
            }
            memcpy(pass, p + 2 + sl, pl);
            send_error(ERR_NONE);
            send_state(ST_PROVISIONING);
            rh_wifi_apply(ssid, pass);
            if (rh_net_wait_ip(20000)) {
                send_state(ST_PROVISIONED);
                send_result(CMD_WIFI, NULL, 0);
                ESP_LOGW(TAG, "WLAN eingerichtet: %s", ssid);
            } else {
                send_error(ERR_CONNECT);
                send_state(ST_READY);
                ESP_LOGW(TAG, "Verbindung mit \"%s\" fehlgeschlagen", ssid);
            }
            break;
        }
        case CMD_STATE:
            send_state(rh_net_has_ip() ? ST_PROVISIONED : ST_READY);
            if (rh_net_has_ip())
                send_result(CMD_STATE, NULL, 0);
            break;
        case CMD_INFO: {
            char ver[16];
            snprintf(ver, sizeof(ver), "%d.%d.%d", RH_FW_MAJOR, RH_FW_MINOR, RH_FW_PATCH);
            const char* info[] = {"RetroHub-Empfänger", ver, "ESP32", CONFIG_RH_DEVICE_NAME};
            send_result(CMD_INFO, info, 4);
            break;
        }
        case CMD_SCAN: {
            uint16_t n = 0;
            if (esp_wifi_scan_start(NULL, true) == ESP_OK && esp_wifi_scan_get_ap_num(&n) == ESP_OK) {
                if (n > 20)
                    n = 20;
                wifi_ap_record_t* recs = calloc(n ? n : 1, sizeof(*recs));
                if (recs && esp_wifi_scan_get_ap_records(&n, recs) == ESP_OK) {
                    for (int i = 0; i < n; i++) {
                        if (!recs[i].ssid[0])
                            continue;
                        char rssi[8];
                        snprintf(rssi, sizeof(rssi), "%d", recs[i].rssi);
                        const char* row[] = {(const char*)recs[i].ssid, rssi,
                                             recs[i].authmode == WIFI_AUTH_OPEN ? "NO" : "YES"};
                        send_result(CMD_SCAN, row, 3);
                    }
                }
                free(recs);
            }
            send_result(CMD_SCAN, NULL, 0);  // Ende der Liste
            break;
        }
        default:
            send_error(ERR_UNKNOWN_CMD);
    }
}

static void improv_task(void* arg) {
    (void)arg;
    uint8_t buf[300];
    int pos = 0;
    for (;;) {
        uint8_t c;
        if (uart_read_bytes(IMPROV_UART, &c, 1, portMAX_DELAY) != 1)
            continue;
        // Kopf "IMPROV" + Version suchen, dann Typ, Länge, Daten, Prüfsumme
        if (pos < 6) {
            if (c == (uint8_t)"IMPROV"[pos]) {
                buf[pos++] = c;
            } else {
                pos = (c == 'I') ? 1 : 0;
                if (pos)
                    buf[0] = c;
            }
            continue;
        }
        buf[pos++] = c;
        if (pos == 7 && c != IMPROV_VERSION) {
            pos = 0;
            continue;
        }
        if (pos >= 9) {
            uint8_t len = buf[8];
            if (pos == 9 + len + 1) {
                uint8_t sum = 0;
                for (int i = 0; i < 9 + len; i++)
                    sum += buf[i];
                if (sum == buf[9 + len] && buf[7] == T_RPC)
                    handle_rpc(buf + 9, len);
                else if (sum != buf[9 + len])
                    send_error(ERR_INVALID);
                pos = 0;
            }
        }
        if (pos >= (int)sizeof(buf))
            pos = 0;
    }
}

void rh_improv_start(void) {
    if (!uart_is_driver_installed(IMPROV_UART))
        uart_driver_install(IMPROV_UART, 512, 1024, 0, NULL, 0);
    // Log-Ausgaben ebenfalls über den Treiber schicken, damit sie Improv-Pakete nicht zerschneiden
    uart_vfs_dev_use_driver(IMPROV_UART);
    xTaskCreatePinnedToCore(improv_task, "improv", 4096, NULL, 5, NULL, 1);
    ESP_LOGW(TAG, "Improv Serial bereit (WLAN-Einrichtung über die Flash-Seite)");
}

#else

void rh_improv_start(void) {}

#endif
