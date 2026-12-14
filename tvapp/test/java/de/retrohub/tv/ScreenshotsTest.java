package de.retrohub.tv;

import static org.junit.Assert.assertNotNull;

import android.app.Activity;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.view.KeyEvent;
import android.view.View;
import android.view.ViewGroup;

import com.limelight.R;

import org.json.JSONObject;
import org.junit.After;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.android.controller.ActivityController;
import org.robolectric.annotation.Config;
import org.robolectric.annotation.GraphicsMode;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;

/**
 * Bildschirmfotos der neuen Ansichten in Fire-TV-Auflösung (echte Grafik, Robolectric NATIVE).
 * Landen in app/build/screenshots und als Artefakt im CI – zum Anschauen, ohne Fernseher.
 */
@RunWith(RobolectricTestRunner.class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = 34, qualifiers = "w960dp-h540dp-land-xhdpi")
public class ScreenshotsTest {
    private final LauncherActivityTest h = new LauncherActivityTest();

    @Before
    public void startServer() throws IOException {
        h.startServer();
    }

    @After
    public void stopServer() throws IOException {
        h.stopServer();
    }

    static void shot(Activity a, String name) throws IOException {
        LauncherActivityTest.idle(400);
        View root = a.getWindow().getDecorView();
        Bitmap bmp = Bitmap.createBitmap(root.getWidth(), root.getHeight(), Bitmap.Config.ARGB_8888);
        root.draw(new Canvas(bmp));
        File dir = new File("build/screenshots");
        dir.mkdirs();
        try (FileOutputStream out = new FileOutputStream(new File(dir, name + ".png"))) {
            bmp.compress(Bitmap.CompressFormat.PNG, 100, out);
        }
        // klein als JPEG fürs CI-Protokoll
        Bitmap small = Bitmap.createScaledBitmap(bmp, bmp.getWidth() / 2, bmp.getHeight() / 2, true);
        try (FileOutputStream out = new FileOutputStream(new File(dir, name + ".jpg"))) {
            small.compress(Bitmap.CompressFormat.JPEG, 80, out);
        }
    }

    @Test
    public void searchKeyboard() throws Exception {
        LauncherActivity a = h.start();
        LauncherActivityTest.press(a, KeyEvent.KEYCODE_BUTTON_X);
        a.keyboard().type("m");
        a.keyboard().type("a");
        a.keyboard().type("r");
        a.keyboard().move(View.FOCUS_DOWN);
        a.keyboard().move(View.FOCUS_RIGHT);
        LauncherActivityTest.idle(400);
        shot(a, "1_suche_tastatur");
    }

    @Test
    public void homeWithScene() throws Exception {
        LauncherActivity a = h.start();
        LauncherActivityTest.waitFor(() -> a.hero().bitmap() != null, "Spielbild");
        LauncherActivityTest.idle(600);
        shot(a, "0_startseite_spielbild");
    }

    @Test
    public void gameMenuStates() throws Exception {
        LauncherActivity a = h.start();
        long now = System.currentTimeMillis() / 1000;
        org.json.JSONArray states = new org.json.JSONArray()
                .put(new JSONObject().put("slot", 4).put("time", now - 60).put("thumb", true).put("v", 1))
                .put(new JSONObject().put("slot", 3).put("time", now - 90000).put("thumb", true).put("v", 2))
                .put(new JSONObject().put("slot", 0).put("time", now - 400000).put("thumb", true).put("v", 3));
        ServerLink.get().onServerEvent(new JSONObject().put("type", "overlay").put("open", true)
                .put("game", new JSONObject().put("title", "Super Mario World")).put("has_state", true).put("states", states));
        LauncherActivityTest.idle(200);
        ServerLink.get().onServerEvent(LauncherActivityTest.nav("down"));
        ServerLink.get().onServerEvent(LauncherActivityTest.nav("down"));
        ServerLink.get().onServerEvent(LauncherActivityTest.nav("a"));
        ServerLink.get().onServerEvent(LauncherActivityTest.nav("right"));
        LauncherActivityTest.idle(800);
        shot(a, "2b_spielstand_waehlen");
        ServerLink.get().onServerEvent(LauncherActivityTest.nav("b"));
        ServerLink.get().onServerEvent(LauncherActivityTest.nav("b"));
        LauncherActivityTest.waitFor(() -> GameMenu.visibleView() == null, "Menü zu");
        ServerLink.get().onServerEvent(new JSONObject().put("type", "battery_low").put("name", "DualSense")
                .put("battery", 12).put("pad", 1));
        LauncherActivityTest.idle(300);
        shot(a, "2c_akku_warnung");
        LauncherActivityTest.idle(7000);
    }

    @Test
    public void gameMenu() throws Exception {
        LauncherActivity a = h.start();
        ServerLink.get().onServerEvent(new JSONObject().put("type", "controllers")
                .put("list", LauncherActivityTest.controllers().getJSONArray("controllers")));
        ServerLink.get().onServerEvent(new JSONObject().put("type", "overlay").put("open", true)
                .put("game", new JSONObject().put("id", "000000000002").put("title", "Super Mario World"))
                .put("has_state", true));
        LauncherActivityTest.idle(300);
        ServerLink.get().onServerEvent(LauncherActivityTest.nav("down"));
        ServerLink.get().onServerEvent(new JSONObject().put("type", "overlay_msg").put("text", "Spielstand gespeichert"));
        shot(a, "2_menue_im_spiel");
        // Spiel beenden: Nachfrage
        ServerLink.get().onServerEvent(LauncherActivityTest.nav("down"));
        ServerLink.get().onServerEvent(LauncherActivityTest.nav("down"));
        ServerLink.get().onServerEvent(LauncherActivityTest.nav("down"));
        ServerLink.get().onServerEvent(LauncherActivityTest.nav("a"));
        LauncherActivityTest.idle(300);
        shot(a, "2d_wirklich_beenden");
        ServerLink.get().onServerEvent(LauncherActivityTest.nav("b"));
        ServerLink.get().onServerEvent(LauncherActivityTest.nav("b"));
        LauncherActivityTest.waitFor(() -> GameMenu.visibleView() == null, "Menü zu");
    }

    @Test
    public void controllers() throws Exception {
        h.start();
        ActivityController<ControllersActivity> c = Robolectric.buildActivity(ControllersActivity.class).setup();
        ControllersActivity a = c.get();
        final ViewGroup list = a.findViewById(R.id.rh_ctrl_list);
        LauncherActivityTest.waitFor(() -> list.findViewWithTag("a0:ab:51:11:22:33") != null, "Liste");
        View pad = list.findViewWithTag("a0:ab:51:11:22:33");
        pad.requestFocusFromTouch();
        pad.requestFocus();
        shot(a, "3_controller_liste");
        pad.performClick();
        ViewGroup detail = a.findViewById(R.id.rh_ctrl_detail);
        View dz = detail.findViewWithTag("deadzone");
        assertNotNull(dz);
        dz.requestFocus();
        shot(a, "4_controller_einstellungen");
        View remap = detail.findViewWithTag("remap");
        remap.requestFocus();
        remap.performClick();
        LauncherActivityTest.idle(200);
        View cross = detail.findViewWithTag("map_a");
        cross.requestFocus();
        a.dispatchKeyEvent(new KeyEvent(KeyEvent.ACTION_DOWN, KeyEvent.KEYCODE_DPAD_RIGHT));
        shot(a, "5_tastenbelegung");
        a.dispatchKeyEvent(new KeyEvent(KeyEvent.ACTION_UP, KeyEvent.KEYCODE_BACK));
        a.dispatchKeyEvent(new KeyEvent(KeyEvent.ACTION_UP, KeyEvent.KEYCODE_BACK));
        View pair = list.findViewWithTag(ControllersActivity.TAG_PAIR);
        pair.requestFocus();
        pair.performClick();
        LauncherActivityTest.waitFor(() -> h.requests.contains("POST /api/tv/controllers/pairing"), "Koppeln");
        LauncherActivityTest.idle(600);
        shot(a, "6_koppeln");
        c.pause().stop().destroy();
    }
}
