// RetroHub ESP32-Empfänger – Firmware-Update übers Netzwerk.
//
// Der Server schickt per UDP "OTA" mit seinem HTTP-Port. Der ESP32 lädt dann
//   http://<server>:<port>/download/retrohub-esp32-<board>-app.bin
// in den freien Firmware-Platz, prüft das Abbild und startet neu. Kommt die neue Firmware nicht bis
// zur Verbindung mit dem Server, kehrt der Bootloader beim nächsten Neustart zur alten zurück.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>

#include "esp_log.h"
#include "esp_ota_ops.h"
#include "esp_system.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "lwip/sockets.h"

#include "rh_shared.h"

#if CONFIG_RH_NET_ETH_OLIMEX
#define RH_BOARD "olimex-poe"
#elif CONFIG_RH_NET_ETH_WT32
#define RH_BOARD "wt32-eth01"
#else
#define RH_BOARD "wifi"
#endif

static const char* TAG = "rh_ota";

static portMUX_TYPE s_mux = portMUX_INITIALIZER_UNLOCKED;
static rh_ota_status_t s_status;
static bool s_status_dirty;
static volatile bool s_busy;
static uint32_t s_ip;
static uint16_t s_port;

static void set_status(uint8_t state, uint8_t pct, uint16_t http, int32_t err) {
    taskENTER_CRITICAL(&s_mux);
    s_status.state = state;
    s_status.percent = pct;
    s_status.http_status = http;
    s_status.error = err;
    s_status_dirty = true;
    taskEXIT_CRITICAL(&s_mux);
}

bool rh_ota_take_status(rh_ota_status_t* out) {
    bool dirty;
    taskENTER_CRITICAL(&s_mux);
    dirty = s_status_dirty;
    if (dirty) {
        *out = s_status;
        s_status_dirty = false;
    }
    taskEXIT_CRITICAL(&s_mux);
    return dirty;
}

// Kopfzeilen lesen; liefert HTTP-Status und Inhaltslänge, übrige Bytes des Rumpfs landen in body
static int read_headers(int sock, char* buf, int cap, int* content_len, int* body_off, int* body_len) {
    int len = 0;
    *content_len = -1;
    while (len < cap - 1) {
        int n = recv(sock, buf + len, cap - 1 - len, 0);
        if (n <= 0)
            return -1;
        len += n;
        buf[len] = 0;
        char* end = strstr(buf, "\r\n\r\n");
        if (!end)
            continue;
        *body_off = (int)(end - buf) + 4;
        *body_len = len - *body_off;
        int status = 0;
        if (sscanf(buf, "HTTP/%*s %d", &status) != 1)
            return -1;
        for (char* line = strstr(buf, "\r\n"); line && line < end; line = strstr(line + 2, "\r\n")) {
            if (strncasecmp(line + 2, "Content-Length:", 15) == 0)
                *content_len = atoi(line + 2 + 15);
        }
        return status;
    }
    return -1;
}

static void ota_task(void* arg) {
    static char buf[4096];
    int32_t err = 0;
    uint16_t http = 0;
    uint8_t pct = 0;
    esp_ota_handle_t ota = 0;
    bool ota_open = false;
    int sock = -1;

    set_status(RH_OTA_RUNNING, 0, 0, 0);
    const esp_partition_t* target = esp_ota_get_next_update_partition(NULL);
    if (!target) {
        err = ESP_ERR_NOT_FOUND;
        goto fail;
    }

    sock = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    struct timeval tv = {.tv_sec = 15, .tv_usec = 0};
    setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    setsockopt(sock, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
    struct sockaddr_in addr = {.sin_family = AF_INET, .sin_port = htons(s_port), .sin_addr.s_addr = s_ip};
    if (connect(sock, (struct sockaddr*)&addr, sizeof(addr)) != 0) {
        err = -1;
        goto fail;
    }
    char ip[16];
    inet_ntoa_r(addr.sin_addr, ip, sizeof(ip));
    int req_len = snprintf(buf, sizeof(buf),
                           "GET /download/retrohub-esp32-" RH_BOARD "-app.bin HTTP/1.0\r\n"
                           "Host: %s:%u\r\nUser-Agent: RetroHub-ESP32\r\nConnection: close\r\n\r\n",
                           ip, s_port);
    if (send(sock, buf, req_len, 0) != req_len) {
        err = -1;
        goto fail;
    }
    int content_len, body_off, body_len;
    int status = read_headers(sock, buf, sizeof(buf), &content_len, &body_off, &body_len);
    if (status != 200 || content_len <= 0 || (uint32_t)content_len > target->size) {
        http = status > 0 ? (uint16_t)status : 0;
        err = -2;
        goto fail;
    }
    ESP_LOGI(TAG, "Lade Firmware von %s (%d Bytes) nach %s", ip, content_len, target->label);

    esp_err_t e = esp_ota_begin(target, OTA_WITH_SEQUENTIAL_WRITES, &ota);
    if (e != ESP_OK) {
        err = e;
        goto fail;
    }
    ota_open = true;
    int got = 0;
    if (body_len > 0) {
        e = esp_ota_write(ota, buf + body_off, body_len);
        if (e != ESP_OK) {
            err = e;
            goto fail;
        }
        got = body_len;
    }
    while (got < content_len) {
        int n = recv(sock, buf, sizeof(buf), 0);
        if (n <= 0)
            break;
        e = esp_ota_write(ota, buf, n);
        if (e != ESP_OK) {
            err = e;
            goto fail;
        }
        got += n;
        uint8_t now_pct = (uint8_t)((int64_t)got * 100 / content_len);
        if (now_pct >= pct + 5 || now_pct == 100) {
            pct = now_pct;
            set_status(RH_OTA_RUNNING, pct, 200, 0);
        }
    }
    close(sock);
    sock = -1;
    if (got != content_len) {
        err = -3;
        goto fail;
    }
    // prüft Prüfsumme und Abbild
    e = esp_ota_end(ota);
    ota_open = false;
    if (e == ESP_OK)
        e = esp_ota_set_boot_partition(target);
    if (e != ESP_OK) {
        err = e;
        goto fail;
    }
    ESP_LOGW(TAG, "Firmware geladen – Neustart");
    set_status(RH_OTA_DONE, 100, 200, 0);
    vTaskDelay(pdMS_TO_TICKS(1200));  // Netzwerk-Task meldet "fertig" an den Server
    esp_restart();

fail:
    ESP_LOGE(TAG, "Update fehlgeschlagen (%ld, HTTP %u)", (long)err, http);
    if (ota_open)
        esp_ota_abort(ota);
    if (sock >= 0)
        close(sock);
    set_status(RH_OTA_FAILED, pct, http, err);
    s_busy = false;
    vTaskDelete(NULL);
}

void rh_ota_start(uint32_t server_ip, uint16_t port) {
    if (s_busy)
        return;
    s_busy = true;
    s_ip = server_ip;
    s_port = port ? port : 8787;
    if (xTaskCreatePinnedToCore(ota_task, "rh_ota", 6144, NULL, 5, NULL, 1) != pdPASS) {
        s_busy = false;
        set_status(RH_OTA_FAILED, 0, 0, ESP_ERR_NO_MEM);
    }
}

bool rh_ota_pending_verify(void) {
    esp_ota_img_states_t st;
    const esp_partition_t* running = esp_ota_get_running_partition();
    return running && esp_ota_get_state_partition(running, &st) == ESP_OK && st == ESP_OTA_IMG_PENDING_VERIFY;
}

void rh_ota_confirm(void) {
    if (rh_ota_pending_verify()) {
        esp_ota_mark_app_valid_cancel_rollback();
        ESP_LOGW(TAG, "Neue Firmware bestätigt");
    }
}
