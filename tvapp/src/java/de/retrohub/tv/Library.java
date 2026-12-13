package de.retrohub.tv;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/** Die ganze Spielebibliothek, einmal vom Server geladen; Filtern und Suchen passiert lokal. */
final class Library {
    final List<Game> games;
    final List<SystemInfo> systems;
    final Map<String, SystemInfo> systemById;
    final Map<String, Game> gameById;
    final String serverVersion;

    private Library(List<Game> games, List<SystemInfo> systems, String serverVersion) {
        this.games = games;
        this.systems = systems;
        this.serverVersion = serverVersion;
        this.systemById = new HashMap<>();
        for (SystemInfo s : systems) {
            systemById.put(s.id, s);
        }
        this.gameById = new HashMap<>();
        for (Game g : games) {
            gameById.put(g.id, g);
        }
    }

    static Library parse(JSONObject o) throws JSONException {
        List<SystemInfo> systems = new ArrayList<>();
        JSONArray sys = o.optJSONArray("systems");
        Map<String, String> shortNames = new HashMap<>();
        if (sys != null) {
            for (int i = 0; i < sys.length(); i++) {
                JSONObject s = sys.getJSONObject(i);
                JSONArray colors = s.optJSONArray("colors");
                String c1 = colors != null && colors.length() > 0 ? colors.optString(0) : null;
                String c2 = colors != null && colors.length() > 1 ? colors.optString(1) : null;
                SystemInfo info = new SystemInfo(s.getString("id"), s.optString("name"), s.optString("short", s.optString("name")),
                        c1, c2, s.optInt("games"));
                systems.add(info);
                shortNames.put(info.id, info.shortName);
            }
        }
        List<Game> games = new ArrayList<>();
        JSONArray arr = o.optJSONArray("games");
        if (arr != null) {
            for (int i = 0; i < arr.length(); i++) {
                JSONObject g = arr.getJSONObject(i);
                String system = g.optString("s");
                String shortName = shortNames.get(system);
                Game game = new Game(g.getString("id"), system, g.optString("t"), g.optString("k"), g.optString("y"),
                        g.optString("g"), g.optString("p"), g.optString("d"), g.optLong("c"), g.optInt("f") == 1,
                        g.optLong("lp"), g.optInt("n"), shortName == null ? system : shortName);
                game.snapVersion = g.optLong("sn");
                game.playtime = g.optInt("pt");
                games.add(game);
            }
        }
        return new Library(Collections.unmodifiableList(games), Collections.unmodifiableList(systems),
                o.optString("version"));
    }

    boolean hasFavorites() {
        for (Game g : games) {
            if (g.favorite) {
                return true;
            }
        }
        return false;
    }

    boolean hasRecent() {
        for (Game g : games) {
            if (g.lastPlayed > 0) {
                return true;
            }
        }
        return false;
    }
}
