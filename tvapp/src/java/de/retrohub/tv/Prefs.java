package de.retrohub.tv;

import android.content.Context;
import android.content.SharedPreferences;
import android.net.Uri;

/** Gespeicherte Einstellungen der App: Server-Adresse und Moonlight-Rechner. */
final class Prefs {
    private static final String FILE = "retrohub";

    private Prefs() {}

    private static SharedPreferences sp(Context c) {
        return c.getSharedPreferences(FILE, Context.MODE_PRIVATE);
    }

    /** z. B. "http://192.168.40.83:8787" oder null, solange nichts eingerichtet ist. */
    static String server(Context c) {
        return sp(c).getString("server", null);
    }

    static void setServer(Context c, String url) {
        String oldHost = host(c);
        SharedPreferences.Editor e = sp(c).edit().putString("server", url);
        String newHost = Uri.parse(url).getHost();
        if (oldHost == null || !oldHost.equals(newHost)) {
            e.remove("pc_uuid");
        }
        e.apply();
    }

    static String host(Context c) {
        String s = server(c);
        return s == null ? null : Uri.parse(s).getHost();
    }

    static String pcUuid(Context c) {
        return sp(c).getString("pc_uuid", null);
    }

    static void setPcUuid(Context c, String uuid) {
        sp(c).edit().putString("pc_uuid", uuid).apply();
    }

    static String lastGame(Context c) {
        return sp(c).getString("last_game", null);
    }

    static void setLastGame(Context c, String id) {
        sp(c).edit().putString("last_game", id).apply();
    }

    /** "192.168.1.5" -> "http://192.168.1.5:8787" */
    static String normalize(String input) {
        String s = input.trim();
        while (s.endsWith("/")) {
            s = s.substring(0, s.length() - 1);
        }
        if (!s.startsWith("http://") && !s.startsWith("https://")) {
            s = "http://" + s;
        }
        Uri u = Uri.parse(s);
        if (u.getHost() == null || u.getHost().isEmpty()) {
            return null;
        }
        if (u.getPort() == -1) {
            s = u.getScheme() + "://" + u.getHost() + ":8787";
        }
        return s;
    }
}
