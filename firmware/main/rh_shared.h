// RetroHub ESP32-Empfänger – gemeinsamer Zustand zwischen Bluetooth- und Netzwerk-Task
#pragma once

#include <stdbool.h>
#include <stdint.h>

#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#define RH_FW_MAJOR 1
#define RH_FW_MINOR 5
#define RH_FW_PATCH 0

#define RH_MAX_CTRL CONFIG_BLUEPAD32_MAX_DEVICES

// ------------------------------------------------------------------ UDP-Protokoll (siehe docs/PROTOKOLL.md)
#define RH_MAGIC0 'R'
#define RH_MAGIC1 'H'
#define RH_PROTO_VERSION 1

enum {
    RH_T_HELLO = 0x01,
    RH_T_STATE = 0x02,
    RH_T_INFO = 0x03,
    RH_T_HEARTBEAT = 0x04,
    RH_T_PONG = 0x05,
    RH_T_OTA_STATUS = 0x06,
    RH_T_KNOWN = 0x07,
    RH_T_ACK = 0x81,
    RH_T_RUMBLE = 0x82,
    RH_T_PLAYER = 0x83,
    RH_T_CMD = 0x84,
    RH_T_PING = 0x85,
    RH_T_OTA = 0x86,
    RH_T_FORGET_ONE = 0x87,
};

enum {
    RH_CMD_ALLOW_NEW = 1,
    RH_CMD_FORGET = 3,
    RH_CMD_DISCONNECT = 4,
    RH_CMD_REBOOT = 5,
};

#define RH_FLAG_PAIRING 0x01
#define RH_FLAG_LOCKED 0x02

typedef struct __attribute__((packed)) {
    uint8_t magic[2];
    uint8_t version;
    uint8_t type;
} rh_hdr_t;

typedef struct __attribute__((packed)) {
    rh_hdr_t h;
    uint8_t mac[6];
    uint8_t fw[3];
    uint8_t link;  // 0 = Ethernet, 1 = WLAN
    uint8_t max_ctrl;
    uint8_t flags;
    char name[24];
} rh_hello_t;  // 40 Bytes

typedef struct __attribute__((packed)) {
    rh_hdr_t h;
    uint16_t seq;
    uint8_t idx;
    uint8_t flags;  // bit0 = verbunden
    uint8_t dpad;
    uint8_t misc;
    uint16_t buttons;
    int16_t lx, ly, rx, ry;  // Bluepad32-Rohwerte -512..511
    uint16_t brake, throttle;  // 0..1023
} rh_state_t;  // 24 Bytes

typedef struct __attribute__((packed)) {
    rh_hdr_t h;
    uint8_t idx;
    uint8_t connected;
    uint8_t battery;
    uint8_t power;  // RH_POWER_*: lädt / voll / Akku (0 = unbekannt)
    uint16_t ctype;
    uint8_t bt_addr[6];
    char model[32];
} rh_info_t;  // 48 Bytes

typedef struct __attribute__((packed)) {
    rh_hdr_t h;
    uint8_t mac[6];
    uint32_t uptime_s;
    int8_t rssi;
    uint8_t link;
    uint8_t flags;
    uint8_t n_connected;
    uint32_t free_heap;
} rh_heartbeat_t;  // 22 Bytes

typedef struct __attribute__((packed)) {
    rh_hdr_t h;
    uint16_t port;
    uint8_t flags;
    uint8_t reserved;
} rh_ack_t;

typedef struct __attribute__((packed)) {
    rh_hdr_t h;
    uint8_t idx;
    uint8_t weak;
    uint8_t strong;
    uint8_t reserved;
    uint16_t duration_ms;
} rh_rumble_t;

typedef struct __attribute__((packed)) {
    rh_hdr_t h;
    uint8_t idx;
    uint8_t player;
    uint8_t r, g, b;
} rh_player_t;

typedef struct __attribute__((packed)) {
    rh_hdr_t h;
    uint8_t cmd;
    uint8_t arg;
} rh_cmd_t;

// Laufzeitmessung: Server schickt PING, ESP32 antwortet sofort mit PONG (gleicher Inhalt)
typedef struct __attribute__((packed)) {
    rh_hdr_t h;
    uint32_t token;
} rh_ping_t;

// Firmware-Update: Server -> ESP32 "hol dir die Firmware von http://<absender>:<port>/download/…"
typedef struct __attribute__((packed)) {
    rh_hdr_t h;
    uint16_t port;
    uint16_t reserved;
} rh_ota_t;

// Fortschritt ESP32 -> Server
enum { RH_OTA_IDLE = 0, RH_OTA_RUNNING = 1, RH_OTA_DONE = 2, RH_OTA_FAILED = 3 };
typedef struct __attribute__((packed)) {
    rh_hdr_t h;
    uint8_t state;
    uint8_t percent;
    uint16_t http_status;
    int32_t error;  // 0 oder esp_err_t; -1 Verbindung, -2 HTTP, -3 unvollständig
} rh_ota_status_t;

// Gekoppelte Controller ESP32 -> Server (ab Firmware 1.4): bei Änderung und nach dem Anmelden
#define RH_KNOWN_MAX 16
typedef struct __attribute__((packed)) {
    rh_hdr_t h;
    uint8_t count;
    uint8_t reserved;
    uint16_t pairing_left_s;  // verbleibende Sekunden im Kopplungsfenster, 0 = geschlossen
    uint8_t addr[RH_KNOWN_MAX][6];
} rh_known_t;  // 104 Bytes

// Einen einzelnen Controller entkoppeln Server -> ESP32 (ab Firmware 1.4)
typedef struct __attribute__((packed)) {
    rh_hdr_t h;
    uint8_t addr[6];
    uint16_t reserved;
} rh_forget_one_t;  // 12 Bytes

_Static_assert(sizeof(rh_hello_t) == 40, "HELLO-Größe");
_Static_assert(sizeof(rh_state_t) == 24, "STATE-Größe");
_Static_assert(sizeof(rh_info_t) == 48, "INFO-Größe");
_Static_assert(sizeof(rh_heartbeat_t) == 22, "HEARTBEAT-Größe");
_Static_assert(sizeof(rh_ping_t) == 8, "PING-Größe");
_Static_assert(sizeof(rh_ota_t) == 8, "OTA-Größe");
_Static_assert(sizeof(rh_ota_status_t) == 12, "OTA-STATUS-Größe");
_Static_assert(sizeof(rh_known_t) == 104, "KNOWN-Größe");
_Static_assert(sizeof(rh_forget_one_t) == 12, "FORGET-ONE-Größe");

// ------------------------------------------------------------------ Controller-Zustand
typedef struct {
    bool connected;
    bool info_dirty;
    bool state_dirty;
    uint8_t dpad;
    uint8_t misc;
    uint16_t buttons;
    int16_t lx, ly, rx, ry;
    uint16_t brake, throttle;
    uint8_t battery;
    uint8_t power;
    uint16_t ctype;
    uint8_t bt_addr[6];
    char model[32];
} rh_ctrl_t;

// Stromversorgung des Controllers (nur PlayStation- und Switch-Controller melden das)
#define RH_POWER_UNKNOWN 0
#define RH_POWER_BATTERY 1   // läuft auf Akku
#define RH_POWER_CHARGING 2  // Kabel dran, lädt
#define RH_POWER_FULL 3      // Kabel dran, voll

extern rh_ctrl_t g_ctrl[RH_MAX_CTRL];
extern portMUX_TYPE g_ctrl_mux;
extern TaskHandle_t g_net_task;
extern volatile bool g_allow_new;
// Liste der gekoppelten Controller hat sich geändert -> Netzwerk-Task meldet sie dem Server
extern volatile bool g_known_dirty;
// Kopie der gekoppelten Controller (thread-sicher), Rückgabe: Anzahl
int rh_known_snapshot(uint8_t out[RH_KNOWN_MAX][6]);
// Restzeit des Kopplungsfensters in Sekunden (0 = geschlossen)
uint16_t rh_pairing_left_s(void);

// Aufträge vom Netzwerk an den Bluetooth-Thread
typedef enum {
    RH_BT_RUMBLE,
    RH_BT_PLAYER,
    RH_BT_DISCONNECT,
    RH_BT_FORGET,
    RH_BT_ALLOW_NEW,
    RH_BT_FORGET_ONE,
} rh_bt_op_t;

typedef struct {
    rh_bt_op_t op;
    uint8_t idx;
    uint8_t a, b, c, d;
    uint16_t ms;
    uint8_t addr[6];
} rh_bt_cmd_t;

// Thread-sicher: aus dem Netzwerk-Task aufrufen
void rh_bt_post(const rh_bt_cmd_t* cmd);
// Bluepad32-Plattform
struct uni_platform* rh_get_platform(void);
// Netzwerk starten (eigener Task auf CPU1)
void rh_net_start(void);
// WLAN (nur in der WLAN-Variante): neue Zugangsdaten speichern und verbinden
bool rh_wifi_apply(const char* ssid, const char* pass);
bool rh_net_wait_ip(int timeout_ms);
bool rh_net_has_ip(void);
// Improv Serial: WLAN-Einrichtung direkt aus der Flash-Seite im Browser
void rh_improv_start(void);
// Weckt den Netzwerk-Task (aus dem BT-Thread)
static inline void rh_net_kick(void) {
    if (g_net_task)
        xTaskNotifyGive(g_net_task);
}

// ------------------------------------------------------------------ Firmware-Update übers Netzwerk
void rh_ota_start(uint32_t server_ip, uint16_t port);   // IP in Netzwerk-Byte-Reihenfolge
bool rh_ota_take_status(rh_ota_status_t* out);          // true, wenn sich der Stand geändert hat
void rh_ota_confirm(void);                               // neue Firmware läuft und erreicht den Server
bool rh_ota_pending_verify(void);
