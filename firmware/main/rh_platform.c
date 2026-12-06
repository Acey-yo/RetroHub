// RetroHub – Bluepad32-Plattform: Controller-Daten einsammeln, Befehle ausführen
#include <string.h>

#include <btstack_run_loop.h>
#include <uni.h>

#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "nvs.h"

#include "rh_shared.h"

static const char* NVS_NS = "retrohub";
#define MAX_KNOWN 16

rh_ctrl_t g_ctrl[RH_MAX_CTRL];
portMUX_TYPE g_ctrl_mux = portMUX_INITIALIZER_UNLOCKED;
volatile bool g_allow_new = true;

static QueueHandle_t s_cmd_queue;
static btstack_context_callback_registration_t s_cmd_reg;
static volatile int s_cmd_pending;  // 1 = Callback bereits eingereiht

static uint8_t s_known[MAX_KNOWN][6];
static int s_known_count;

// ------------------------------------------------------------------ Bekannte Controller (NVS)
static void known_load(void) {
    nvs_handle_t h;
    if (nvs_open(NVS_NS, NVS_READONLY, &h) != ESP_OK)
        return;
    size_t len = sizeof(s_known);
    if (nvs_get_blob(h, "known", s_known, &len) == ESP_OK)
        s_known_count = len / 6;
    uint8_t allow = 1;
    if (nvs_get_u8(h, "allow_new", &allow) == ESP_OK)
        g_allow_new = allow;
    nvs_close(h);
}

static void known_save(void) {
    nvs_handle_t h;
    if (nvs_open(NVS_NS, NVS_READWRITE, &h) != ESP_OK)
        return;
    nvs_set_blob(h, "known", s_known, s_known_count * 6);
    nvs_set_u8(h, "allow_new", g_allow_new ? 1 : 0);
    nvs_commit(h);
    nvs_close(h);
}

static bool known_has(const uint8_t* addr) {
    for (int i = 0; i < s_known_count; i++)
        if (memcmp(s_known[i], addr, 6) == 0)
            return true;
    return false;
}

static void known_add(const uint8_t* addr) {
    if (known_has(addr))
        return;
    if (s_known_count == MAX_KNOWN) {  // ältesten verwerfen
        memmove(s_known[0], s_known[1], (MAX_KNOWN - 1) * 6);
        s_known_count--;
    }
    memcpy(s_known[s_known_count++], addr, 6);
    known_save();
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
                s_known_count = 0;
                known_save();
                logi("RetroHub: alle Kopplungen gelöscht\n");
                break;
            case RH_BT_ALLOW_NEW:
                if (g_allow_new != (bool)c.a) {
                    g_allow_new = c.a;
                    known_save();
                    logi("RetroHub: neue Controller %s\n", g_allow_new ? "erlaubt" : "gesperrt");
                }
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
    logi("RetroHub: Bluetooth bereit, %d bekannte Controller, neue %s\n", s_known_count,
         g_allow_new ? "erlaubt" : "gesperrt");
}

static uni_error_t rh_on_device_discovered(bd_addr_t addr, const char* name, uint16_t cod, uint8_t rssi) {
    ARG_UNUSED(name);
    ARG_UNUSED(rssi);
    if (((cod & UNI_BT_COD_MINOR_MASK) & UNI_BT_COD_MINOR_KEYBOARD) == UNI_BT_COD_MINOR_KEYBOARD)
        return UNI_ERROR_IGNORE_DEVICE;
    if (!g_allow_new && !known_has(addr))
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
    memcpy(c->bt_addr, d->conn.btaddr, 6);
    strlcpy(c->model, (model && *model) ? model : d->name, sizeof(c->model));
    taskEXIT_CRITICAL(&g_ctrl_mux);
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
    if (ctl->battery != 255 && ctl->battery != c->battery) {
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
