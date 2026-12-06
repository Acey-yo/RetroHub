package de.retrohub.tv;

import java.text.Normalizer;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.regex.Pattern;

/** Suchtext vereinfachen: "Pokémon – Gold" -> "pokemon gold". */
final class Search {
    private static final Pattern MARKS = Pattern.compile("\\p{M}+");
    private static final Pattern NON_ALNUM = Pattern.compile("[^a-z0-9]+");

    private Search() {}

    static String normalize(String s) {
        if (s == null) {
            return "";
        }
        String t = s.toLowerCase(Locale.ROOT).replace("ß", "ss");
        t = Normalizer.normalize(t, Normalizer.Form.NFD);
        t = MARKS.matcher(t).replaceAll("");
        t = NON_ALNUM.matcher(t).replaceAll(" ");
        return t.trim();
    }

    static List<String> tokens(String query) {
        List<String> out = new ArrayList<>();
        for (String part : normalize(query).split(" ")) {
            if (!part.isEmpty()) {
                out.add(part);
            }
        }
        return out;
    }

    static boolean matches(Game g, List<String> tokens) {
        for (String t : tokens) {
            if (!g.searchText.contains(t)) {
                return false;
            }
        }
        return true;
    }
}
