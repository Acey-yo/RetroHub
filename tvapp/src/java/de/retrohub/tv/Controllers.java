package de.retrohub.tv;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

/** Controller-Liste vom Server (/api/tv/controllers) und Tastennamen je nach Hersteller. */
final class Controllers {
    static final String[] BUTTONS = {"a", "b", "x", "y", "l1", "r1", "l2", "r2", "l3", "r3", "select", "start"};

    static final class Item {
        String addr;
        String name;
        String model;
        String receiver;
        boolean connected;
        boolean paired;
        boolean customName;
        boolean customProfile;
        int battery = -1;
        /** null = unbekannt, sonst "battery", "charging" oder "full" (am Kabel, voll) */
        String charge;
        int pad;
        int slot;
        JSONObject profile = new JSONObject();

        /** Kurzer Status für Listen: „Spieler 1 · Wohnzimmer“ bzw. „Nicht verbunden“. */
        String status() {
            if (!connected) {
                return "Nicht verbunden";
            }
            StringBuilder b = new StringBuilder();
            b.append(pad > 0 ? "Spieler " + pad : "Kein Spieler frei");
            String ch = chargeText();
            if (ch != null) {
                b.append(" · ").append(ch);
            }
            if (receiver != null && !receiver.isEmpty()) {
                b.append(" · ").append(receiver);
            }
            return b.toString();
        }

        /** Steckt ein Ladekabel (lädt oder schon voll)? */
        boolean onCable() {
            return connected && ("charging".equals(charge) || "full".equals(charge));
        }

        /** „lädt“ / „voll geladen“ oder null, wenn er auf Akku läuft bzw. es nicht meldet. */
        String chargeText() {
            if (!connected) {
                return null;
            }
            if ("charging".equals(charge)) {
                return "lädt";
            }
            return "full".equals(charge) ? "voll geladen" : null;
        }

        /** Für einen schnellen Vergleich, ob sich etwas Sichtbares geändert hat. */
        String digest() {
            return addr + name + connected + battery + charge + pad + slot + paired + profile;
        }
    }

    private Controllers() {}

    static List<Item> parse(JSONArray arr) {
        List<Item> out = new ArrayList<>();
        if (arr == null) {
            return out;
        }
        for (int i = 0; i < arr.length(); i++) {
            JSONObject o = arr.optJSONObject(i);
            if (o == null) {
                continue;
            }
            Item c = new Item();
            c.addr = o.optString("bt_addr");
            c.model = o.optString("model", "Controller");
            c.name = o.optString("name", c.model);
            c.customName = o.optBoolean("custom_name");
            c.receiver = o.isNull("receiver") ? null : o.optString("receiver");
            c.connected = o.optBoolean("connected");
            c.paired = o.optBoolean("paired", true);
            c.battery = o.isNull("battery") ? -1 : o.optInt("battery", -1);
            c.charge = o.isNull("charge") ? null : o.optString("charge", null);
            c.pad = o.isNull("pad") ? 0 : o.optInt("pad");
            c.slot = o.isNull("slot") ? 0 : o.optInt("slot");
            JSONObject p = o.optJSONObject("profile");
            if (p != null) {
                c.profile = p;
            }
            c.customProfile = o.optBoolean("custom_profile");
            out.add(c);
        }
        return out;
    }

    static Item find(List<Item> list, String addr) {
        for (Item c : list) {
            if (c.addr.equals(addr)) {
                return c;
            }
        }
        return null;
    }

    static JSONObject copy(JSONObject o) {
        try {
            return new JSONObject(o.toString());
        } catch (JSONException e) {
            return new JSONObject();
        }
    }

    static boolean playstation(String model) {
        String m = model == null ? "" : model.toLowerCase(Locale.ROOT);
        return m.contains("dualsense") || m.contains("dualshock") || m.contains("ps3") || m.contains("ps4")
                || m.contains("ps5") || m.contains("playstation");
    }

    static boolean nintendo(String model) {
        String m = model == null ? "" : model.toLowerCase(Locale.ROOT);
        return m.contains("switch") || m.contains("joy-con") || m.contains("nintendo") || m.contains("wii");
    }

    /** Beschriftung einer Taste, wie sie auf dem Controller steht (Bluepad32 zählt nach Position). */
    static String buttonLabel(String model, String key) {
        boolean ps = playstation(model);
        boolean nin = nintendo(model);
        switch (key) {
            case "a":
                return ps ? "✕ Kreuz" : nin ? "B (unten)" : "A (unten)";
            case "b":
                return ps ? "○ Kreis" : nin ? "A (rechts)" : "B (rechts)";
            case "x":
                return ps ? "□ Quadrat" : nin ? "Y (links)" : "X (links)";
            case "y":
                return ps ? "△ Dreieck" : nin ? "X (oben)" : "Y (oben)";
            case "l1":
                return ps ? "L1" : nin ? "L" : "LB";
            case "r1":
                return ps ? "R1" : nin ? "R" : "RB";
            case "l2":
                return ps ? "L2" : nin ? "ZL" : "LT";
            case "r2":
                return ps ? "R2" : nin ? "ZR" : "RT";
            case "l3":
                return ps ? "L3 (Stick links)" : "Stick links drücken";
            case "r3":
                return ps ? "R3 (Stick rechts)" : "Stick rechts drücken";
            case "select":
                return ps ? "Create / Share" : nin ? "−" : "View / Back";
            case "start":
                return ps ? "Options" : nin ? "+" : "Menu / Start";
            default:
                return key;
        }
    }

    static String batteryText(int percent) {
        return percent < 0 ? "Akku –" : percent + " %";
    }
}
