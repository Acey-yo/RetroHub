// RetroHub – Bluepad32-Plattform: Controller-Daten einsammeln, Befehle ausführen
#include <string.h>

#include <btstack_run_loop.h>
#include <uni.h>

#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "nvs.h"

#include "rh_shared.h"

static const char* NVS_NS = "retrohub";
#define MAX_KNOWN RH_KNOWN_MAX
// Kopplungsfenster schließt spätestens nach 5 Minuten, auch wenn der Server sich nicht mehr meldet
#define PAIR_MAX_US (300LL * 1000000LL)

rh_ctrl_t g_ctrl[RH_MAX_CTRL];
portMUX_TYPE g_ctrl_mux = portMUX_INITIALIZER_UNLOCKED;
// Neue Controller nur während eines Kopplungsfensters (vom Server geöffnet), nach dem Start geschlossen
volatile bool g_allow_new = false;
volatile bool g_known_dirty = true;
static int64_t s_pair_until_us;

static QueueHandle_t s_cmd_queue;
static btstack_context_callback_registration_t s_cmd_reg;
static volatile int s_cmd_pending;  // 1 = Callback bereits eingereiht

// geschützt durch g_ctrl_mux (Netzwerk-Task liest eine Kopie)
static uint8_t s_known[MAX_KNOWN][6];
static int s_known_count;

// ------------------------------------------------------------------ Kopplungsfenster
uint16_t rh_pairing_left_s(void) {
    if (!g_allow_new)
        return 0;
    taskENTER_CRITICAL(&g_ctrl_mux);
    int64_t left = s_pair_until_us - esp_timer_get_time();
    taskEXIT_CRITICAL(&g_ctrl_mux);
    if (left <= 0) {
        g_allow_new = false;
        g_known_dirty = true;  // Server erfährt, dass das Fenster zu ist
        return 0;
    }
    return (uint16_t)((left + 999999) / 1000000);
}

static void pairing_set(bool open) {
    taskENTER_CRITICAL(&g_ctrl_mux);
    s_pair_until_us = open ? esp_timer_get_time() + PAIR_MAX_US : 0;
    taskEXIT_CRITICAL(&g_ctrl_mux);
    if (g_allow_new != open)
        logi("RetroHub: Kopplungsfenster %s\n", open ? "offen" : "geschlossen");
    g_allow_new = open;
    g_known_dirty = true;
}

// ------------------------------------------------------------------ Bekannte Controller (NVS)
static void known_load(void) {
    nvs_handle_t h;
    if (nvs_open(NVS_NS, NVS_READONLY, &h) != ESP_OK)
        return;
    size_t len = sizeof(s_known);
    if (nvs_get_blob(h, "known", s_known, &len) == ESP_OK)
        s_known_count = len / 6;
    nvs_close(h);
}

static void known_save(void) {
    uint8_t copy[MAX_KNOWN][6];
    int n = rh_known_snapshot(copy);
    nvs_handle_t h;
    if (nvs_open(NVS_NS, NVS_READWRITE, &h) != ESP_OK)
        return;
    nvs_set_blob(h, "known", copy, n * 6);
    nvs_erase_key(h, "allow_new");  // bis 1.3 gespeichert, jetzt immer geschlossen nach dem Start
    nvs_commit(h);
    nvs_close(h);
    g_known_dirty = true;
}

int rh_known_snapshot(uint8_t out[RH_KNOWN_MAX][6]) {
    taskENTER_CRITICAL(&g_ctrl_mux);
    int n = s_known_count;
    memcpy(out, s_known, n * 6);
    taskEXIT_CRITICAL(&g_ctrl_mux);
    return n;
}

static int known_find(const uint8_t* addr) {
    for (int i = 0; i < s_known_count; i++)
        if (memcmp(s_known[i], addr, 6) == 0)
            return i;
    return -1;
}

static bool known_has(const uint8_t* addr) {
    taskENTER_CRITICAL(&g_ctrl_mux);
    bool has = known_find(addr) >= 0;
    taskEXIT_CRITICAL(&g_ctrl_mux);
    return has;
}

static void known_add(const uint8_t* addr) {
    taskENTER_CRITICAL(&g_ctrl_mux);
    bool changed = known_find(addr) < 0;
    if (changed) {
        if (s_known_count == MAX_KNOWN) {  // ältesten verwerfen
            memmove(s_known[0], s_known[1], (MAX_KNOWN - 1) * 6);
            s_known_count--;
        }
        memcpy(s_known[s_known_count++], addr, 6);
    }
    taskEXIT_CRITICAL(&g_ctrl_mux);
    if (changed)
        known_save();
}

static void known_remove(const uint8_t* addr) {
    taskENTER_CRITICAL(&g_ctrl_mux);
    int i = known_find(addr);
    if (i >= 0) {
        memmove(s_known[i], s_known[i + 1], (s_known_count - i - 1) * 6);
        s_known_count--;
    }
    taskEXIT_CRITICAL(&g_ctrl_mux);
    if (i >= 0)
        known_save();
}

static void known_clear(void) {
    taskENTER_CRITICAL(&g_ctrl_mux);
    s_known_count = 0;
    taskEXIT_CRITICAL(&g_ctrl_mux);
    known_save();
}

// Einen Controller vergessen: Schlüssel (Classic und BLE) löschen, trennen, aus der Liste nehmen
static void forget_one(const uint8_t* raw) {
    bd_addr_t addr;
    memcpy(addr, raw, 6);
    uni_hid_device_t* d = uni_hid_device_get_instance_for_address(addr);
    gap_drop_link_key_for_bd_addr(addr);
    if (uni_bt_le_is_enabled()) {
        for (int i = 0; i < le_device_db_max_count(); i++) {
            int type = (int)BD_ADDR_TYPE_UNKNOWN;
            bd_addr_t entry;
            le_device_db_info(i, &type, entry, NULL);
            if (type != (int)BD_ADDR_TYPE_UNKNOWN && bd_addr_cmp(entry, addr) == 0)
                gap_delete_bonding((bd_addr_type_t)type, entry);
        }
    }
    if (d)
        uni_hid_device_disconnect(d);
    known_remove(raw);
    logi("RetroHub: Controller %s entkoppelt\n", bd_addr_to_str(addr));
}

// ------------------------------------------------------------------ Befehle (laufen im BT-Thread)
static void apply_player(uni_hid_device_t* d, uint8_t player, uint8_t r, uint8_t g, uint8_t b) {
    if (d->report_parser.set_player_leds)
        d->report_parser.set_player_leds(d, player ? (1 << (player - 1)) : 0);
    if (d->report_parser.set_lightbar_color)
        d->report_parser.set_lightbar_color(d, r, g, b);
}

static void cmd_callback(void* ctx) {
    ARG_UNUSED(ctx);
    __atomic_store_n(&s_cmd_pending, 0, __ATOMIC_SEQ_CST);
    rh_bt_cmd_t c;
    while (xQueueReceive(s_cmd_queue, &c, 0) == pdTRUE) {
        uni_hid_device_t* d = (c.op <= RH_BT_DISCONNECT) ? uni_hid_device_get_instance_for_idx(c.idx) : NULL;
        switch (c.op) {
            case RH_BT_RUMBLE:
                if (d && d->report_parser.play_dual_rumble)
                    d->report_parser.play_dual_rumble(d, 0, c.ms, c.a /* weak */, c.b /* strong */);
                break;
            case RH_BT_PLAYER:
                if (d)
                    apply_player(d, c.a, c.b, c.c, c.d);
                break;
            case RH_BT_DISCONNECT:
                if (d)
                    uni_hid_device_disconnect(d);
                break;
            case RH_BT_FORGET:
                uni_bt_del_keys_unsafe();
                known_clear();
                logi("RetroHub: alle Kopplungen gelöscht\n");
                break;
            case RH_BT_ALLOW_NEW:
                // Server wiederholt "offen" während des Fensters -> Frist jedes Mal neu
                pairing_set(c.a != 0);
                break;
            case RH_BT_FORGET_ONE:
                forget_one(c.addr);
                break;
        }
    }
}

void rh_bt_post(const rh_bt_cmd_t* cmd) {
    if (!s_cmd_queue)
        return;
    xQueueSend(s_cmd_queue, cmd, 0);
    int expected = 0;
    if (__atomic_compare_exchange_n(&s_cmd_pending, &expected, 1, false, __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST)) {
        s_cmd_reg.callback = cmd_callback;
        s_cmd_reg.context = NULL;
        btstack_run_loop_execute_on_main_thread(&s_cmd_reg);
    }
}

// ------------------------------------------------------------------ Plattform-Callbacks
static void rh_init(int argc, const char** argv) {
    ARG_UNUSED(argc);
    ARG_UNUSED(argv);
    s_cmd_queue = xQueueCreate(16, sizeof(rh_bt_cmd_t));
    memset(g_ctrl, 0, sizeof(g_ctrl));
    known_load();
}

static void rh_on_init_complete(void) {
    // Dauerhaft scannen: neue Controller im Kopplungsmodus und BLE-Controller (Xbox) beim Wiederverbinden
    uni_bt_start_scanning_and_autoconnect_unsafe();
    uni_bt_allow_incoming_connections(true);
    logi("RetroHub: Bluetooth bereit, %d bekannte Controller, Kopplungsfenster geschlossen\n", s_known_count);
}

static uni_error_t rh_on_device_discovered(bd_addr_t addr, const char* name, uint16_t cod, uint8_t rssi) {
    ARG_UNUSED(name);
    ARG_UNUSED(rssi);
    if (((cod & UNI_BT_COD_MINOR_MASK) & UNI_BT_COD_MINOR_KEYBOARD) == UNI_BT_COD_MINOR_KEYBOARD)
        return UNI_ERROR_IGNORE_DEVICE;
    if (!rh_pairing_left_s() && !known_has(addr))
        return UNI_ERROR_IGNORE_DEVICE;
    return UNI_ERROR_SUCCESS;
}

static void rh_on_device_connected(uni_hid_device_t* d) {
    ARG_UNUSED(d);
}

static void rh_on_device_disconnected(uni_hid_device_t* d) {
    int idx = uni_hid_device_get_idx_for_instance(d);
    if (idx < 0 || idx >= RH_MAX_CTRL)
        return;
    taskENTER_CRITICAL(&g_ctrl_mux);
    g_ctrl[idx].connected = false;
    g_ctrl[idx].info_dirty = true;
    g_ctrl[idx].state_dirty = true;
    taskEXIT_CRITICAL(&g_ctrl_mux);
    rh_net_kick();
}

// ------------------------------------------------------------------ Ladezustand
// Bluepad32 meldet nur den Füllstand. Ob ein Kabel steckt und der Controller lädt, steht aber mit
// in den Rohdaten. Deshalb hängt sich RetroHub vor den Parser von Bluepad32 und liest es selbst.
static report_parse_input_report_fn_t s_orig_parse[RH_MAX_CTRL];

static void set_power(int idx, uint8_t power) {
    if (g_ctrl[idx].power != power) {
        g_ctrl[idx].power = power;
        g_ctrl[idx].info_dirty = true;
    }
}

static void rh_parse_input_report(uni_hid_device_t* d, const uint8_t* report, uint16_t len) {
    int idx = uni_hid_device_get_idx_for_instance(d);
    if (idx < 0 || idx >= RH_MAX_CTRL || !s_orig_parse[idx])
        return;
    s_orig_parse[idx](d, report, len);

    uint8_t power = RH_POWER_UNKNOWN;
    switch (d->controller_type) {
        case CONTROLLER_TYPE_PS4Controller:
            // Bluetooth-Bericht 0x11: Status ab Byte 32 – Bits 0-3 Füllstand (0-10, 11 = voll), Bit 4 Kabel
            if (report[0] == 0x11 && len == 78) {
                uint8_t st = report[32];
                uint8_t cap = st & 0x0F;
                if (!(st & 0x10))
                    power = RH_POWER_BATTERY;
                else if (cap >= 11)
                    power = RH_POWER_FULL;
                else
                    power = RH_POWER_CHARGING;
                // Bluepad32 rechnet cap * 25 + 1 – bei 11 (voll am Kabel) läuft das über und zeigt ~8 %
                if (cap > 10)
                    d->controller.battery = UNI_CONTROLLER_BATTERY_FULL;
            }
            break;
        case CONTROLLER_TYPE_PS5Controller:
            // Bericht 0x31: Status in Byte 54 – Bits 0-3 Füllstand, Bits 4-7 Ladezustand
            if (report[0] == 0x31 && len == 78) {
                uint8_t st = report[54] >> 4;
                if (st == 0x0)
                    power = RH_POWER_BATTERY;
                else if (st == 0x1)
                    power = RH_POWER_CHARGING;
                else if (st == 0x2)
                    power = RH_POWER_FULL;
                if (power == RH_POWER_FULL)
                    d->controller.battery = UNI_CONTROLLER_BATTERY_FULL;
            }
            break;
        case CONTROLLER_TYPE_SwitchProController:
        case CONTROLLER_TYPE_SwitchJoyConLeft:
        case CONTROLLER_TYPE_SwitchJoyConRight:
        case CONTROLLER_TYPE_SwitchJoyConPair:
            // Berichte 0x21/0x30: Byte 2 – Bits 5-7 Füllstand (0-4), Bit 4 lädt
            if ((report[0] == 0x21 || report[0] == 0x30) && len >= 3) {
                uint8_t bc = report[2];
                if (bc & 0x10)
                    power = (bc >> 5) >= 4 ? RH_POWER_FULL : RH_POWER_CHARGING;
                else
                    power = RH_POWER_BATTERY;
            }
            break;
        default:
            return;
    }
    if (power == RH_POWER_UNKNOWN)
        return;
    taskENTER_CRITICAL(&g_ctrl_mux);
    set_power(idx, power);
    taskEXIT_CRITICAL(&g_ctrl_mux);
}

static void hook_parser(uni_hid_device_t* d, int idx) {
    report_parse_input_report_fn_t cur = d->report_parser.parse_input_report;
    if (!cur || cur == rh_parse_input_report)
        return;
    s_orig_parse[idx] = cur;
    d->report_parser.parse_input_report = rh_parse_input_report;
}

static uni_error_t rh_on_device_ready(uni_hid_device_t* d) {
    int idx = uni_hid_device_get_idx_for_instance(d);
    if (idx < 0 || idx >= RH_MAX_CTRL)
        return UNI_ERROR_SUCCESS;
    const char* model = uni_gamepad_get_model_name(d->controller_type);
    taskENTER_CRITICAL(&g_ctrl_mux);
    rh_ctrl_t* c = &g_ctrl[idx];
    memset(c, 0, sizeof(*c));
    c->connected = true;
    c->info_dirty = true;
    c->state_dirty = true;
    c->ctype = d->controller_type;
    c->battery = 0;
    c->power = RH_POWER_UNKNOWN;
    memcpy(c->bt_addr, d->conn.btaddr, 6);
    strlcpy(c->model, (model && *model) ? model : d->name, sizeof(c->model));
    taskEXIT_CRITICAL(&g_ctrl_mux);
    hook_parser(d, idx);
    known_add(d->conn.btaddr);
    // Bis der Server einen Spieler zuweist: LEDs aus, kurzes Feedback
    apply_player(d, 0, 0, 0, 0);
    if (d->report_parser.play_dual_rumble)
        d->report_parser.play_dual_rumble(d, 0, 120, 100, 60);
    rh_net_kick();
    return UNI_ERROR_SUCCESS;
}

static void rh_on_controller_data(uni_hid_device_t* d, uni_controller_t* ctl) {
    if (ctl->klass != UNI_CONTROLLER_CLASS_GAMEPAD)
        return;
    int idx = uni_hid_device_get_idx_for_instance(d);
    if (idx < 0 || idx >= RH_MAX_CTRL)
        return;
    const uni_gamepad_t* gp = &ctl->gamepad;
    taskENTER_CRITICAL(&g_ctrl_mux);
    rh_ctrl_t* c = &g_ctrl[idx];
    c->dpad = gp->dpad;
    c->misc = gp->misc_buttons;
    c->buttons = gp->buttons;
    c->lx = gp->axis_x;
    c->ly = gp->axis_y;
    c->rx = gp->axis_rx;
    c->ry = gp->axis_ry;
    c->brake = gp->brake;
    c->throttle = gp->throttle;
    // 0 = unbekannt, 1 = leer … 255 = voll
    if (ctl->battery != c->battery) {
        c->battery = ctl->battery;
        c->info_dirty = true;
    }
    c->state_dirty = true;
    taskEXIT_CRITICAL(&g_ctrl_mux);
    rh_net_kick();
}

static const uni_property_t* rh_get_property(uni_property_idx_t idx) {
    ARG_UNUSED(idx);
    return NULL;
}

static void rh_on_oob_event(uni_platform_oob_event_t event, void* data) {
    ARG_UNUSED(event);
    ARG_UNUSED(data);
    // Die System-Taste kommt ohnehin in misc_buttons an und wird an den Server weitergegeben.
}

struct uni_platform* rh_get_platform(void) {
    static struct uni_platform plat = {
        .name = "RetroHub",
        .init = rh_init,
        .on_init_complete = rh_on_init_complete,
        .on_device_discovered = rh_on_device_discovered,
        .on_device_connected = rh_on_device_connected,
        .on_device_disconnected = rh_on_device_disconnected,
        .on_device_ready = rh_on_device_ready,
        .on_oob_event = rh_on_oob_event,
        .on_controller_data = rh_on_controller_data,
        .get_property = rh_get_property,
    };
    return &plat;
}
