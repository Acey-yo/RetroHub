// RetroHub – Netzwerk: Ethernet/WLAN, Server-Suche per Broadcast, UDP-Versand der Controller-Daten
#include <string.h>

#include "driver/gpio.h"
#include "esp_attr.h"
#include "esp_eth.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_mac.h"
#include "esp_netif.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "freertos/task.h"
#include "lwip/sockets.h"
#include "nvs.h"

#include "rh_shared.h"

#ifndef ARG_UNUSED
#define ARG_UNUSED(x) (void)(x)
#endif

static const char* TAG = "rh_net";

#define BIT_GOT_IP BIT0
#define BIT_ETH_LINK BIT1

TaskHandle_t g_net_task;
static EventGroupHandle_t s_events;
static uint8_t s_mac[6];
static volatile uint8_t s_link = 0;  // 0 = Ethernet, 1 = WLAN
// überlebt esp_restart(): Neustartversuche, wenn das Kabel steckt, aber keine IP kommt
static RTC_NOINIT_ATTR uint32_t s_eth_retry_magic;
static RTC_NOINIT_ATTR uint32_t s_eth_retry;
static bool s_wifi_started;
static bool s_wifi_has_creds;
static esp_timer_handle_t s_reconnect_timer;

// ------------------------------------------------------------------ Ereignisse
static void on_event(void* arg, esp_event_base_t base, int32_t id, void* data) {
    ARG_UNUSED(arg);
    if (base == ETH_EVENT && id == ETHERNET_EVENT_CONNECTED) {
        esp_eth_handle_t eth = *(esp_eth_handle_t*)data;
        eth_speed_t speed = ETH_SPEED_10M;
        eth_duplex_t duplex = ETH_DUPLEX_HALF;
        esp_eth_ioctl(eth, ETH_CMD_G_SPEED, &speed);
        esp_eth_ioctl(eth, ETH_CMD_G_DUPLEX_MODE, &duplex);
        ESP_LOGI(TAG, "Ethernet-Link da (%s Mbit/s, %s), warte auf IP-Adresse (DHCP) …",
                 speed == ETH_SPEED_100M ? "100" : "10", duplex == ETH_DUPLEX_FULL ? "Vollduplex" : "Halbduplex");
        xEventGroupSetBits(s_events, BIT_ETH_LINK);
    } else if (base == ETH_EVENT && id == ETHERNET_EVENT_DISCONNECTED) {
        ESP_LOGW(TAG, "Ethernet-Link weg");
        xEventGroupClearBits(s_events, BIT_ETH_LINK | BIT_GOT_IP);
    } else if (base == WIFI_EVENT && id == WIFI_EVENT_STA_START) {
        if (s_wifi_has_creds)
            esp_wifi_connect();
    } else if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
        if (s_link == 1)
            xEventGroupClearBits(s_events, BIT_GOT_IP);
        // nicht im Event-Handler warten: Wiederverbinden per Timer
        if (s_wifi_has_creds && s_reconnect_timer && !esp_timer_is_active(s_reconnect_timer))
            esp_timer_start_once(s_reconnect_timer, 2000 * 1000);
    } else if (base == IP_EVENT && (id == IP_EVENT_ETH_GOT_IP || id == IP_EVENT_STA_GOT_IP)) {
        ip_event_got_ip_t* ev = data;
        s_link = (id == IP_EVENT_STA_GOT_IP) ? 1 : 0;
        ESP_LOGI(TAG, "IP-Adresse " IPSTR " (%s)", IP2STR(&ev->ip_info.ip), s_link ? "WLAN" : "Ethernet");
        xEventGroupSetBits(s_events, BIT_GOT_IP);
    }
}

// ------------------------------------------------------------------ Ethernet
#if CONFIG_RH_NET_ETH_OLIMEX || CONFIG_RH_NET_ETH_WT32
static void eth_start(void) {
    eth_mac_config_t mac_cfg = ETH_MAC_DEFAULT_CONFIG();
    eth_phy_config_t phy_cfg = ETH_PHY_DEFAULT_CONFIG();
    eth_esp32_emac_config_t emac = ETH_ESP32_EMAC_DEFAULT_CONFIG();
    emac.smi_gpio.mdc_num = 23;
    emac.smi_gpio.mdio_num = 18;
    phy_cfg.reset_gpio_num = -1;
    int power_pin;
#if CONFIG_RH_NET_ETH_OLIMEX
    // Olimex ESP32-POE: PHY-Adresse 0, Takt wird vom ESP32 an GPIO17 ausgegeben, PHY-Strom an GPIO12
    phy_cfg.phy_addr = 0;
    emac.clock_config.rmii.clock_mode = EMAC_CLK_OUT;
    emac.clock_config.rmii.clock_gpio = EMAC_CLK_OUT_180_GPIO;
    power_pin = 12;
#else
    // WT32-ETH01: PHY-Adresse 1, externer 50-MHz-Takt an GPIO0, Oszillator-Freigabe an GPIO16
    phy_cfg.phy_addr = 1;
    emac.clock_config.rmii.clock_mode = EMAC_CLK_EXT_IN;
    emac.clock_config.rmii.clock_gpio = EMAC_CLK_IN_GPIO;
    power_pin = 16;
#endif
    gpio_config_t io = {.pin_bit_mask = 1ULL << power_pin, .mode = GPIO_MODE_OUTPUT,
                        .pull_up_en = GPIO_PULLUP_DISABLE, .pull_down_en = GPIO_PULLDOWN_DISABLE};
#if CONFIG_RH_NET_ETH_OLIMEX
    // Reihenfolge ist wichtig (auf echter Hardware geprüft): Der LAN87xx darf erst Strom bekommen, wenn der
    // ESP32 den 50-MHz-Takt an GPIO17 liefert – sonst wird das Kabel erkannt, aber es fließen keine Daten.
    // esp_eth_mac_new_esp32() startet den Takt, danach den PHY einschalten.
    gpio_set_level(power_pin, 0);
    gpio_config(&io);
    gpio_set_level(power_pin, 0);
    esp_eth_mac_t* mac = esp_eth_mac_new_esp32(&emac, &mac_cfg);
    vTaskDelay(pdMS_TO_TICKS(50));
    gpio_set_level(power_pin, 1);
    vTaskDelay(pdMS_TO_TICKS(50));
#else
    // WT32-ETH01: der Pin schaltet den externen Oszillator – der Takt muss vor dem EMAC laufen
    gpio_config(&io);
    gpio_set_level(power_pin, 1);
    vTaskDelay(pdMS_TO_TICKS(20));
    esp_eth_mac_t* mac = esp_eth_mac_new_esp32(&emac, &mac_cfg);
#endif
    if (!mac) {
        ESP_LOGE(TAG, "Ethernet-MAC konnte nicht starten");
        return;
    }
    esp_eth_phy_t* phy = esp_eth_phy_new_lan87xx(&phy_cfg);
    esp_eth_config_t cfg = ETH_DEFAULT_CONFIG(mac, phy);
    esp_eth_handle_t eth = NULL;
    if (esp_eth_driver_install(&cfg, &eth) != ESP_OK) {
        ESP_LOGE(TAG, "Ethernet-Treiber konnte nicht starten – Board-Auswahl in menuconfig prüfen");
        return;
    }
    esp_netif_config_t ncfg = ESP_NETIF_DEFAULT_ETH();
    esp_netif_t* netif = esp_netif_new(&ncfg);
    esp_netif_attach(netif, esp_eth_new_netif_glue(eth));
    esp_netif_set_hostname(netif, "retrohub-bt");
    esp_eth_start(eth);
}
#endif

// ------------------------------------------------------------------ WLAN
// Zugangsdaten: zuerst NVS (per Flash-Seite/Improv gesetzt), sonst menuconfig
static bool wifi_load_creds(char* ssid, size_t ssid_len, char* pass, size_t pass_len) {
    nvs_handle_t h;
    bool ok = false;
    if (nvs_open("retrohub", NVS_READONLY, &h) == ESP_OK) {
        ok = nvs_get_str(h, "wifi_ssid", ssid, &ssid_len) == ESP_OK && ssid[0];
        if (ok && nvs_get_str(h, "wifi_pass", pass, &pass_len) != ESP_OK)
            pass[0] = 0;
        nvs_close(h);
    }
    if (!ok && strlen(CONFIG_RH_WIFI_SSID)) {
        strlcpy(ssid, CONFIG_RH_WIFI_SSID, ssid_len);
        strlcpy(pass, CONFIG_RH_WIFI_PASSWORD, pass_len);
        ok = true;
    }
    return ok;
}

static void wifi_set_config(const char* ssid, const char* pass) {
    wifi_config_t wc = {0};
    strlcpy((char*)wc.sta.ssid, ssid, sizeof(wc.sta.ssid));
    strlcpy((char*)wc.sta.password, pass, sizeof(wc.sta.password));
    wc.sta.threshold.authmode = strlen(pass) ? WIFI_AUTH_WPA2_PSK : WIFI_AUTH_OPEN;
    esp_wifi_set_config(WIFI_IF_STA, &wc);
}

static void reconnect_cb(void* arg) {
    ARG_UNUSED(arg);
    esp_wifi_connect();
}

// force = WLAN auch ohne Zugangsdaten starten (damit Improv scannen und einrichten kann)
static void wifi_start(bool force) {
    char ssid[33] = {0}, pass[65] = {0};
    s_wifi_has_creds = wifi_load_creds(ssid, sizeof(ssid), pass, sizeof(pass));
    if (s_wifi_started || (!s_wifi_has_creds && !force))
        return;
    s_wifi_started = true;
    esp_netif_t* netif = esp_netif_create_default_wifi_sta();
    esp_netif_set_hostname(netif, "retrohub-bt");
    wifi_init_config_t init = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&init));
    ESP_ERROR_CHECK(esp_wifi_set_storage(WIFI_STORAGE_RAM));
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    if (s_wifi_has_creds)
        wifi_set_config(ssid, pass);
    const esp_timer_create_args_t targs = {.callback = reconnect_cb, .name = "wifi_reconnect"};
    esp_timer_create(&targs, &s_reconnect_timer);
    ESP_ERROR_CHECK(esp_wifi_start());
    // Kein Modem-Sleep wäre am schnellsten – mit aktivem Bluetooth verlangt der ESP32 aber Modem-Sleep
    if (esp_wifi_set_ps(WIFI_PS_NONE) != ESP_OK)
        esp_wifi_set_ps(WIFI_PS_MIN_MODEM);
    if (s_wifi_has_creds)
        ESP_LOGI(TAG, "WLAN \"%s\" wird verbunden", ssid);
    else
        ESP_LOGW(TAG, "Noch kein WLAN eingerichtet – über die Flash-Seite (Improv) einrichten");
}

bool rh_wifi_apply(const char* ssid, const char* pass) {
    nvs_handle_t h;
    if (nvs_open("retrohub", NVS_READWRITE, &h) == ESP_OK) {
        nvs_set_str(h, "wifi_ssid", ssid);
        nvs_set_str(h, "wifi_pass", pass);
        nvs_commit(h);
        nvs_close(h);
    }
    if (!s_wifi_started)
        return false;
    s_wifi_has_creds = true;
    xEventGroupClearBits(s_events, BIT_GOT_IP);
    esp_wifi_disconnect();
    wifi_set_config(ssid, pass);
    ESP_LOGI(TAG, "Neues WLAN \"%s\" wird verbunden", ssid);
    return esp_wifi_connect() == ESP_OK;
}

bool rh_net_wait_ip(int timeout_ms) {
    return xEventGroupWaitBits(s_events, BIT_GOT_IP, pdFALSE, pdTRUE, pdMS_TO_TICKS(timeout_ms)) & BIT_GOT_IP;
}

bool rh_net_has_ip(void) {
    return s_events && (xEventGroupGetBits(s_events) & BIT_GOT_IP);
}

// ------------------------------------------------------------------ Hilfen
static void hdr(rh_hdr_t* h, uint8_t type) {
    h->magic[0] = RH_MAGIC0;
    h->magic[1] = RH_MAGIC1;
    h->version = RH_PROTO_VERSION;
    h->type = type;
}

static uint8_t flags_now(void) {
    return rh_pairing_left_s() ? RH_FLAG_PAIRING : RH_FLAG_LOCKED;
}

static int8_t wifi_rssi(void) {
    wifi_ap_record_t ap;
    if (s_link == 1 && esp_wifi_sta_get_ap_info(&ap) == ESP_OK)
        return ap.rssi;
    return 0;
}

static int64_t now_ms(void) {
    return esp_timer_get_time() / 1000;
}

// ------------------------------------------------------------------ Netzwerk-Task
static void net_task(void* arg) {
    ARG_UNUSED(arg);
#if !CONFIG_RH_NET_WIFI
    // Auf Ethernet warten, sonst (falls eingerichtet) WLAN als Rückfall
    EventBits_t b = xEventGroupWaitBits(s_events, BIT_GOT_IP, pdFALSE, pdTRUE,
                                        pdMS_TO_TICKS(CONFIG_RH_ETH_LINK_TIMEOUT_S * 1000));
    if (!(b & BIT_GOT_IP))
        wifi_start(false);
#endif
    int link_no_ip_s = 0;
    while (!(xEventGroupWaitBits(s_events, BIT_GOT_IP, pdFALSE, pdTRUE, pdMS_TO_TICKS(5000)) & BIT_GOT_IP)) {
        if (rh_ota_pending_verify() && esp_timer_get_time() / 1000 > 180000) {
            // frisch per Update eingespielt, aber kein Netz: Neustart → Bootloader nimmt die alte Firmware
            ESP_LOGE(TAG, "Neue Firmware kommt nicht ins Netz – zurück zur vorherigen");
            vTaskDelay(pdMS_TO_TICKS(200));
            esp_restart();
        }
        if (!(xEventGroupGetBits(s_events) & BIT_ETH_LINK)) {
            link_no_ip_s = 0;
            ESP_LOGW(TAG, "Noch keine Netzwerkverbindung – LAN-Kabel stecken (oder WLAN einrichten)");
            continue;
        }
        link_no_ip_s += 5;
        ESP_LOGW(TAG, "Kabel erkannt, aber seit %d s keine IP-Adresse", link_no_ip_s);
#if !CONFIG_RH_NET_WIFI
        if (link_no_ip_s >= 20 && s_eth_retry < 3 && !rh_ota_pending_verify()) {
            s_eth_retry++;
            ESP_LOGW(TAG, "Netzwerkchip wird neu gestartet (Versuch %u von 3)", (unsigned)s_eth_retry);
            vTaskDelay(pdMS_TO_TICKS(200));
            esp_restart();
        }
#endif
    }
    s_eth_retry = 0;

    int sock = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
    int yes = 1;
    setsockopt(sock, SOL_SOCKET, SO_BROADCAST, &yes, sizeof(yes));
    // niedrige Latenz bevorzugen (DSCP EF)
    int tos = 0xB8;
    setsockopt(sock, IPPROTO_IP, IP_TOS, &tos, sizeof(tos));
    struct sockaddr_in local = {.sin_family = AF_INET, .sin_port = 0, .sin_addr.s_addr = htonl(INADDR_ANY)};
    bind(sock, (struct sockaddr*)&local, sizeof(local));

    struct sockaddr_in server = {.sin_family = AF_INET, .sin_port = htons(CONFIG_RH_UDP_PORT)};
    bool server_known = false;
    if (strlen(CONFIG_RH_SERVER_IP)) {
        inet_aton(CONFIG_RH_SERVER_IP, &server.sin_addr);
        server_known = true;
    }
    struct sockaddr_in bcast = {.sin_family = AF_INET, .sin_port = htons(CONFIG_RH_UDP_PORT),
                                .sin_addr.s_addr = htonl(INADDR_BROADCAST)};

    int64_t last_ack = 0, last_hello = -10000, last_hb = 0, last_known = 0;
    int64_t last_sent[RH_MAX_CTRL] = {0};
    bool was_connected[RH_MAX_CTRL] = {0};
    uint16_t seq[RH_MAX_CTRL] = {0};
    bool acked = false;
    // Frisch per Netzwerk aktualisiert? Dann muss die neue Firmware den Server erreichen, sonst zurück
    bool verify_pending = rh_ota_pending_verify();

    ESP_LOGI(TAG, "Suche RetroHub-Server auf UDP-Port %d …", CONFIG_RH_UDP_PORT);

    for (;;) {
        // neue Controller-Daten wecken sofort (rh_net_kick), sonst alle 2 ms für Antworten des Servers
        ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(2));
        int64_t now = now_ms();

        // --- Anmelden / Server suchen
        if (!acked || now - last_ack > 5000) {
            if (acked) {
                ESP_LOGW(TAG, "Server antwortet nicht mehr – suche erneut");
                acked = false;
            }
            if (now - last_hello > 2000) {
                rh_hello_t h = {0};
                hdr(&h.h, RH_T_HELLO);
                memcpy(h.mac, s_mac, 6);
                h.fw[0] = RH_FW_MAJOR;
                h.fw[1] = RH_FW_MINOR;
                h.fw[2] = RH_FW_PATCH;
                h.link = s_link;
                h.max_ctrl = RH_MAX_CTRL;
                h.flags = flags_now();
                strlcpy(h.name, CONFIG_RH_DEVICE_NAME, sizeof(h.name));
                sendto(sock, &h, sizeof(h), 0, (struct sockaddr*)&bcast, sizeof(bcast));
                if (server_known)
                    sendto(sock, &h, sizeof(h), 0, (struct sockaddr*)&server, sizeof(server));
                last_hello = now;
                // Info aller verbundenen Controller beim nächsten Durchlauf erneut senden
                taskENTER_CRITICAL(&g_ctrl_mux);
                for (int i = 0; i < RH_MAX_CTRL; i++)
                    if (g_ctrl[i].connected)
                        g_ctrl[i].info_dirty = true;
                taskEXIT_CRITICAL(&g_ctrl_mux);
            }
        }

        // --- Herzschlag
        if (server_known && now - last_hb > 1000) {
            rh_heartbeat_t hb = {0};
            hdr(&hb.h, RH_T_HEARTBEAT);
            memcpy(hb.mac, s_mac, 6);
            hb.uptime_s = (uint32_t)(now / 1000);
            hb.rssi = wifi_rssi();
            hb.link = s_link;
            hb.flags = flags_now();
            for (int i = 0; i < RH_MAX_CTRL; i++)
                hb.n_connected += g_ctrl[i].connected;
            hb.free_heap = esp_get_free_heap_size();
            sendto(sock, &hb, sizeof(hb), 0, (struct sockaddr*)&server, sizeof(server));
            last_hb = now;
        }

        // --- Gekoppelte Controller: bei Änderung sofort, sonst alle 10 s (Server kann neu gestartet sein)
        if (server_known && acked && (g_known_dirty || now - last_known > 10000)) {
            g_known_dirty = false;
            rh_known_t kn = {0};
            hdr(&kn.h, RH_T_KNOWN);
            kn.count = (uint8_t)rh_known_snapshot(kn.addr);
            kn.pairing_left_s = rh_pairing_left_s();
            sendto(sock, &kn, sizeof(kn), 0, (struct sockaddr*)&server, sizeof(server));
            last_known = now;
        }

        // --- Controller-Daten
        if (server_known && acked) {
            for (int i = 0; i < RH_MAX_CTRL; i++) {
                rh_ctrl_t c;
                taskENTER_CRITICAL(&g_ctrl_mux);
                c = g_ctrl[i];
                g_ctrl[i].info_dirty = false;
                g_ctrl[i].state_dirty = false;
                taskEXIT_CRITICAL(&g_ctrl_mux);

                if (c.info_dirty) {
                    rh_info_t inf = {0};
                    hdr(&inf.h, RH_T_INFO);
                    inf.idx = i;
                    inf.connected = c.connected;
                    inf.battery = c.battery;
                    inf.power = c.power;
                    inf.ctype = c.ctype;
                    memcpy(inf.bt_addr, c.bt_addr, 6);
                    strlcpy(inf.model, c.model, sizeof(inf.model));
                    sendto(sock, &inf, sizeof(inf), 0, (struct sockaddr*)&server, sizeof(server));
                }
                bool keepalive = c.connected && now - last_sent[i] > 100;
                bool just_lost = !c.connected && was_connected[i];
                if ((c.connected && c.state_dirty) || keepalive || just_lost) {
                    rh_state_t st = {0};
                    hdr(&st.h, RH_T_STATE);
                    st.seq = ++seq[i];
                    st.idx = i;
                    st.flags = c.connected ? 1 : 0;
                    st.dpad = c.dpad;
                    st.misc = c.misc;
                    st.buttons = c.buttons;
                    st.lx = c.lx;
                    st.ly = c.ly;
                    st.rx = c.rx;
                    st.ry = c.ry;
                    st.brake = c.brake;
                    st.throttle = c.throttle;
                    sendto(sock, &st, sizeof(st), 0, (struct sockaddr*)&server, sizeof(server));
                    last_sent[i] = now;
                }
                was_connected[i] = c.connected;
            }
        }

        // --- Firmware-Update: Fortschritt melden
        rh_ota_status_t os;
        if (server_known && rh_ota_take_status(&os)) {
            hdr(&os.h, RH_T_OTA_STATUS);
            sendto(sock, &os, sizeof(os), 0, (struct sockaddr*)&server, sizeof(server));
        }
        if (verify_pending && !acked && now > 180000) {
            ESP_LOGE(TAG, "Neue Firmware erreicht den Server nicht – zurück zur vorherigen");
            esp_restart();
        }

        // --- Antworten/Befehle vom Server
        uint8_t buf[64];
        struct sockaddr_in from;
        socklen_t flen = sizeof(from);
        int n;
        while ((n = recvfrom(sock, buf, sizeof(buf), MSG_DONTWAIT, (struct sockaddr*)&from, &flen)) >= 4) {
            if (buf[0] != RH_MAGIC0 || buf[1] != RH_MAGIC1 || buf[2] != RH_PROTO_VERSION)
                continue;
            rh_bt_cmd_t cmd = {0};
            switch (buf[3]) {
                case RH_T_PING:
                    if (n >= (int)sizeof(rh_ping_t)) {
                        rh_ping_t* pg = (rh_ping_t*)buf;
                        pg->h.type = RH_T_PONG;
                        sendto(sock, pg, sizeof(rh_ping_t), 0, (struct sockaddr*)&from, flen);
                    }
                    break;
                case RH_T_OTA:
                    if (n >= (int)sizeof(rh_ota_t)) {
                        rh_ota_t* o = (rh_ota_t*)buf;
                        rh_ota_start(from.sin_addr.s_addr, o->port);
                    }
                    break;
                case RH_T_ACK:
                    if (!acked) {
                        char ip[16];
                        inet_ntoa_r(from.sin_addr, ip, sizeof(ip));
                        ESP_LOGI(TAG, "Verbunden mit RetroHub %s", ip);
                        g_known_dirty = true;
                        if (verify_pending) {
                            rh_ota_confirm();
                            verify_pending = false;
                        }
                    }
                    server = from;
                    server.sin_port = htons(CONFIG_RH_UDP_PORT);
                    server_known = acked = true;
                    last_ack = now;
                    break;
                case RH_T_RUMBLE:
                    if (n >= (int)sizeof(rh_rumble_t)) {
                        rh_rumble_t* r = (rh_rumble_t*)buf;
                        cmd.op = RH_BT_RUMBLE;
                        cmd.idx = r->idx;
                        cmd.a = r->weak;
                        cmd.b = r->strong;
                        cmd.ms = r->duration_ms;
                        rh_bt_post(&cmd);
                    }
                    break;
                case RH_T_PLAYER:
                    if (n >= (int)sizeof(rh_player_t)) {
                        rh_player_t* p = (rh_player_t*)buf;
                        cmd.op = RH_BT_PLAYER;
                        cmd.idx = p->idx;
                        cmd.a = p->player;
                        cmd.b = p->r;
                        cmd.c = p->g;
                        cmd.d = p->b;
                        rh_bt_post(&cmd);
                    }
                    break;
                case RH_T_FORGET_ONE:
                    if (n >= (int)sizeof(rh_forget_one_t)) {
                        rh_forget_one_t* f = (rh_forget_one_t*)buf;
                        cmd.op = RH_BT_FORGET_ONE;
                        memcpy(cmd.addr, f->addr, 6);
                        rh_bt_post(&cmd);
                    }
                    break;
                case RH_T_CMD:
                    if (n >= (int)sizeof(rh_cmd_t)) {
                        rh_cmd_t* c = (rh_cmd_t*)buf;
                        if (c->cmd == RH_CMD_REBOOT) {
                            ESP_LOGW(TAG, "Neustart auf Wunsch des Servers");
                            vTaskDelay(pdMS_TO_TICKS(200));
                            esp_restart();
                        }
                        cmd.op = c->cmd == RH_CMD_ALLOW_NEW ? RH_BT_ALLOW_NEW
                                 : c->cmd == RH_CMD_FORGET  ? RH_BT_FORGET
                                                            : RH_BT_DISCONNECT;
                        cmd.idx = c->arg;
                        cmd.a = c->arg;
                        rh_bt_post(&cmd);
                    }
                    break;
            }
            flen = sizeof(from);
        }
    }
}

void rh_net_start(void) {
    if (esp_reset_reason() != ESP_RST_SW || s_eth_retry_magic != 0x52484E54) {
        s_eth_retry_magic = 0x52484E54;
        s_eth_retry = 0;
    }
    s_events = xEventGroupCreate();
    esp_read_mac(s_mac, ESP_MAC_WIFI_STA);
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    esp_event_handler_register(ETH_EVENT, ESP_EVENT_ANY_ID, on_event, NULL);
    esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, on_event, NULL);
    esp_event_handler_register(IP_EVENT, ESP_EVENT_ANY_ID, on_event, NULL);
#if CONFIG_RH_NET_WIFI
    s_link = 1;
    wifi_start(true);
    rh_improv_start();
#else
    eth_start();
#endif
    // CPU1 – Bluepad32/BTstack laufen auf CPU0
    xTaskCreatePinnedToCore(net_task, "rh_net", 4096, NULL, 10, &g_net_task, 1);
}
