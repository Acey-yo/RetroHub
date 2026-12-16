package de.retrohub.tv;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import android.content.Context;
import android.os.Looper;
import android.view.KeyEvent;
import android.view.View;
import android.view.ViewGroup;
import android.widget.TextView;

import androidx.leanback.widget.VerticalGridView;
import androidx.test.core.app.ApplicationProvider;

import com.limelight.R;

import org.json.JSONArray;
import org.json.JSONObject;
import org.junit.After;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.android.controller.ActivityController;
import org.robolectric.annotation.Config;
import org.robolectric.shadow.api.Shadow;
import org.robolectric.shadows.ShadowLooper;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.TimeUnit;

/**
 * Startseite mit einem kleinen Test-Server: Laden, Raster, Navigation, A–Z, Suche, Menü, Favorit.
 * Läuft in GitHub Actions vor dem APK-Bau (Robolectric, Fire-TV-Auflösung).
 */
@RunWith(RobolectricTestRunner.class)
@Config(sdk = 34, qualifiers = "w960dp-h540dp-land-xhdpi")
public class LauncherActivityTest {
    private static final String[] TITLES = {
            "Advance Wars", "Banjo-Kazooie", "Battletoads", "Castlevania", "Chrono Trigger", "Contra",
            "Diddy Kong Racing", "Donkey Kong Country", "EarthBound", "Excitebike", "F-Zero", "Final Fantasy",
            "Golden Axe", "Gran Turismo", "Kirby's Adventure", "Legend of Zelda, The", "Mario Kart 64",
            "Mega Man 2", "Metroid", "Paper Mario", "Pokemon Snap", "Secret of Mana", "Sonic the Hedgehog",
            "Star Fox", "Super Mario 64", "Super Mario World", "Tetris", "Wave Race 64", "Yoshi's Story",
            "1080 Snowboarding",
    };

    private ServerSocket server;
    private Thread serverThread;
    final List<String> requests = new CopyOnWriteArrayList<>();
    private final List<String> bodies = new CopyOnWriteArrayList<>();

    @Before
    public void startServer() throws IOException {
        server = new ServerSocket(0, 50, InetAddress.getByName("127.0.0.1"));
        serverThread = new Thread(() -> {
            while (!server.isClosed()) {
                try (Socket s = server.accept()) {
                    serve(s);
                } catch (IOException ignored) {
                    // Server beendet oder Verbindung abgebrochen
                }
            }
        }, "test-http");
        serverThread.setDaemon(true);
        serverThread.start();
        Context ctx = ApplicationProvider.getApplicationContext();
        Prefs.setServer(ctx, "http://127.0.0.1:" + server.getLocalPort());
    }

    @After
    public void stopServer() throws IOException {
        server.close();
    }

    /** Minimaler HTTP/1.1-Server: eine Anfrage pro Verbindung. */
    private void serve(Socket sock) throws IOException {
        BufferedReader in = new BufferedReader(new InputStreamReader(sock.getInputStream(), StandardCharsets.UTF_8));
        String line = in.readLine();
        if (line == null) {
            return;
        }
        String[] parts = line.split(" ");
        String method = parts[0];
        String path = parts.length > 1 ? parts[1].split("\\?")[0] : "/";
        int length = 0;
        String h;
        while ((h = in.readLine()) != null && !h.isEmpty()) {
            if (h.toLowerCase().startsWith("content-length:")) {
                length = Integer.parseInt(h.substring(15).trim());
            }
        }
        StringBuilder sent = new StringBuilder();
        for (int i = 0; i < length; i++) {
            int ch = in.read();
            if (ch < 0) {
                break;
            }
            sent.append((char) ch);
        }
        requests.add(method + " " + path);
        if (sent.length() > 0) {
            bodies.add(method + " " + path + " " + sent);
        }
        String body;
        int code = 200;
        if (path.endsWith("/snap") || path.endsWith("/thumb")) {
            byte[] png = android.util.Base64.decode(SCENE_PNG, android.util.Base64.DEFAULT);
            OutputStream out = sock.getOutputStream();
            out.write(("HTTP/1.1 200 OK\r\nContent-Type: image/png\r\nContent-Length: " + png.length
                    + "\r\nConnection: close\r\n\r\n").getBytes(StandardCharsets.UTF_8));
            out.write(png);
            out.flush();
            return;
        }
        try {
            if (path.equals("/api/tv/library")) {
                body = library().toString();
            } else if (path.equals("/api/tv/controllers")) {
                body = controllers().toString();
            } else if (path.startsWith("/api/tv/controllers/") && method.equals("PUT")) {
                body = "{\"ok\":true}";
            } else if (path.equals("/api/tv/controllers/pairing")) {
                body = "{\"open\":true,\"left\":120,\"seconds\":120}";
            } else if (path.equals("/api/tv/overlay")) {
                boolean closing = sent.toString().contains("close") || sent.toString().contains("\"load\"")
                        || sent.toString().contains("\"quit\"");
                body = "{\"ok\":true,\"open\":" + !closing + "}";
            } else if (path.equals("/api/info")) {
                body = "{\"name\":\"RetroHub\",\"version\":\"0.3.0\",\"moonlight\":{}}";
            } else if (path.endsWith("/favorite")) {
                body = "{\"ok\":true}";
            } else {
                code = 404;
                body = "{\"detail\":\"nicht da\"}";
            }
        } catch (Exception e) {
            code = 500;
            body = "{\"detail\":\"Fehler\"}";
        }
        byte[] data = body.getBytes(StandardCharsets.UTF_8);
        OutputStream out = sock.getOutputStream();
        out.write(("HTTP/1.1 " + code + (code == 200 ? " OK" : " Error") + "\r\nContent-Type: application/json\r\n"
                + "Content-Length: " + data.length + "\r\nConnection: close\r\n\r\n").getBytes(StandardCharsets.UTF_8));
        out.write(data);
        out.flush();
    }

    /** Kleine Spielszene (128×112, Pixel) für Spielbild und Spielstand-Vorschau. */
    static final String SCENE_PNG = "iVBORw0KGgoAAAANSUhEUgAAAIAAAABwCAIAAABZzu+FAAACrklEQVR42u2cL1bDQBCH23kRCASiB0AgEAgEokeo6AEQEUhED4BAICo4QAQSUVGJqEBwgIpKRAWCAyAqEIgIBI++vv5LmszuzrbfT/Dy2jTZ33yZ2dk0pZlmeQOFkxACAAAAAQAACAAAQAAAAAIAABAAAID8KKn8yefb4n1unogwGQAApFOCytScwo9QlMgAACAAAADVXgfELiPrGDIgngygg6QEOa85/tcxlCC6IAAgAAAAAYA2dM9lcx1DBgAAAAgAAEAAAAACAAAQAACAAAAA1Njzu6G915PCfa66F4X7TEbvKuPJOjMygBKE+EJmk+4H4/l2P22TASjyDGiPvgv3ybs6xymjtHNgAMbdY1PHyTa8Pmgl6VdOCQqjQSuZ/wVAmOivbh9oF+S581mNuKNaRAaUir67PACAjyhvUZP/nLst+tf/G8OFhlW1EJEBO1/7uikiUedvqJEr2tQsQfNhOV252Kn7KjYlrq7Z1KyrYlPcdc2H0PPUtylxdc0GZ6yaBxGnp7fMQHFsdQ5VaxIu0zXbnJN3DtlplbOkk5x1gPW8FA82TBm2VhVVO7Dhtv0tFCKDc5J4sxHcvM2OQHzaCBgCs/1Y4s7G9GH9Gfu9nOhXAaBlw/N8oDPsz9AlSPci8nZJhr32y5xdQtnwEJoo7kclTm2cZXdLr3z0Hv3UIiPRL/QoYW04On5ESz8JbkP9LAYrz5YhiQUbRm5MBvHo9lb+YsX30Jsan3XXehTucYYdpNhxEulNjppDlehWLnvwLMzigBN3Ts4vfza8c6Q4GcT7JNJyBthxEulXPdU8ik0nZcYT+7X/N34x6yTe5y128tjM314aKJyaWj9yQzyeDgAEAAAgAAAAlVcynfErSTIAAAgAAEAAAAACAAAQAACAAAAABAAAIADsuX4Bho+oG9Af1acAAAAASUVORK5CYII=";

    private static JSONObject library() throws Exception {
        JSONArray systems = new JSONArray()
                .put(new JSONObject().put("id", "nes").put("name", "Nintendo Entertainment System").put("short", "NES")
                        .put("colors", new JSONArray().put("#c8323c").put("#4a1016")).put("games", 15))
                .put(new JSONObject().put("id", "n64").put("name", "Nintendo 64").put("short", "N64")
                        .put("colors", new JSONArray().put("#2e9e5b").put("#0d2a18")).put("games", 15));
        JSONArray games = new JSONArray();
        String[] sorted = TITLES.clone();
        java.util.Arrays.sort(sorted, (a, b) -> Search.normalize(a).compareTo(Search.normalize(b)));
        for (int i = 0; i < sorted.length; i++) {
            String t = sorted[i];
            games.put(new JSONObject().put("id", String.format("%012x", i + 1)).put("s", i % 2 == 0 ? "nes" : "n64")
                    .put("t", t).put("k", Search.normalize(t)).put("f", 0).put("lp", 0).put("n", 0)
                    .put("y", "199" + (i % 10)).put("g", "").put("p", i % 3 == 0 ? "1-4" : "1").put("d", "")
                    .put("c", 0).put("sn", t.startsWith("Mario") || t.startsWith("1080") ? 1700000000L : 0)
                    .put("pt", t.equals("Mario Kart 64") ? 9000 : t.startsWith("1080") ? 1500 : 0));
        }
        return new JSONObject().put("version", "0.3.0").put("systems", systems).put("games", games)
                .put("session", new JSONObject().put("state", "idle"));
    }

    static void idle(long ms) {
        ShadowLooper looper = Shadow.extract(Looper.getMainLooper());
        looper.idleFor(ms, TimeUnit.MILLISECONDS);
    }

    static void waitFor(java.util.function.BooleanSupplier cond, String what) throws InterruptedException {
        for (int i = 0; i < 100; i++) {
            idle(50);
            if (cond.getAsBoolean()) {
                return;
            }
            Thread.sleep(30);
        }
        throw new AssertionError("Zeitüberschreitung: " + what);
    }

    static void press(LauncherActivity a, int keyCode) {
        a.dispatchKeyEvent(new KeyEvent(KeyEvent.ACTION_DOWN, keyCode));
        a.dispatchKeyEvent(new KeyEvent(KeyEvent.ACTION_UP, keyCode));
        idle(250);
    }

    private static View focus(LauncherActivity a) {
        return a.getWindow().getDecorView().findFocus();
    }

    static JSONObject controllers() throws Exception {
        JSONObject profile = new JSONObject().put("remap", new JSONObject()).put("deadzone", 0.12)
                .put("sensitivity", 1.0).put("trigger", 0.0).put("rumble", 100);
        JSONArray list = new JSONArray()
                .put(new JSONObject().put("bt_addr", "a0:ab:51:11:22:33").put("name", "DualSense")
                        .put("model", "DualSense").put("connected", true).put("battery", 80).put("charge", "charging").put("pad", 1)
                        .put("receiver", "Wohnzimmer").put("paired", true).put("slot", JSONObject.NULL)
                        .put("profile", profile).put("custom_profile", false))
                .put(new JSONObject().put("bt_addr", "c4:cb:d1:44:55:66").put("name", "Xbox Wireless Controller")
                        .put("model", "Xbox Wireless Controller").put("connected", false).put("battery", JSONObject.NULL)
                        .put("pad", JSONObject.NULL).put("receiver", "Wohnzimmer").put("paired", true)
                        .put("slot", JSONObject.NULL).put("profile", profile).put("custom_profile", false));
        return new JSONObject().put("online", true).put("controllers", list).put("receivers", 1).put("receivers_old", 0)
                .put("pairing", new JSONObject().put("open", false).put("left", 0));
    }

    private static String title(LauncherActivity a) {
        return ((TextView) a.findViewById(R.id.rh_title)).getText().toString();
    }

    LauncherActivity start() throws InterruptedException {
        ActivityController<LauncherActivity> c = Robolectric.buildActivity(LauncherActivity.class).setup();
        final LauncherActivity a = c.get();
        final VerticalGridView grid = a.findViewById(R.id.rh_grid);
        waitFor(() -> grid.getAdapter() != null && grid.getAdapter().getItemCount() == TITLES.length, "Bibliothek geladen");
        try {
            waitFor(() -> grid.getChildCount() > 0, "Raster ausgelegt");
        } catch (AssertionError e) {
            throw new AssertionError(e.getMessage() + " – Raster " + grid.getWidth() + "x" + grid.getHeight()
                    + ", Kinder " + grid.getChildCount() + ", Fokus " + a.getWindow().getDecorView().findFocus()
                    + ", Touch " + grid.isInTouchMode(), e);
        }
        // Robolectric startet im Touch-Modus, der Fire TV nicht: wie nach dem ersten Tastendruck
        if (grid.isInTouchMode()) {
            grid.getChildAt(0).requestFocusFromTouch();
            idle(100);
        }
        try {
            waitFor(() -> focus(a) != null && grid.findContainingItemView(focus(a)) != null, "Raster fokussiert");
        } catch (AssertionError e) {
            View before = focus(a);
            View c0 = grid.getChildAt(0);
            boolean again = c0.requestFocus();
            throw new AssertionError(e.getMessage() + " – Fokus vorher " + before + ", nachher " + focus(a)
                    + ", Touch " + grid.isInTouchMode() + ", Fenster " + a.hasWindowFocus()
                    + ", Kachel fokussierbar " + c0.isFocusable() + "/" + c0.isFocusableInTouchMode()
                    + " shown=" + c0.isShown() + " enabled=" + c0.isEnabled() + " requestFocus=" + again
                    + ", Raster hasFocus " + grid.hasFocus() + " isFocused " + grid.isFocused()
                    + " focusedChild " + grid.getFocusedChild()
                    + ", Ebenen msg=" + a.findViewById(R.id.rh_msg_layer).getVisibility()
                    + " launch=" + a.findViewById(R.id.rh_launch).getVisibility()
                    + ", main=" + ((ViewGroup) a.findViewById(R.id.rh_main)).getDescendantFocusability(), e);
        }
        return a;
    }

    @Test
    public void loadsLibraryIntoGridAndHeader() throws Exception {
        LauncherActivity a = start();
        VerticalGridView grid = a.findViewById(R.id.rh_grid);
        assertEquals(TITLES.length, grid.getAdapter().getItemCount());
        assertEquals("1080 Snowboarding", title(a));
        ViewGroup tabs = a.findViewById(R.id.rh_tabs);
        assertEquals("Alle, NES, N64", 3, tabs.getChildCount());
        assertEquals(View.VISIBLE, a.findViewById(R.id.rh_rail).getVisibility());
        View focused = focus(a);
        assertNotNull(focused);
        assertEquals(0, grid.getChildAdapterPosition(grid.findContainingItemView(focused)));
        assertTrue(requests.contains("GET /api/tv/library"));
    }

    @Test
    public void dpadMovesThroughGrid() throws Exception {
        LauncherActivity a = start();
        press(a, KeyEvent.KEYCODE_DPAD_RIGHT);
        assertEquals("Advance Wars", title(a));
        press(a, KeyEvent.KEYCODE_DPAD_DOWN);
        assertEquals("Diddy Kong Racing", title(a));
        press(a, KeyEvent.KEYCODE_DPAD_UP);
        assertEquals("Advance Wars", title(a));
        // ganz oben: hoch springt in die Filterleiste
        press(a, KeyEvent.KEYCODE_DPAD_UP);
        View f = focus(a);
        assertNotNull(f);
        assertEquals("all", f.getTag());
        press(a, KeyEvent.KEYCODE_DPAD_DOWN);
        assertEquals("Advance Wars", title(a));
    }

    @Test
    public void lettersJumpAndRail() throws Exception {
        LauncherActivity a = start();
        press(a, KeyEvent.KEYCODE_MEDIA_FAST_FORWARD);
        assertEquals("Advance Wars", title(a));
        press(a, KeyEvent.KEYCODE_MEDIA_FAST_FORWARD);
        assertEquals("Banjo-Kazooie", title(a));
        // rechts am Rand in die A–Z-Leiste, dort runter
        for (int i = 0; i < 6; i++) {
            press(a, KeyEvent.KEYCODE_DPAD_RIGHT);
        }
        assertEquals(a.findViewById(R.id.rh_rail), focus(a));
        // vorher auf "Chrono Trigger" (C), in der Leiste eins runter = D
        press(a, KeyEvent.KEYCODE_DPAD_DOWN);
        assertEquals("Diddy Kong Racing", title(a));
        press(a, KeyEvent.KEYCODE_DPAD_LEFT);
        assertEquals("Diddy Kong Racing", title(a));
        assertTrue(focus(a) != a.findViewById(R.id.rh_rail));
    }

    @Test
    public void searchWithOnScreenKeyboard() throws Exception {
        LauncherActivity a = start();
        VerticalGridView grid = a.findViewById(R.id.rh_grid);
        // X öffnet die Tastatur (auch per Controller über den Server)
        press(a, KeyEvent.KEYCODE_BUTTON_X);
        assertEquals(View.VISIBLE, a.findViewById(R.id.rh_kb_layer).getVisibility());
        OnScreenKeyboard kb = a.keyboard();
        assertEquals("A", kb.selectedLabel());
        // A -> runter K -> rechts L -> rechts M, tippen
        a.onServerEvent(nav("down"));
        a.onServerEvent(nav("right"));
        a.onServerEvent(nav("right"));
        assertEquals("M", kb.selectedLabel());
        a.onServerEvent(nav("a"));
        for (String c : new String[]{"a", "r", "i", "o"}) {
            kb.type(c);
        }
        idle(400);
        assertEquals("mario", ((TextView) a.findViewById(R.id.rh_kb_text)).getText().toString());
        assertEquals(4, grid.getAdapter().getItemCount());
        assertEquals("Mario Kart 64", title(a));
        assertEquals("4 Treffer", ((TextView) a.findViewById(R.id.rh_kb_count)).getText().toString());
        // Y löscht ein Zeichen
        a.onServerEvent(nav("y"));
        assertEquals("mari", kb.text());
        // Fernbedienung: Pfeiltasten wandern auf der Tastatur
        press(a, KeyEvent.KEYCODE_DPAD_DOWN);
        assertEquals("W", kb.selectedLabel());
        // zurück: Tastatur zu, Suche bleibt, Fokus aufs Suchfeld
        press(a, KeyEvent.KEYCODE_BACK);
        assertEquals(View.GONE, a.findViewById(R.id.rh_kb_layer).getVisibility());
        assertEquals("mari", ((TextView) a.findViewById(R.id.rh_search)).getText().toString());
        assertEquals(a.findViewById(R.id.rh_search_box), focus(a));
        assertEquals(4, grid.getAdapter().getItemCount());
        // OK auf dem Suchfeld öffnet wieder, „Fertig“ springt zu den Treffern
        press(a, KeyEvent.KEYCODE_DPAD_CENTER);
        assertEquals(View.VISIBLE, a.findViewById(R.id.rh_kb_layer).getVisibility());
        kb.select(38);
        assertEquals("Fertig", kb.selectedLabel());
        press(a, KeyEvent.KEYCODE_DPAD_CENTER);
        assertEquals(View.GONE, a.findViewById(R.id.rh_kb_layer).getVisibility());
        assertNotNull(grid.findContainingItemView(focus(a)));
        // zurück löscht die Suche
        press(a, KeyEvent.KEYCODE_BACK);
        idle(400);
        assertEquals(TITLES.length, grid.getAdapter().getItemCount());
        assertEquals("", ((TextView) a.findViewById(R.id.rh_search)).getText().toString());
        // keine Treffer
        press(a, KeyEvent.KEYCODE_BUTTON_X);
        a.keyboard().type("x");
        a.keyboard().type("y");
        a.keyboard().type("z");
        idle(400);
        assertEquals(0, grid.getAdapter().getItemCount());
        assertEquals(View.VISIBLE, a.findViewById(R.id.rh_empty).getVisibility());
    }

    @Test
    public void keyboardLayoutNeighbours() {
        assertEquals(0, OnScreenKeyboard.neighbour(0, View.FOCUS_UP));
        assertEquals(10, OnScreenKeyboard.neighbour(0, View.FOCUS_DOWN));
        assertEquals(26, OnScreenKeyboard.neighbour(25, View.FOCUS_RIGHT));
        assertEquals(35, OnScreenKeyboard.neighbour(26, View.FOCUS_DOWN));
        assertEquals(37, OnScreenKeyboard.neighbour(27, View.FOCUS_DOWN));
        assertEquals(38, OnScreenKeyboard.neighbour(36, View.FOCUS_DOWN));
        assertEquals(34, OnScreenKeyboard.neighbour(38, View.FOCUS_UP));
        assertEquals(19, OnScreenKeyboard.neighbour(19, View.FOCUS_RIGHT));
    }

    static JSONObject nav(String action) throws Exception {
        return new JSONObject().put("type", "nav").put("action", action);
    }

    @Test
    public void systemTabFiltersAfterFocus() throws Exception {
        LauncherActivity a = start();
        press(a, KeyEvent.KEYCODE_DPAD_UP);
        press(a, KeyEvent.KEYCODE_DPAD_RIGHT);
        idle(400);
        VerticalGridView grid = a.findViewById(R.id.rh_grid);
        assertEquals(15, grid.getAdapter().getItemCount());
        press(a, KeyEvent.KEYCODE_BACK);
        idle(400);
        assertEquals(TITLES.length, grid.getAdapter().getItemCount());
    }

    @Test
    public void menuOpensAndFavoriteIsSent() throws Exception {
        LauncherActivity a = start();
        press(a, KeyEvent.KEYCODE_MENU);
        assertEquals(View.VISIBLE, a.findViewById(R.id.rh_menu_layer).getVisibility());
        assertEquals("1080 Snowboarding", ((TextView) a.findViewById(R.id.rh_menu_title)).getText().toString());
        press(a, KeyEvent.KEYCODE_BACK);
        assertEquals(View.GONE, a.findViewById(R.id.rh_menu_layer).getVisibility());

        press(a, KeyEvent.KEYCODE_BUTTON_Y);
        waitFor(() -> requests.contains("POST /api/games/000000000001/favorite"), "Favorit gesendet");
        ViewGroup tabs = a.findViewById(R.id.rh_tabs);
        assertEquals("Alle, Favoriten, NES, N64", 4, tabs.getChildCount());
    }

    @Test
    public void serverEventsNavigate() throws Exception {
        LauncherActivity a = start();
        a.onServerEvent(new JSONObject().put("type", "nav").put("action", "right"));
        idle(250);
        assertEquals("Advance Wars", title(a));
        a.onServerEvent(new JSONObject().put("type", "session").put("state", "playing")
                .put("game", new JSONObject().put("id", "000000000002")));
        idle(250);
        TextView meta = a.findViewById(R.id.rh_meta);
        assertTrue(meta.getText().toString().startsWith("Läuft gerade"));
    }

    @Test
    public void controllersScreenShowsBatteryAndSavesProfile() throws Exception {
        start();
        ActivityController<ControllersActivity> c = Robolectric.buildActivity(ControllersActivity.class).setup();
        final ControllersActivity a = c.get();
        final ViewGroup list = a.findViewById(R.id.rh_ctrl_list);
        waitFor(() -> list.findViewWithTag("a0:ab:51:11:22:33") != null, "Controller-Liste geladen");
        View pad = list.findViewWithTag("a0:ab:51:11:22:33");
        TextView sub = pad.findViewWithTag("sub");
        assertEquals("Spieler 1 · lädt · Wohnzimmer", sub.getText().toString());
        assertTrue(((BatteryView) pad.findViewWithTag("battery")).onCable());
        assertNotNull(list.findViewWithTag("c4:cb:d1:44:55:66"));
        // erster Controller ist rechts zu sehen, OK springt hinein
        assertEquals("a0:ab:51:11:22:33", a.selectedAddr());
        if (pad.isInTouchMode()) {
            pad.requestFocusFromTouch();
        }
        boolean padFocus = pad.requestFocus();
        pad.performClick();
        idle(100);
        ViewGroup detail = a.findViewById(R.id.rh_ctrl_detail);
        View slot = detail.findViewWithTag("slot");
        assertNotNull(slot);
        assertEquals("Fokus nach OK – pad.requestFocus=" + padFocus + " pad.isFocused=" + pad.isFocused()
                + " slot.isFocused=" + slot.isFocused() + " touch=" + slot.isInTouchMode()
                + " attached=" + slot.isAttachedToWindow() + " shown=" + slot.isShown()
                + " detail.hasFocus=" + detail.hasFocus() + " list.hasFocus=" + list.hasFocus()
                + " decorFocus=" + a.getWindow().getDecorView().findFocus()
                + " selected=" + a.selectedAddr() + " page=" + a.page(), slot, a.getWindow().getDecorView().findFocus());
        // runter auf die Totzone, rechts erhöht um 2 %
        a.dispatchKeyEvent(new KeyEvent(KeyEvent.ACTION_DOWN, KeyEvent.KEYCODE_DPAD_DOWN));
        a.dispatchKeyEvent(new KeyEvent(KeyEvent.ACTION_UP, KeyEvent.KEYCODE_DPAD_DOWN));
        View dz = detail.findViewWithTag("deadzone");
        assertEquals(dz, a.getWindow().getDecorView().findFocus());
        a.dispatchKeyEvent(new KeyEvent(KeyEvent.ACTION_DOWN, KeyEvent.KEYCODE_DPAD_RIGHT));
        a.dispatchKeyEvent(new KeyEvent(KeyEvent.ACTION_UP, KeyEvent.KEYCODE_DPAD_RIGHT));
        assertEquals("‹  14 %  ›", ((TextView) dz.findViewWithTag("value")).getText().toString());
        waitFor(() -> bodies.stream().anyMatch(b -> b.startsWith("PUT /api/tv/controllers/a0%3Aab%3A51%3A11%3A22%3A33")
                && b.contains("\"deadzone\":0.14")), "Profil gespeichert");
        // Tastenbelegung: Seite wechseln, Kreuz auf Kreis legen, zurück
        View remap = detail.findViewWithTag("remap");
        remap.requestFocus();
        remap.performClick();
        idle(100);
        assertEquals(ControllersActivity.PAGE_REMAP, a.page());
        View cross = detail.findViewWithTag("map_a");
        assertEquals("✕ Kreuz", ((TextView) ((ViewGroup) cross).getChildAt(0)).getText().toString());
        boolean crossFocus = cross.requestFocus();
        boolean handled = a.dispatchKeyEvent(new KeyEvent(KeyEvent.ACTION_DOWN, KeyEvent.KEYCODE_DPAD_RIGHT));
        assertEquals("Belegung – requestFocus=" + crossFocus + " isFocused=" + cross.isFocused() + " handled=" + handled
                + " attached=" + cross.isAttachedToWindow() + " decorFocus=" + a.getWindow().getDecorView().findFocus()
                + " now=" + ((TextView) detail.findViewWithTag("map_a").findViewWithTag("value")).getText(),
                "‹  ○ Kreis  ›", ((TextView) cross.findViewWithTag("value")).getText().toString());
        waitFor(() -> bodies.stream().anyMatch(b -> b.contains("\"remap\":{\"a\":\"b\"}")), "Belegung gespeichert");
        a.dispatchKeyEvent(new KeyEvent(KeyEvent.ACTION_UP, KeyEvent.KEYCODE_BACK));
        assertEquals(ControllersActivity.PAGE_DETAIL, a.page());
        // Controller-Navigation über den Server: zurück in die Liste, hoch zum Koppeln, OK öffnet das Fenster
        a.onServerEvent(nav("b"));
        assertEquals(pad, a.getWindow().getDecorView().findFocus());
        a.onServerEvent(nav("up"));
        assertEquals(list.findViewWithTag(ControllersActivity.TAG_PAIR), a.getWindow().getDecorView().findFocus());
        a.onServerEvent(nav("a"));
        waitFor(() -> requests.contains("POST /api/tv/controllers/pairing"), "Kopplungsfenster angefragt");
        waitFor(() -> ((TextView) list.findViewWithTag(ControllersActivity.TAG_PAIR).findViewWithTag("label"))
                .getText().toString().equals("Koppeln läuft"), "Kopplungsfenster offen");
        c.pause().stop().destroy();
    }

    @Test
    public void gameMenuOpensOverStreamAndCloses() throws Exception {
        LauncherActivity a = start();
        JSONObject game = new JSONObject().put("id", "000000000002").put("title", "Banjo-Kazooie");
        ServerLink.get().onServerEvent(new JSONObject().put("type", "overlay").put("open", true)
                .put("game", game).put("has_state", false));
        idle(100);
        View v = GameMenu.visibleView();
        assertNotNull(v);
        assertTrue(GameMenu.isOpen());
        assertEquals("Banjo-Kazooie", ((TextView) v.findViewById(R.id.rh_gm_title)).getText().toString());
        waitFor(() -> bodies.stream().anyMatch(b -> b.contains("\"shown\"")), "Menü bestätigt");
        // Laden ist ohne Spielstand gesperrt: runter springt von Speichern direkt zum RetroArch-Menü
        assertEquals("close", GameMenu.selectedAction());
        ServerLink.get().onServerEvent(nav("down"));
        assertEquals("save", GameMenu.selectedAction());
        ServerLink.get().onServerEvent(nav("down"));
        assertEquals("menu", GameMenu.selectedAction());
        // Startseite reagiert nicht, solange das Menü offen ist
        String before = title(a);
        ServerLink.get().onServerEvent(nav("right"));
        assertEquals(before, title(a));
        // Beenden fragt nach: B oder „Abbrechen“ führt zurück ins Menü
        ServerLink.get().onServerEvent(nav("down"));
        ServerLink.get().onServerEvent(nav("a"));
        idle(200);
        assertTrue(GameMenu.inQuitConfirm());
        assertEquals(0, GameMenu.quitConfirmSelection());
        assertTrue(bodies.stream().noneMatch(b -> b.contains("\"quit\"")));
        ServerLink.get().onServerEvent(nav("b"));
        assertFalse(GameMenu.inQuitConfirm());
        assertEquals("quit", GameMenu.selectedAction());
        ServerLink.get().onServerEvent(nav("a"));
        ServerLink.get().onServerEvent(nav("right"));
        assertEquals(1, GameMenu.quitConfirmSelection());
        ServerLink.get().onServerEvent(nav("a"));
        assertFalse(GameMenu.inQuitConfirm());
        idle(200);
        assertTrue(bodies.stream().noneMatch(b -> b.contains("\"quit\"")));
        // B schließt
        ServerLink.get().onServerEvent(nav("b"));
        waitFor(() -> GameMenu.visibleView() == null, "Menü geschlossen");
        assertTrue(bodies.stream().anyMatch(b -> b.contains("\"close\"")));
    }

    /** Steht im Test für Moonlights Streaming-Fenster. */
    public static class FakeStream extends android.app.Activity {
    }

    private void watchStreams() throws InterruptedException {
        start();
        StreamWatch.resetForTest();
        StreamWatch.needLink = false;
        StreamWatch.streamClass = FakeStream.class;
    }

    private static void unwatchStreams() {
        StreamWatch.streamClass = com.limelight.Game.class;
        StreamWatch.needLink = true;
        StreamWatch.resetForTest();
    }

    private static JSONObject streaming(boolean on) throws Exception {
        return new JSONObject().put("type", "session").put("stream_active", on);
    }

    @Test
    public void hangingStreamIsClosedAfterServerEnd() throws Exception {
        watchStreams();
        try {
            // läuft normal: der Server streamt -> nichts tun, auch nach langer Zeit
            ServerLink.get().onServerEvent(streaming(true));
            FakeStream s = Robolectric.buildActivity(FakeStream.class).setup().get();
            idle(40000);
            assertFalse(s.isFinishing());
            // Server meldet das Ende, Moonlight bleibt stehen -> nach 8 s schließen
            ServerLink.get().onServerEvent(streaming(false));
            idle(5000);
            assertFalse(s.isFinishing());
            idle(4000);
            assertTrue(s.isFinishing());
            assertEquals("", StreamWatch.takeClosedNotice());
            assertNull(StreamWatch.takeClosedNotice());
        } finally {
            unwatchStreams();
        }
    }

    @Test
    public void slowStreamStartIsGivenTime() throws Exception {
        watchStreams();
        try {
            // Start: Server streamt noch nicht -> die ersten 30 s abwarten, dann schließen
            ServerLink.get().onServerEvent(streaming(false));
            long t0 = android.os.SystemClock.uptimeMillis();
            FakeStream s = Robolectric.buildActivity(FakeStream.class).setup().get();
            long t1 = android.os.SystemClock.uptimeMillis();
            idle(20000);
            assertFalse("t0=" + t0 + " t1=" + t1 + " t2=" + android.os.SystemClock.uptimeMillis() + " "
                    + StreamWatch.lastResume + " " + StreamWatch.lastClose, s.isFinishing());
            idle(11000);
            assertTrue(s.isFinishing());
        } finally {
            unwatchStreams();
        }
    }

    @Test
    public void streamErrorIsClosedAndShown() throws Exception {
        watchStreams();
        try {
            // Moonlight zeigt eine Fehlermeldung, niemand drückt OK -> nach 6 s schließen, Text weitergeben
            ServerLink.get().onServerEvent(streaming(true));
            FakeStream s = Robolectric.buildActivity(FakeStream.class).setup().get();
            s.sendBroadcast(new android.content.Intent(StreamWatch.ACTION_ERROR).setPackage(s.getPackageName())
                    .putExtra("message", "Die Verbindung wurde beendet."));
            idle(3000);
            assertFalse(s.isFinishing());
            idle(3500);
            assertTrue(s.isFinishing());
            assertEquals("Die Verbindung wurde beendet.", StreamWatch.takeClosedNotice());
        } finally {
            unwatchStreams();
        }
    }

    @Test
    public void gameMenuQuitAfterConfirm() throws Exception {
        start();
        ServerLink.get().onServerEvent(new JSONObject().put("type", "overlay").put("open", true)
                .put("game", new JSONObject().put("id", "000000000002").put("title", "Banjo-Kazooie"))
                .put("has_state", false).put("autosave", true));
        idle(100);
        for (int i = 0; i < 3; i++) {
            ServerLink.get().onServerEvent(nav("down"));
        }
        assertEquals("quit", GameMenu.selectedAction());
        ServerLink.get().onServerEvent(nav("a"));
        assertTrue(GameMenu.inQuitConfirm());
        // OK auf „Beenden“: genau eine Anfrage, danach ist das Menü zu
        ServerLink.get().onServerEvent(nav("a"));
        waitFor(() -> bodies.stream().anyMatch(b -> b.contains("\"quit\"")), "Beenden gesendet");
        waitFor(() -> GameMenu.visibleView() == null, "Menü zu");
        assertEquals(1, bodies.stream().filter(b -> b.contains("\"quit\"")).count());
    }

    @Test
    public void heroSceneAndPlaytime() throws Exception {
        LauncherActivity a = start();
        assertEquals("1080 Snowboarding", title(a));
        TextView meta = a.findViewById(R.id.rh_meta);
        assertTrue(meta.getText().toString(), meta.getText().toString().contains("25 Min. gespielt"));
        waitFor(() -> a.hero().bitmap() != null, "Spielbild geladen");
        // Spiel ohne Bild: Szene blendet aus
        press(a, KeyEvent.KEYCODE_DPAD_RIGHT);
        idle(400);
        assertNull(a.hero().bitmap());
        press(a, KeyEvent.KEYCODE_BUTTON_X);
        for (String c : new String[]{"m", "a", "r", "i", "o", " ", "k"}) {
            a.keyboard().type(c);
        }
        idle(400);
        assertEquals("Mario Kart 64", title(a));
        assertTrue(meta.getText().toString(), meta.getText().toString().contains("2,5 Std. gespielt"));
    }

    @Test
    public void gameMenuLoadsChosenStateAndWarnsBattery() throws Exception {
        start();
        long now = System.currentTimeMillis() / 1000;
        JSONArray states = new JSONArray()
                .put(new JSONObject().put("slot", 4).put("time", now - 60).put("thumb", true).put("v", 1))
                .put(new JSONObject().put("slot", 3).put("time", now - 4000).put("thumb", true).put("v", 1))
                .put(new JSONObject().put("slot", 0).put("time", now - 90000).put("thumb", false).put("v", 0));
        ServerLink.get().onServerEvent(new JSONObject().put("type", "overlay").put("open", true)
                .put("game", new JSONObject().put("title", "Super Mario World")).put("has_state", true).put("states", states));
        idle(100);
        assertNotNull(GameMenu.visibleView());
        ServerLink.get().onServerEvent(nav("down"));
        ServerLink.get().onServerEvent(nav("down"));
        assertEquals("load", GameMenu.selectedAction());
        ServerLink.get().onServerEvent(nav("a"));
        assertTrue(GameMenu.inStatesMode());
        // B geht zurück ins Menü, nochmal hinein, zweiten Spielstand laden
        ServerLink.get().onServerEvent(nav("b"));
        assertFalse(GameMenu.inStatesMode());
        assertEquals("load", GameMenu.selectedAction());
        ServerLink.get().onServerEvent(nav("a"));
        ServerLink.get().onServerEvent(nav("right"));
        ServerLink.get().onServerEvent(nav("a"));
        waitFor(() -> bodies.stream().anyMatch(b -> b.contains("\"load\"") && b.contains("\"slot\":3")), "Slot geladen");
        waitFor(() -> GameMenu.visibleView() == null, "Menü zu");
        // Akku-Warnung erscheint auch ohne Menü und verschwindet wieder
        ServerLink.get().onServerEvent(new JSONObject().put("type", "battery_low").put("name", "DualSense")
                .put("battery", 12).put("pad", 1));
        assertNotNull(GameMenu.noticeView());
        idle(6600);
        assertNull(GameMenu.noticeView());
    }

    @Test
    public void setupScreenInflates() {
        ActivityController<SetupActivity> c = Robolectric.buildActivity(SetupActivity.class).setup();
        TextView text = c.get().findViewById(R.id.rh_setup_text);
        assertNotNull(text);
        c.pause().stop().destroy();
    }
}
