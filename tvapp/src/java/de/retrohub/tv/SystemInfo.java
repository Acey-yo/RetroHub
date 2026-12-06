package de.retrohub.tv;

import android.graphics.Color;

/** Eine Konsole mit Namen und Farben aus der RetroHub-Bibliothek. */
final class SystemInfo {
    final String id;
    final String name;
    final String shortName;
    final int color;
    final int colorDark;
    final int games;

    SystemInfo(String id, String name, String shortName, String color, String colorDark, int games) {
        this.id = id;
        this.name = name;
        this.shortName = shortName;
        this.color = parse(color, 0xFF5A5F73);
        this.colorDark = parse(colorDark, 0xFF1B1D26);
        this.games = games;
    }

    private static int parse(String c, int fallback) {
        try {
            return c == null || c.isEmpty() ? fallback : Color.parseColor(c);
        } catch (IllegalArgumentException e) {
            return fallback;
        }
    }
}
