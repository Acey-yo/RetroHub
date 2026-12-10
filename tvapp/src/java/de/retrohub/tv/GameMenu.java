package de.retrohub.tv;

import android.app.Activity;
import android.app.Application;
import android.content.Context;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.LayoutInflater;
import android.view.View;
import android.view.ViewGroup;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;

import com.limelight.Game;
import com.limelight.R;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * RetroHub-Menü im Spiel. Die PS-Taste (kurz, allein) meldet der Server als Ereignis „overlay“;
 * das Spiel ist dann pausiert und der Controller steuert nur noch dieses Menü (Navigation über
 * den Server). Liegt als Ebene über der gerade sichtbaren Ansicht – meist dem Moonlight-Stream.
 */
final class GameMenu implements NavSocket.Listener, Application.ActivityLifecycleCallbacks {
    private static GameMenu instance;

    private static final String A_CLOSE = "close";
    private static final String A_SAVE = "save";
    private static final String A_LOAD = "load";
    private static final String A_MENU = "menu";
    private static final String A_QUIT = "quit";

    private final Handler ui = new Handler(Looper.getMainLooper());
    private final ExecutorService io = Executors.newSingleThreadExecutor();

    private Application app;
    private Activity current;
    private boolean streamHeld;
    private boolean open;
    private JSONObject state = new JSONObject();
    private List<Controllers.Item> controllers = new ArrayList<>();

    // sichtbare Ebene
    private Root view;
    private View focusBefore;
    private LinearLayout actionsBox;
    private LinearLayout ctrlBox;
    private TextView status;
    private final List<String> actions = new ArrayList<>();
    private final List<TextView> actionViews = new ArrayList<>();
    private int selected;
    private boolean quitArmed;
    private boolean busy;

    private GameMenu() {}

    static void install(Application app) {
        if (instance == null) {
            instance = new GameMenu();
            ServerLink.get().addListener(instance);
        }
        if (instance.app != app) {
            if (instance.app != null) {
                instance.app.unregisterActivityLifecycleCallbacks(instance);
            }
            instance.app = app;
            app.registerActivityLifecycleCallbacks(instance);
        }
    }

    /** Für Tests: die gerade angezeigte Ebene (oder null). */
    static View visibleView() {
        return instance == null ? null : instance.view;
    }

    static String selectedAction() {
        return instance == null || instance.actions.isEmpty() ? null : instance.actions.get(instance.selected);
    }

    /** Ist das Menü gerade offen? Dann gehört die Controller-Navigation ihm. */
    static boolean isOpen() {
        return instance != null && instance.open;
    }

    // ------------------------------------------------------------------ Server
    @Override
    public void onServerEvent(JSONObject ev) {
        String type = ev.optString("type");
        if ("overlay".equals(type)) {
            if (ev.optBoolean("open")) {
                state = ev;
                open = true;
                show();
            } else {
                open = false;
                hide();
            }
        } else if ("overlay_msg".equals(type)) {
            setStatus(ev.optString("text"));
        } else if ("controllers".equals(type)) {
            if (ev.has("list")) {
                controllers = Controllers.parse(ev.optJSONArray("list"));
                renderControllers();
            }
        } else if ("nav".equals(type) && view != null) {
            handleNav(ev.optString("action"));
        } else if ("session".equals(type) && open && !"playing".equals(ev.optString("state"))) {
            open = false;
            hide();
        }
    }

    @Override
    public void onSocketState(boolean connected) {
        // nach einem Abbruch schickt der Server den Zustand beim Verbinden erneut
    }

    // ------------------------------------------------------------------ Lebenszyklus der Ansichten
    @Override
    public void onActivityResumed(Activity a) {
        current = a;
        if (a instanceof Game && !streamHeld) {
            // während des Streams die Verbindung halten, sonst käme das Menü nicht an
            streamHeld = true;
            ServerLink.get().retain();
        }
        if (open && view == null) {
            show();
        }
    }

    @Override
    public void onActivityPaused(Activity a) {
        if (view != null && view.getContext() == a) {
            detach();
        }
        if (current == a) {
            current = null;
        }
        if (a instanceof Game && streamHeld) {
            streamHeld = false;
            ServerLink.get().release();
        }
    }

    @Override
    public void onActivityCreated(Activity a, Bundle b) {
    }

    @Override
    public void onActivityStarted(Activity a) {
    }

    @Override
    public void onActivityStopped(Activity a) {
    }

    @Override
    public void onActivitySaveInstanceState(Activity a, Bundle b) {
    }

    @Override
    public void onActivityDestroyed(Activity a) {
    }

    // ------------------------------------------------------------------ Anzeigen
    private void show() {
        if (current == null || current.isFinishing()) {
            return;
        }
        boolean fresh = view == null;
        if (fresh) {
            attach(current);
        }
        JSONObject game = state.optJSONObject("game");
        ((TextView) view.findViewById(R.id.rh_gm_title)).setText(game != null ? game.optString("title") : "");
        buildActions(state.optBoolean("has_state"));
        renderControllers();
        if (fresh) {
            setStatus("");
            send(A_SHOWN, null);
            refreshControllers();
        }
    }

    private static final String A_SHOWN = "shown";

    private void attach(Activity a) {
        Fonts.init(a);
        ViewGroup content = a.findViewById(android.R.id.content);
        view = new Root(a);
        LayoutInflater.from(a).inflate(R.layout.rh_game_menu, view, true);
        Fonts.applyText(view);
        Fonts.display((TextView) view.findViewById(R.id.rh_gm_title));
        actionsBox = view.findViewById(R.id.rh_gm_actions);
        ctrlBox = view.findViewById(R.id.rh_gm_ctrls);
        status = view.findViewById(R.id.rh_gm_status);
        focusBefore = a.getWindow().getDecorView().findFocus();
        content.addView(view, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT));
        view.setFocusable(true);
        view.setFocusableInTouchMode(true);
        view.requestFocus();
        view.setAlpha(0f);
        view.animate().alpha(1f).setDuration(140).start();
        selected = 0;
        quitArmed = false;
    }

    private void hide() {
        detach();
    }

    private void detach() {
        if (view == null) {
            return;
        }
        ViewGroup parent = (ViewGroup) view.getParent();
        if (parent != null) {
            parent.removeView(view);
        }
        view = null;
        actionViews.clear();
        if (focusBefore != null && focusBefore.isAttachedToWindow()) {
            focusBefore.requestFocus();
        }
        focusBefore = null;
        ui.removeCallbacks(disarmQuit);
    }

    private void buildActions(boolean hasState) {
        String keep = actions.isEmpty() ? null : actions.get(Math.min(selected, actions.size() - 1));
        actions.clear();
        actionViews.clear();
        actionsBox.removeAllViews();
        addAction(A_CLOSE, view.getContext().getString(R.string.rh_gm_resume), true);
        addAction(A_SAVE, view.getContext().getString(R.string.rh_gm_save), true);
        addAction(A_LOAD, view.getContext().getString(hasState ? R.string.rh_gm_load : R.string.rh_gm_load_none), hasState);
        addAction(A_MENU, view.getContext().getString(R.string.rh_gm_retroarch), true);
        addAction(A_QUIT, view.getContext().getString(quitArmed ? R.string.rh_gm_quit_confirm : R.string.rh_gm_quit), true);
        int idx = keep == null ? 0 : actions.indexOf(keep);
        select(idx < 0 || !actionViews.get(idx).isEnabled() ? 0 : idx);
    }

    private void addAction(final String key, String label, boolean enabled) {
        Context c = view.getContext();
        float d = c.getResources().getDisplayMetrics().density;
        TextView b = new TextView(c);
        b.setText(label);
        b.setTypeface(Fonts.bold());
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 17);
        b.setTextColor(c.getResources().getColorStateList(R.color.rh_sel_text));
        b.setBackgroundResource(R.drawable.rh_key_bg);
        b.setGravity(Gravity.CENTER_VERTICAL);
        b.setPadding((int) (18 * d), 0, (int) (18 * d), 0);
        b.setSingleLine(true);
        b.setEnabled(enabled);
        b.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                select(actions.indexOf(key));
                activate();
            }
        });
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, (int) (46 * d));
        lp.topMargin = actions.isEmpty() ? 0 : (int) (8 * d);
        actionsBox.addView(b, lp);
        actions.add(key);
        actionViews.add(b);
    }

    private void select(int idx) {
        if (actionViews.isEmpty()) {
            return;
        }
        selected = Math.max(0, Math.min(actionViews.size() - 1, idx));
        for (int i = 0; i < actionViews.size(); i++) {
            actionViews.get(i).setSelected(i == selected);
        }
    }

    private void move(int step) {
        int i = selected;
        do {
            i += step;
        } while (i >= 0 && i < actionViews.size() && !actionViews.get(i).isEnabled());
        if (i >= 0 && i < actionViews.size()) {
            if (quitArmed && !A_QUIT.equals(actions.get(i))) {
                disarmQuit.run();
            }
            select(i);
        }
    }

    private final Runnable disarmQuit = new Runnable() {
        @Override
        public void run() {
            if (quitArmed) {
                quitArmed = false;
                if (view != null) {
                    buildActions(state.optBoolean("has_state"));
                }
            }
        }
    };

    private void activate() {
        if (busy || actions.isEmpty()) {
            return;
        }
        String key = actions.get(selected);
        if (A_QUIT.equals(key) && !quitArmed) {
            quitArmed = true;
            buildActions(state.optBoolean("has_state"));
            ui.removeCallbacks(disarmQuit);
            ui.postDelayed(disarmQuit, 4000);
            return;
        }
        if (A_SAVE.equals(key)) {
            setStatus(view.getContext().getString(R.string.rh_gm_saving));
        }
        send(key, key);
    }

    private void handleNav(String action) {
        switch (action) {
            case "up":
                move(-1);
                break;
            case "down":
                move(1);
                break;
            case "a":
                activate();
                break;
            case "b":
            case "home":
            case "start":
                send(A_CLOSE, A_CLOSE);
                break;
            default:
                break;
        }
    }

    private void setStatus(String text) {
        if (status != null) {
            status.setText(text == null ? "" : text);
        }
    }

    // ------------------------------------------------------------------ Controller und Akku
    private void refreshControllers() {
        io.execute(new Runnable() {
            @Override
            public void run() {
                try {
                    final JSONObject res = Api.get("/api/tv/controllers", 4000);
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            controllers = Controllers.parse(res.optJSONArray("controllers"));
                            renderControllers();
                        }
                    });
                } catch (IOException ignored) {
                    // Liste kommt dann mit dem nächsten Status
                }
            }
        });
    }

    private void renderControllers() {
        if (view == null) {
            return;
        }
        ctrlBox.removeAllViews();
        Context c = view.getContext();
        float d = c.getResources().getDisplayMetrics().density;
        int shownCount = 0;
        for (Controllers.Item it : controllers) {
            if (!it.connected) {
                continue;
            }
            shownCount++;
            LinearLayout row = new LinearLayout(c);
            row.setOrientation(LinearLayout.HORIZONTAL);
            row.setGravity(Gravity.CENTER_VERTICAL);
            row.setPadding(0, (int) (6 * d), 0, (int) (6 * d));
            LinearLayout texts = new LinearLayout(c);
            texts.setOrientation(LinearLayout.VERTICAL);
            TextView name = new TextView(c);
            name.setText(it.name);
            name.setTypeface(Fonts.bold());
            name.setTextSize(TypedValue.COMPLEX_UNIT_SP, 16);
            name.setTextColor(0xFFFFFFFF);
            name.setSingleLine(true);
            TextView sub = new TextView(c);
            sub.setText(it.pad > 0 ? c.getString(R.string.rh_ctrl_player, it.pad) : c.getString(R.string.rh_ctrl_no_slot));
            sub.setTypeface(Fonts.text());
            sub.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
            sub.setTextColor(0xC2FFFFFF);
            texts.addView(name);
            texts.addView(sub);
            row.addView(texts, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1));
            BatteryView bat = new BatteryView(c);
            bat.setPercent(it.battery);
            row.addView(bat);
            TextView pct = new TextView(c);
            pct.setText(Controllers.batteryText(it.battery));
            pct.setTypeface(Fonts.text());
            pct.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
            pct.setTextColor(0xFFFFFFFF);
            pct.setGravity(Gravity.END);
            LinearLayout.LayoutParams pp = new LinearLayout.LayoutParams((int) (52 * d), ViewGroup.LayoutParams.WRAP_CONTENT);
            pp.leftMargin = (int) (8 * d);
            row.addView(pct, pp);
            ctrlBox.addView(row);
        }
        if (shownCount == 0) {
            TextView none = new TextView(c);
            none.setText(R.string.rh_ctrl_none_connected);
            none.setTypeface(Fonts.text());
            none.setTextColor(0x85FFFFFF);
            none.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
            ctrlBox.addView(none);
        }
    }

    // ------------------------------------------------------------------ Aktionen
    private void send(final String action, final String shownAs) {
        if (shownAs != null) {
            busy = true;
        }
        io.execute(new Runnable() {
            @Override
            public void run() {
                JSONObject res = null;
                String error = null;
                try {
                    res = Api.post("/api/tv/overlay", new JSONObject().put("action", action), 8000);
                } catch (IOException e) {
                    error = e.getMessage();
                } catch (JSONException e) {
                    error = e.getMessage();
                }
                final JSONObject result = res;
                final String err = error;
                ui.post(new Runnable() {
                    @Override
                    public void run() {
                        if (shownAs != null) {
                            busy = false;
                        }
                        if (view == null) {
                            return;
                        }
                        if (err != null && shownAs != null) {
                            setStatus(view.getContext().getString(R.string.rh_err_server));
                            return;
                        }
                        if (result == null) {
                            return;
                        }
                        String msg = result.optString("message", "");
                        if (!msg.isEmpty()) {
                            setStatus(msg);
                        }
                        if (result.has("open") && !result.optBoolean("open")) {
                            open = false;
                            hide();
                        } else if (A_SAVE.equals(action) && result.optBoolean("has_state")) {
                            try {
                                state.put("has_state", true);
                            } catch (JSONException ignored) {
                                // bleibt deaktiviert
                            }
                            buildActions(true);
                        }
                    }
                });
            }
        });
    }

    /** Wurzel der Ebene: nimmt die Tasten der Fernbedienung, solange das Menü offen ist. */
    private final class Root extends FrameLayout {
        Root(Context c) {
            super(c);
            setClickable(true);
        }

        @Override
        public boolean dispatchKeyEvent(KeyEvent e) {
            boolean up = e.getAction() == KeyEvent.ACTION_UP;
            boolean down = e.getAction() == KeyEvent.ACTION_DOWN;
            switch (e.getKeyCode()) {
                case KeyEvent.KEYCODE_DPAD_UP:
                    if (down) {
                        move(-1);
                    }
                    return true;
                case KeyEvent.KEYCODE_DPAD_DOWN:
                    if (down) {
                        move(1);
                    }
                    return true;
                case KeyEvent.KEYCODE_DPAD_CENTER:
                case KeyEvent.KEYCODE_ENTER:
                case KeyEvent.KEYCODE_NUMPAD_ENTER:
                case KeyEvent.KEYCODE_BUTTON_A:
                    if (up) {
                        activate();
                    }
                    return true;
                case KeyEvent.KEYCODE_BACK:
                case KeyEvent.KEYCODE_BUTTON_B:
                case KeyEvent.KEYCODE_ESCAPE:
                case KeyEvent.KEYCODE_MENU:
                    if (up) {
                        send(A_CLOSE, A_CLOSE);
                    }
                    return true;
                case KeyEvent.KEYCODE_HOME:
                case KeyEvent.KEYCODE_VOLUME_UP:
                case KeyEvent.KEYCODE_VOLUME_DOWN:
                case KeyEvent.KEYCODE_VOLUME_MUTE:
                    return super.dispatchKeyEvent(e);
                default:
                    return true;
            }
        }
    }
}
