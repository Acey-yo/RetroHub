package de.retrohub.tv;

import android.app.Activity;
import android.app.Application;
import android.content.Context;
import android.graphics.Rect;
import android.graphics.drawable.BitmapDrawable;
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
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import com.limelight.Game;
import com.limelight.R;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Calendar;
import java.util.Date;
import java.util.List;
import java.util.Locale;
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
    private ScrollView scroll;
    private LinearLayout body;
    private LinearLayout actionsBox;
    private LinearLayout ctrlBox;
    private LinearLayout statesBox;
    private TextView status;
    private TextView hint;
    // Spielstand wählen
    private boolean statesMode;
    private int stateSel;
    private final List<View> stateViews = new ArrayList<>();
    // Hinweis „Akku fast leer“
    private View notice;
    private final List<String> actions = new ArrayList<>();
    private final List<TextView> actionViews = new ArrayList<>();
    private int selected;
    private boolean busy;
    // Nachfrage „Spiel wirklich beenden?“ (0 = Beenden, 1 = Abbrechen)
    private View confirm;
    private final List<TextView> confirmViews = new ArrayList<>();
    private int confirmSel;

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

    /** Für Tests: ist die Nachfrage „Spiel wirklich beenden?“ zu sehen? */
    static boolean inQuitConfirm() {
        return instance != null && instance.confirm != null;
    }

    /** Für Tests: 0 = „Beenden“ gewählt, 1 = „Abbrechen“. */
    static int quitConfirmSelection() {
        return instance == null ? -1 : instance.confirmSel;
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
        } else if ("battery_low".equals(type)) {
            showBatteryLow(ev);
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
        if (notice != null && notice.getContext() == a) {
            removeNotice();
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
        if (statesMode && stateCount() == 0) {
            leaveStates();
        }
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
        scroll = view.findViewById(R.id.rh_gm_scroll);
        scroll.setFocusable(false);
        body = view.findViewById(R.id.rh_gm_body);
        actionsBox = view.findViewById(R.id.rh_gm_actions);
        ctrlBox = view.findViewById(R.id.rh_gm_ctrls);
        statesBox = view.findViewById(R.id.rh_gm_states);
        status = view.findViewById(R.id.rh_gm_status);
        hint = view.findViewById(R.id.rh_gm_hint);
        statesMode = false;
        focusBefore = a.getWindow().getDecorView().findFocus();
        content.addView(view, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT));
        view.setFocusable(true);
        view.setFocusableInTouchMode(true);
        view.requestFocus();
        view.setAlpha(0f);
        view.animate().alpha(1f).setDuration(140).start();
        selected = 0;
        confirm = null;
        confirmViews.clear();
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
        stateViews.clear();
        statesMode = false;
        confirm = null;
        confirmViews.clear();
        if (focusBefore != null && focusBefore.isAttachedToWindow()) {
            focusBefore.requestFocus();
        }
        focusBefore = null;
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
        addAction(A_QUIT, view.getContext().getString(R.string.rh_gm_quit), true);
        int idx = keep == null ? 0 : actions.indexOf(keep);
        select(idx < 0 || !actionViews.get(idx).isEnabled() ? 0 : idx);
    }

    private void addAction(final String key, String label, boolean enabled) {
        Context c = view.getContext();
        float d = c.getResources().getDisplayMetrics().density;
        TextView b = new TextView(c);
        b.setText(label);
        b.setTypeface(Fonts.bold());
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 16);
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
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, (int) (42 * d));
        lp.topMargin = actions.isEmpty() ? 0 : (int) (6 * d);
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
        reveal(actionViews.get(selected));
    }

    /** Gewählten Eintrag ins Bild scrollen (wenn das Menü größer als der Bildschirm ist). */
    private static void reveal(final View v) {
        v.post(new Runnable() {
            @Override
            public void run() {
                int pad = (int) (28 * v.getResources().getDisplayMetrics().density);
                v.requestRectangleOnScreen(new Rect(0, -pad, v.getWidth(), v.getHeight() + pad), false);
            }
        });
    }

    private void move(int step) {
        int i = selected;
        do {
            i += step;
        } while (i >= 0 && i < actionViews.size() && !actionViews.get(i).isEnabled());
        if (i >= 0 && i < actionViews.size()) {
            select(i);
        }
    }

    private void activate() {
        if (busy || actions.isEmpty()) {
            return;
        }
        String key = actions.get(selected);
        if (A_QUIT.equals(key)) {
            showQuitConfirm();
            return;
        }
        if (A_SAVE.equals(key)) {
            setStatus(view.getContext().getString(R.string.rh_gm_saving));
        }
        if (A_LOAD.equals(key) && stateCount() > 0) {
            enterStates();
            return;
        }
        send(key, key);
    }

    // ------------------------------------------------------------------ Spiel wirklich beenden?
    private void showQuitConfirm() {
        if (view == null || confirm != null) {
            return;
        }
        Context c = view.getContext();
        float d = c.getResources().getDisplayMetrics().density;
        FrameLayout dim = new FrameLayout(c);
        dim.setBackgroundColor(0xB3000000);
        dim.setClickable(true);
        LinearLayout card = new LinearLayout(c);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setBackgroundResource(R.drawable.rh_dialog);
        card.setPadding((int) (28 * d), (int) (22 * d), (int) (28 * d), (int) (18 * d));

        TextView title = new TextView(c);
        title.setText(R.string.rh_gm_quit_title);
        Fonts.display(title);
        title.setTextSize(TypedValue.COMPLEX_UNIT_SP, 22);
        title.setTextColor(0xFFFFFFFF);
        card.addView(title);

        TextView text = new TextView(c);
        text.setText(state.optBoolean("autosave", true) ? R.string.rh_gm_quit_autosave : R.string.rh_gm_quit_lost);
        text.setTypeface(Fonts.text());
        text.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15);
        text.setTextColor(0xC2FFFFFF);
        LinearLayout.LayoutParams tp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT);
        tp.topMargin = (int) (6 * d);
        card.addView(text, tp);

        LinearLayout row = new LinearLayout(c);
        row.setOrientation(LinearLayout.HORIZONTAL);
        confirmViews.clear();
        int[] labels = {R.string.rh_gm_quit_yes, R.string.rh_gm_quit_no};
        for (int i = 0; i < labels.length; i++) {
            final int idx = i;
            TextView b = new TextView(c);
            b.setText(labels[i]);
            b.setTypeface(Fonts.bold());
            b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 16);
            b.setTextColor(c.getResources().getColorStateList(R.color.rh_sel_text));
            b.setBackgroundResource(R.drawable.rh_key_bg);
            b.setGravity(Gravity.CENTER);
            b.setSingleLine(true);
            b.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    selectConfirm(idx);
                    chooseConfirm();
                }
            });
            LinearLayout.LayoutParams bp = new LinearLayout.LayoutParams(0, (int) (44 * d), 1);
            if (i > 0) {
                bp.leftMargin = (int) (10 * d);
            }
            row.addView(b, bp);
            confirmViews.add(b);
        }
        LinearLayout.LayoutParams rp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT);
        rp.topMargin = (int) (18 * d);
        card.addView(row, rp);

        TextView keys = new TextView(c);
        keys.setText(R.string.rh_gm_quit_hint);
        keys.setTypeface(Fonts.text());
        keys.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
        keys.setTextColor(c.getResources().getColor(R.color.rh_text_3));
        LinearLayout.LayoutParams kp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT);
        kp.topMargin = (int) (10 * d);
        card.addView(keys, kp);

        dim.addView(card, new FrameLayout.LayoutParams((int) (470 * d), ViewGroup.LayoutParams.WRAP_CONTENT,
                Gravity.CENTER));
        view.addView(dim, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT));
        dim.setAlpha(0f);
        dim.animate().alpha(1f).setDuration(120).start();
        confirm = dim;
        selectConfirm(0);
    }

    private void selectConfirm(int idx) {
        confirmSel = Math.max(0, Math.min(confirmViews.size() - 1, idx));
        for (int i = 0; i < confirmViews.size(); i++) {
            confirmViews.get(i).setSelected(i == confirmSel);
        }
    }

    private void chooseConfirm() {
        if (busy || confirm == null) {
            return;
        }
        if (confirmSel == 1) {
            closeQuitConfirm();
            return;
        }
        confirmViews.get(0).setText(R.string.rh_gm_quitting);
        send(A_QUIT, A_QUIT);
    }

    private void closeQuitConfirm() {
        if (confirm == null) {
            return;
        }
        if (view != null) {
            view.removeView(confirm);
        }
        confirm = null;
        confirmViews.clear();
        int i = actions.indexOf(A_QUIT);
        if (i >= 0) {
            select(i);
        }
    }

    // ------------------------------------------------------------------ Spielstand wählen
    private int stateCount() {
        JSONArray arr = state.optJSONArray("states");
        return arr == null ? 0 : Math.min(3, arr.length());
    }

    private void enterStates() {
        statesMode = true;
        body.setVisibility(View.GONE);
        statesBox.setVisibility(View.VISIBLE);
        hint.setText(R.string.rh_gm_states_hint);
        setStatus("");
        buildStates();
        selectState(0);
    }

    private void leaveStates() {
        statesMode = false;
        if (view == null) {
            return;
        }
        statesBox.setVisibility(View.GONE);
        body.setVisibility(View.VISIBLE);
        hint.setText(R.string.rh_gm_hint);
        int i = actions.indexOf(A_LOAD);
        if (i >= 0) {
            select(i);
        }
    }

    private void buildStates() {
        Context c = view.getContext();
        float d = c.getResources().getDisplayMetrics().density;
        statesBox.removeAllViews();
        stateViews.clear();
        JSONArray arr = state.optJSONArray("states");
        int n = stateCount();
        for (int i = 0; i < n; i++) {
            final JSONObject st = arr.optJSONObject(i);
            if (st == null) {
                continue;
            }
            final int index = stateViews.size();
            LinearLayout card = new LinearLayout(c);
            card.setOrientation(LinearLayout.VERTICAL);
            card.setBackgroundResource(R.drawable.rh_key_bg);
            int pad = (int) (8 * d);
            card.setPadding(pad, pad, pad, pad);
            card.setClickable(true);
            card.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    selectState(index);
                    loadSelectedState();
                }
            });
            final ImageView img = new ImageView(c);
            img.setScaleType(ImageView.ScaleType.CENTER_CROP);
            img.setBackgroundColor(0x33000000);
            img.setImageResource(R.drawable.rh_mark);
            img.setScaleType(st.optBoolean("thumb") ? ImageView.ScaleType.CENTER_CROP : ImageView.ScaleType.CENTER_INSIDE);
            card.addView(img, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, (int) (150 * d)));
            if (st.optBoolean("thumb")) {
                String url = Api.base + "/api/tv/overlay/states/" + st.optInt("slot") + "/thumb?v=" + st.optLong("v");
                ImageLoader.get(c).load(img, url, 480, false, new ImageLoader.Callback() {
                    @Override
                    public void onLoaded(ImageLoader.Entry e, boolean immediate) {
                        BitmapDrawable bd = new BitmapDrawable(img.getResources(), e.bitmap);
                        bd.setFilterBitmap(false);  // Pixel scharf lassen
                        img.setScaleType(ImageView.ScaleType.CENTER_CROP);
                        img.setImageDrawable(bd);
                    }
                });
            }
            TextView when = new TextView(c);
            when.setText(formatTime(c, st.optLong("time") * 1000L));
            when.setTypeface(Fonts.bold());
            when.setTextSize(TypedValue.COMPLEX_UNIT_SP, 16);
            when.setTextColor(c.getResources().getColorStateList(R.color.rh_sel_text));
            when.setDuplicateParentStateEnabled(true);
            when.setPadding(pad / 2, pad, 0, 0);
            card.addView(when);
            TextView sub = new TextView(c);
            sub.setText(index == 0 ? c.getString(R.string.rh_gm_state_newest) : " ");
            sub.setTypeface(Fonts.text());
            sub.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
            sub.setTextColor(c.getResources().getColorStateList(R.color.rh_sel_text));
            sub.setDuplicateParentStateEnabled(true);
            sub.setAlpha(0.8f);
            sub.setPadding(pad / 2, 0, 0, 0);
            card.addView(sub);
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1);
            lp.leftMargin = index == 0 ? 0 : (int) (6 * d);
            lp.rightMargin = (int) (6 * d);
            statesBox.addView(card, lp);
            stateViews.add(card);
        }
        // weniger als drei: Platz rechts frei lassen, Karten nicht strecken
        for (int i = stateViews.size(); i < 3; i++) {
            statesBox.addView(new View(c), new LinearLayout.LayoutParams(0, 1, 1));
        }
    }

    private void selectState(int idx) {
        if (stateViews.isEmpty()) {
            return;
        }
        stateSel = Math.max(0, Math.min(stateViews.size() - 1, idx));
        for (int i = 0; i < stateViews.size(); i++) {
            stateViews.get(i).setSelected(i == stateSel);
        }
        reveal(stateViews.get(stateSel));
    }

    private void loadSelectedState() {
        JSONArray arr = state.optJSONArray("states");
        JSONObject st = arr == null ? null : arr.optJSONObject(stateSel);
        if (st == null || busy) {
            return;
        }
        send(A_LOAD, A_LOAD, st.optInt("slot"));
    }

    /** „Heute, 20:41“, „Gestern, 19:58“ oder „12.12., 18:03“. */
    static String formatTime(Context c, long millis) {
        Calendar then = Calendar.getInstance();
        then.setTimeInMillis(millis);
        Calendar now = Calendar.getInstance();
        String time = new SimpleDateFormat("HH:mm", Locale.GERMAN).format(new Date(millis));
        int days = (now.get(Calendar.YEAR) - then.get(Calendar.YEAR)) * 366
                + now.get(Calendar.DAY_OF_YEAR) - then.get(Calendar.DAY_OF_YEAR);
        if (days == 0) {
            return c.getString(R.string.rh_gm_today, time);
        }
        if (days == 1) {
            return c.getString(R.string.rh_gm_yesterday, time);
        }
        return new SimpleDateFormat("dd.MM., HH:mm", Locale.GERMAN).format(new Date(millis));
    }

    private void handleNav(String action) {
        if (confirm != null) {
            switch (action) {
                case "left":
                case "up":
                    selectConfirm(0);
                    break;
                case "right":
                case "down":
                    selectConfirm(1);
                    break;
                case "a":
                    chooseConfirm();
                    break;
                case "b":
                    closeQuitConfirm();
                    break;
                case "home":
                case "start":
                    send(A_CLOSE, A_CLOSE);
                    break;
                default:
                    break;
            }
            return;
        }
        if (statesMode) {
            switch (action) {
                case "left":
                    selectState(stateSel - 1);
                    break;
                case "right":
                    selectState(stateSel + 1);
                    break;
                case "a":
                    loadSelectedState();
                    break;
                case "b":
                    leaveStates();
                    break;
                case "home":
                case "start":
                    send(A_CLOSE, A_CLOSE);
                    break;
                default:
                    break;
            }
            return;
        }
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

    // ------------------------------------------------------------------ Akku fast leer
    private final Runnable hideNotice = new Runnable() {
        @Override
        public void run() {
            if (notice != null) {
                final View n = notice;
                n.animate().alpha(0f).setDuration(300).withEndAction(new Runnable() {
                    @Override
                    public void run() {
                        if (notice == n) {
                            removeNotice();
                        }
                    }
                }).start();
            }
        }
    };

    /** Kleiner Hinweis oben rechts – auch im laufenden Spiel, ohne es zu unterbrechen. */
    private void showBatteryLow(JSONObject ev) {
        if (current == null || current.isFinishing()) {
            return;
        }
        removeNotice();
        Context c = current;
        Fonts.init(c);
        float d = c.getResources().getDisplayMetrics().density;
        LinearLayout box = new LinearLayout(c);
        box.setOrientation(LinearLayout.HORIZONTAL);
        box.setGravity(Gravity.CENTER_VERTICAL);
        box.setBackgroundResource(R.drawable.rh_glass_dense);
        box.setPadding((int) (18 * d), (int) (12 * d), (int) (20 * d), (int) (12 * d));
        BatteryView bat = new BatteryView(c);
        bat.setPercent(ev.optInt("battery", 0));
        box.addView(bat);
        LinearLayout texts = new LinearLayout(c);
        texts.setOrientation(LinearLayout.VERTICAL);
        texts.setPadding((int) (12 * d), 0, 0, 0);
        TextView t = new TextView(c);
        t.setText(R.string.rh_battery_low);
        t.setTypeface(Fonts.bold());
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, 16);
        t.setTextColor(0xFFFFFFFF);
        TextView sub = new TextView(c);
        int pad = ev.isNull("pad") ? 0 : ev.optInt("pad");
        String who = ev.optString("name", "Controller") + (pad > 0 ? " · " + c.getString(R.string.rh_ctrl_player, pad) : "");
        sub.setText(c.getString(R.string.rh_battery_low_sub, who, ev.optInt("battery", 0)));
        sub.setTypeface(Fonts.text());
        sub.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
        sub.setTextColor(0xC2FFFFFF);
        texts.addView(t);
        texts.addView(sub);
        box.addView(texts);
        FrameLayout.LayoutParams lp = new FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.TOP | Gravity.END);
        lp.topMargin = (int) (24 * d);
        lp.rightMargin = (int) (28 * d);
        ViewGroup content = current.findViewById(android.R.id.content);
        content.addView(box, lp);
        box.setAlpha(0f);
        box.setTranslationY(-12 * d);
        box.animate().alpha(1f).translationY(0).setDuration(220).start();
        notice = box;
        ui.removeCallbacks(hideNotice);
        ui.postDelayed(hideNotice, 6000);
    }

    private void removeNotice() {
        ui.removeCallbacks(hideNotice);
        if (notice != null) {
            ViewGroup parent = (ViewGroup) notice.getParent();
            if (parent != null) {
                parent.removeView(notice);
            }
            notice = null;
        }
    }

    /** Für Tests. */
    static View noticeView() {
        return instance == null ? null : instance.notice;
    }

    static boolean inStatesMode() {
        return instance != null && instance.statesMode;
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
            String who = it.pad > 0 ? c.getString(R.string.rh_ctrl_player, it.pad) : c.getString(R.string.rh_ctrl_no_slot);
            String ch = it.chargeText();
            sub.setText(ch == null ? who : who + " · " + ch);
            sub.setTypeface(Fonts.text());
            sub.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
            sub.setTextColor(0xC2FFFFFF);
            texts.addView(name);
            texts.addView(sub);
            row.addView(texts, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1));
            BatteryView bat = new BatteryView(c);
            bat.setPercent(it.battery);
            bat.setCable(it.onCable());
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
    private void send(String action, String shownAs) {
        send(action, shownAs, -1);
    }

    private void send(final String action, final String shownAs, final int slot) {
        if (shownAs != null) {
            busy = true;
        }
        io.execute(new Runnable() {
            @Override
            public void run() {
                JSONObject res = null;
                String error = null;
                try {
                    JSONObject body = new JSONObject().put("action", action);
                    if (slot >= 0) {
                        body.put("slot", slot);
                    }
                    res = Api.post("/api/tv/overlay", body, 8000);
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
                            closeQuitConfirm();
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
                                if (result.has("states")) {
                                    state.put("states", result.optJSONArray("states"));
                                }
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
            if (confirm != null) {
                switch (e.getKeyCode()) {
                    case KeyEvent.KEYCODE_DPAD_LEFT:
                    case KeyEvent.KEYCODE_DPAD_UP:
                    case KeyEvent.KEYCODE_DPAD_RIGHT:
                    case KeyEvent.KEYCODE_DPAD_DOWN:
                        if (down) {
                            int k = e.getKeyCode();
                            selectConfirm(k == KeyEvent.KEYCODE_DPAD_LEFT || k == KeyEvent.KEYCODE_DPAD_UP ? 0 : 1);
                        }
                        return true;
                    case KeyEvent.KEYCODE_DPAD_CENTER:
                    case KeyEvent.KEYCODE_ENTER:
                    case KeyEvent.KEYCODE_NUMPAD_ENTER:
                    case KeyEvent.KEYCODE_BUTTON_A:
                        if (up) {
                            chooseConfirm();
                        }
                        return true;
                    case KeyEvent.KEYCODE_BACK:
                    case KeyEvent.KEYCODE_BUTTON_B:
                    case KeyEvent.KEYCODE_ESCAPE:
                        if (up) {
                            closeQuitConfirm();
                        }
                        return true;
                    default:
                        break;
                }
            }
            if (statesMode) {
                switch (e.getKeyCode()) {
                    case KeyEvent.KEYCODE_DPAD_LEFT:
                    case KeyEvent.KEYCODE_DPAD_RIGHT:
                        if (down) {
                            selectState(stateSel + (e.getKeyCode() == KeyEvent.KEYCODE_DPAD_RIGHT ? 1 : -1));
                        }
                        return true;
                    case KeyEvent.KEYCODE_DPAD_CENTER:
                    case KeyEvent.KEYCODE_ENTER:
                    case KeyEvent.KEYCODE_NUMPAD_ENTER:
                    case KeyEvent.KEYCODE_BUTTON_A:
                        if (up) {
                            loadSelectedState();
                        }
                        return true;
                    case KeyEvent.KEYCODE_BACK:
                    case KeyEvent.KEYCODE_BUTTON_B:
                    case KeyEvent.KEYCODE_ESCAPE:
                        if (up) {
                            leaveStates();
                        }
                        return true;
                    default:
                        break;
                }
            }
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
