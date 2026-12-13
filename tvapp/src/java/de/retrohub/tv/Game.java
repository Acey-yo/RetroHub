package de.retrohub.tv;

/** Ein Spiel aus der Bibliothek, so wie es die TV-App braucht. */
final class Game {
    final String id;
    final String system;
    final String title;
    final String sort;
    final String year;
    final String genre;
    final String players;
    final String developer;
    final long coverVersion;
    final long stableId;
    /** Kleingeschrieben, ohne Akzente, mit Konsolenkürzel – für die Suche. */
    final String searchText;
    /** Anfangsbuchstabe für die A–Z-Leiste: "A" … "Z" oder "#". */
    final String letter;

    boolean favorite;
    long lastPlayed;
    int playCount;
    /** Änderungszeit des Spielbilds (0 = keins). */
    long snapVersion;
    /** Gespielte Zeit in Sekunden. */
    int playtime;

    Game(String id, String system, String title, String sort, String year, String genre, String players,
         String developer, long coverVersion, boolean favorite, long lastPlayed, int playCount, String systemShort) {
        this.id = id;
        this.system = system;
        this.title = title;
        this.sort = sort;
        this.year = year;
        this.genre = genre;
        this.players = players;
        this.developer = developer;
        this.coverVersion = coverVersion;
        this.favorite = favorite;
        this.lastPlayed = lastPlayed;
        this.playCount = playCount;
        this.stableId = stableIdOf(id);
        this.searchText = " " + Search.normalize(title) + " " + Search.normalize(systemShort) + " ";
        this.letter = letterOf(sort.isEmpty() ? Search.normalize(title) : sort);
    }

    boolean hasCover() {
        return coverVersion > 0;
    }

    boolean hasSnap() {
        return snapVersion > 0;
    }

    private static long stableIdOf(String id) {
        try {
            if (id.length() <= 15) {
                return Long.parseLong(id, 16);
            }
        } catch (NumberFormatException ignored) {
            // keine Hex-ID
        }
        long h = 1125899906842597L;
        for (int i = 0; i < id.length(); i++) {
            h = 31 * h + id.charAt(i);
        }
        return h;
    }

    static String letterOf(String key) {
        if (key == null || key.isEmpty()) {
            return "#";
        }
        char c = Character.toLowerCase(key.charAt(0));
        switch (c) {
            case 'ä': case 'à': case 'á': case 'â': c = 'a'; break;
            case 'ö': case 'ò': case 'ó': case 'ô': c = 'o'; break;
            case 'ü': case 'ù': case 'ú': case 'û': c = 'u'; break;
            case 'é': case 'è': case 'ê': c = 'e'; break;
            case 'ß': c = 's'; break;
            default: break;
        }
        if (c >= 'a' && c <= 'z') {
            return String.valueOf(Character.toUpperCase(c));
        }
        return "#";
    }
}
