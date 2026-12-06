package de.retrohub.tv;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertTrue;

import android.content.Context;
import android.os.Looper;
import android.view.KeyEvent;
import android.view.View;
import android.view.ViewGroup;
import android.widget.EditText;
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
    private final List<String> requests = new CopyOnWriteArrayList<>();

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
        for (int i = 0; i < length; i++) {
            if (in.read() < 0) {
                break;
            }
        }
        requests.add(method + " " + path);
        String body;
        int code = 200;
        try {
            if (path.equals("/api/tv/library")) {
                body = library().toString();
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
                    .put("c", 0));
        }
        return new JSONObject().put("version", "0.3.0").put("systems", systems).put("games", games)
                .put("session", new JSONObject().put("state", "idle"));
    }

    private static void idle(long ms) {
        ShadowLooper looper = Shadow.extract(Looper.getMainLooper());
        looper.idleFor(ms, TimeUnit.MILLISECONDS);
    }

    private static void waitFor(java.util.function.BooleanSupplier cond, String what) throws InterruptedException {
        for (int i = 0; i < 100; i++) {
            idle(50);
            if (cond.getAsBoolean()) {
                return;
            }
            Thread.sleep(30);
        }
        throw new AssertionError("Zeitüberschreitung: " + what);
    }

    private static void press(LauncherActivity a, int keyCode) {
        a.dispatchKeyEvent(new KeyEvent(KeyEvent.ACTION_DOWN, keyCode));
        a.dispatchKeyEvent(new KeyEvent(KeyEvent.ACTION_UP, keyCode));
        idle(250);
    }

    private static View focus(LauncherActivity a) {
        return a.getWindow().getDecorView().findFocus();
    }

    private static String title(LauncherActivity a) {
        return ((TextView) a.findViewById(R.id.rh_title)).getText().toString();
    }

    private LauncherActivity start() throws InterruptedException {
        ActivityController<LauncherActivity> c = Robolectric.buildActivity(LauncherActivity.class).setup();
        final LauncherActivity a = c.get();
        final VerticalGridView grid = a.findViewById(R.id.rh_grid);
        waitFor(() -> grid.getAdapter() != null && grid.getAdapter().getItemCount() == TITLES.length, "Bibliothek geladen");
        try {
            waitFor(() -> grid.getChildCount() > 0, "Raster ausgelegt");
        } catch (AssertionError e) {
            throw new AssertionError(e.getMessage() + " – Raster " + grid.getWidth() + "x" + grid.getHeight()
                    + ", Kinder " + grid.getChildCount() + ", Fokus " + a.getCurrentFocus()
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
    public void searchFiltersGrid() throws Exception {
        LauncherActivity a = start();
        EditText search = a.findViewById(R.id.rh_search);
        search.setText("mario");
        idle(400);
        VerticalGridView grid = a.findViewById(R.id.rh_grid);
        assertEquals(4, grid.getAdapter().getItemCount());
        assertEquals("Mario Kart 64", title(a));
        search.setText("n64 mario");
        idle(400);
        assertTrue(grid.getAdapter().getItemCount() >= 1);
        search.setText("xyz");
        idle(400);
        assertEquals(0, grid.getAdapter().getItemCount());
        assertEquals(View.VISIBLE, a.findViewById(R.id.rh_empty).getVisibility());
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
    public void setupScreenInflates() {
        ActivityController<SetupActivity> c = Robolectric.buildActivity(SetupActivity.class).setup();
        TextView text = c.get().findViewById(R.id.rh_setup_text);
        assertNotNull(text);
        c.pause().stop().destroy();
    }
}
