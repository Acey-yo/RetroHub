package de.retrohub.tv;

import android.app.Activity;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import com.limelight.R;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Controller-Seite: neue Controller koppeln (Kopplungsfenster wie bei Zigbee2MQTT), entfernen,
 * Akku sehen und je Controller Spieler, Totzone, Empfindlichkeit, Trigger-Schwelle, Vibration
 * und Tastenbelegung einstellen. Bedienbar mit Fernbedienung und mit dem Controller (über den Server).
 */
public class ControllersActivity extends Activity implements NavSocket.Listener {
    static final int PAGE_DETAIL = 1;
    static final int PAGE_REMAP = 2;
    static final String TAG_PAIR = "pair";
    private static final int PAIR_SECONDS = 120;

    private final Handler ui = new Handler(Looper.getMainLooper());
    private final ExecutorService io = Executors.newSingleThreadExecutor();

    private LinearLayout list;
    private LinearLayout detail;
    private LinearLayout detailHead;
    private ScrollView detailScroll;
    private TextView hint;
    private TextView toast;

    private List<Controllers.Item> items = new ArrayList<>();
    private boolean loaded;
    private boolean shownOnce;
    /** Während Listen neu aufgebaut werden, springt der Fokus kurz – das soll nichts auswählen. */
    private boolean rebuilding;
    private boolean inputOnline = true;
    private int receivers;
    private int receiversOld;
    private boolean pairingOpen;
    private long pairingUntil;

    /** Rechts gezeigt: Adresse eines Controllers oder null = Koppeln. */
    private String selected;
    private int page = PAGE_DETAIL;
    private JSONObject edit = new JSONObject();
    private int editSlot;
    private boolean saveProfile;
    private boolean saveSlot;
    private boolean confirmRemove;
    private String listDigest = "";
    private String detailDigest = "";

    // ------------------------------------------------------------------ Lebenszyklus
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        setContentView(R.layout.rh_controllers);
        Fonts.init(this);
        list = findViewById(R.id.rh_ctrl_list);
        detail = findViewById(R.id.rh_ctrl_detail);
        detailHead = findViewById(R.id.rh_ctrl_detail_head);
        detailScroll = findViewById(R.id.rh_ctrl_detail_scroll);
        hint = findViewById(R.id.rh_ctrl_hint);
        toast = findViewById(R.id.rh_ctrl_toast);
        Fonts.applyText(findViewById(R.id.rh_ctrl_root));
        Fonts.display((TextView) findViewById(R.id.rh_ctrl_title));
        if (Api.base.isEmpty() && Prefs.server(this) != null) {
            Api.base = Prefs.server(this);
        }
        ServerLink.get().addListener(this);
        GameMenu.install(getApplication());
        renderList();
        renderDetail();
    }

    @Override
    protected void onResume() {
        super.onResume();
        ServerLink.get().retain();
        load();
    }

    @Override
    protected void onPause() {
        super.onPause();
        flushSave();
        ServerLink.get().release();
    }

    @Override
    protected void onDestroy() {
        super.onDestroy();
        ServerLink.get().removeListener(this);
        ui.removeCallbacksAndMessages(null);
        io.shutdown();
    }

    private void load() {
        io.execute(new Runnable() {
            @Override
            public void run() {
                try {
                    final JSONObject res = Api.get("/api/tv/controllers", 6000);
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            apply(res);
                        }
                    });
                } catch (final IOException e) {
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            if (!loaded) {
                                showToast(getString(R.string.rh_err_server));
                            }
                        }
                    });
                }
            }
        });
    }

    private void apply(JSONObject res) {
        loaded = true;
        inputOnline = res.optBoolean("online", true);
        receivers = res.optInt("receivers");
        receiversOld = res.optInt("receivers_old");
        setPairing(res.optJSONObject("pairing"));
        setItems(Controllers.parse(res.optJSONArray("controllers")));
    }

    private void setItems(List<Controllers.Item> fresh) {
        items = fresh;
        boolean first = loaded && !shownOnce;
        if (loaded) {
            shownOnce = true;
        }
        if (selected != null && Controllers.find(items, selected) == null) {
            selected = null;
            page = PAGE_DETAIL;
        }
        if (first && selected == null && !items.isEmpty() && !pairingOpen) {
            // beim Öffnen gleich den ersten Controller zeigen
            select(items.get(0).addr, false);
        }
        StringBuilder d = new StringBuilder();
        for (Controllers.Item c : items) {
            d.append(c.digest()).append('|');
        }
        d.append(pairingOpen).append(receivers).append(inputOnline);
        if (!d.toString().equals(listDigest)) {
            listDigest = d.toString();
            renderList(first ? selected : null);
        } else if (first && selected != null) {
            focusTag(list, selected);
        }
        Controllers.Item cur = selected == null ? null : Controllers.find(items, selected);
        String dd = (cur == null ? "pair" + pairingOpen + receivers + inputOnline : cur.digest()) + page;
        if (!dd.equals(detailDigest) && !saveProfile && !saveSlot) {
            if (cur != null) {
                edit = Controllers.copy(cur.profile);
                editSlot = cur.slot;
            }
            renderDetail();
        }
    }

    private void setPairing(JSONObject p) {
        if (p == null) {
            return;
        }
        boolean was = pairingOpen;
        pairingOpen = p.optBoolean("open");
        pairingUntil = SystemClock.elapsedRealtime() + p.optInt("left") * 1000L;
        ui.removeCallbacks(tick);
        if (pairingOpen) {
            ui.post(tick);
        }
        if (was != pairingOpen) {
            listDigest = "";
            detailDigest = "";
            setItems(items);
        }
    }

    private void renderList() {
        renderList(null);
    }

    private final Runnable tick = new Runnable() {
        @Override
        public void run() {
            long left = Math.max(0, pairingUntil - SystemClock.elapsedRealtime());
            String time = String.format(Locale.GERMAN, "%d:%02d", left / 60000, (left / 1000) % 60);
            View row = list.findViewWithTag(TAG_PAIR);
            if (row != null) {
                ((TextView) row.findViewWithTag("sub")).setText(getString(R.string.rh_ctrl_pair_open_sub, time));
            }
            TextView big = detail.findViewWithTag("countdown");
            if (big != null) {
                big.setText(time);
            }
            if (left > 0 && pairingOpen) {
                ui.postDelayed(this, 1000 - (left % 1000) + 20);
            }
        }
    };

    // ------------------------------------------------------------------ Server-Ereignisse
    @Override
    public void onServerEvent(JSONObject ev) {
        String type = ev.optString("type");
        if ("controllers".equals(type) && ev.has("list")) {
            inputOnline = ev.optBoolean("online", true);
            setPairing(ev.optJSONObject("pairing"));
            setItems(Controllers.parse(ev.optJSONArray("list")));
        } else if ("pairing".equals(type)) {
            setPairing(ev);
        } else if ("controller_new".equals(type)) {
            showToast(getString(R.string.rh_ctrl_new, ev.optString("name")));
            load();
        } else if ("nav".equals(type) && !GameMenu.isOpen() && !ev.optBoolean("capture")) {
            nav(ev.optString("action"));
        }
    }

    @Override
    public void onSocketState(boolean connected) {
        if (connected) {
            load();
        }
    }

    /** Controller-Navigation vom Server wie Tasten der Fernbedienung behandeln. */
    private void nav(String action) {
        int code;
        switch (action) {
            case "up":
                code = KeyEvent.KEYCODE_DPAD_UP;
                break;
            case "down":
                code = KeyEvent.KEYCODE_DPAD_DOWN;
                break;
            case "left":
                code = KeyEvent.KEYCODE_DPAD_LEFT;
                break;
            case "right":
                code = KeyEvent.KEYCODE_DPAD_RIGHT;
                break;
            case "a":
                code = KeyEvent.KEYCODE_DPAD_CENTER;
                break;
            case "b":
            case "home":
                code = KeyEvent.KEYCODE_BACK;
                break;
            default:
                return;
        }
        long now = SystemClock.uptimeMillis();
        dispatchKeyEvent(new KeyEvent(now, now, KeyEvent.ACTION_DOWN, code, 0));
        dispatchKeyEvent(new KeyEvent(now, now, KeyEvent.ACTION_UP, code, 0));
    }

    @Override
    public boolean dispatchKeyEvent(KeyEvent e) {
        int code = e.getKeyCode();
        if (code == KeyEvent.KEYCODE_BUTTON_A) {
            return super.dispatchKeyEvent(new KeyEvent(e.getDownTime(), e.getEventTime(), e.getAction(),
                    KeyEvent.KEYCODE_DPAD_CENTER, e.getRepeatCount()));
        }
        if (code == KeyEvent.KEYCODE_BACK || code == KeyEvent.KEYCODE_BUTTON_B || code == KeyEvent.KEYCODE_ESCAPE) {
            if (e.getAction() == KeyEvent.ACTION_UP && !e.isCanceled()) {
                back();
            }
            return true;
        }
        if (super.dispatchKeyEvent(e)) {
            return true;
        }
        // Fokus selbst weiterreichen: auch für die vom Server nachgebildeten Tasten (Controller)
        int dir = code == KeyEvent.KEYCODE_DPAD_UP ? View.FOCUS_UP : code == KeyEvent.KEYCODE_DPAD_DOWN ? View.FOCUS_DOWN
                : code == KeyEvent.KEYCODE_DPAD_LEFT ? View.FOCUS_LEFT : code == KeyEvent.KEYCODE_DPAD_RIGHT ? View.FOCUS_RIGHT : 0;
        if (dir == 0) {
            return false;
        }
        if (e.getAction() == KeyEvent.ACTION_DOWN) {
            View f = focused();
            if (f == null) {
                focusTag(list, selected == null ? TAG_PAIR : selected);
            } else {
                View next = f.focusSearch(dir);
                if (next != null && next != f) {
                    next.requestFocus(dir);
                }
            }
        }
        return true;
    }

    private void back() {
        View f = focused();
        boolean inDetail = f != null && isInside(f, detail);
        if (inDetail && page == PAGE_REMAP) {
            page = PAGE_DETAIL;
            renderDetail();
            focusTag(detail, "remap");
            return;
        }
        if (inDetail) {
            focusTag(list, selected == null ? TAG_PAIR : selected);
            return;
        }
        finish();
    }

    /** Fokussierte Ansicht (über das Fenster, wie in der Startseite). */
    private View focused() {
        return getWindow().getDecorView().findFocus();
    }

    private static boolean isInside(View v, View parent) {
        while (v != null) {
            if (v == parent) {
                return true;
            }
            v = v.getParent() instanceof View ? (View) v.getParent() : null;
        }
        return false;
    }

    private static boolean focusTag(ViewGroup box, String tag) {
        View v = box.findViewWithTag(tag);
        if (v != null && v.isFocusable()) {
            return v.requestFocus();
        }
        return false;
    }

    // ------------------------------------------------------------------ Linke Liste
    /** Liste neu aufbauen; want = diesen Eintrag fokussieren, sonst den bisherigen. */
    private void renderList(String want) {
        View f = focused();
        Object focusedTag = want != null ? want : f != null && isInside(f, list) ? f.getTag() : null;
        rebuilding = true;
        list.removeAllViews();
        String pairSub;
        if (!inputOnline || (loaded && receivers == 0)) {
            pairSub = getString(!inputOnline ? R.string.rh_ctrl_input_offline : R.string.rh_ctrl_no_receiver);
        } else {
            pairSub = getString(pairingOpen ? R.string.rh_ctrl_pair_open_sub : R.string.rh_ctrl_pair_sub, "");
        }
        View pair = row(list, TAG_PAIR, getString(pairingOpen ? R.string.rh_ctrl_pair_open : R.string.rh_ctrl_pair),
                pairSub, -2, new View.OnClickListener() {
                    @Override
                    public void onClick(View v) {
                        togglePairing();
                    }
                });
        onFocusShow(pair, null);
        if (items.isEmpty()) {
            TextView none = note(list, getString(loaded ? R.string.rh_ctrl_empty : R.string.rh_empty_loading));
            none.setPadding(none.getPaddingLeft(), dp(14), 0, 0);
        }
        for (final Controllers.Item c : items) {
            View r = row(list, c.addr, c.name, c.status(), c.connected ? c.battery : -2, new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    select(c.addr, true);
                }
            });
            r.setAlpha(c.connected ? 1f : 0.62f);
            View bat = r.findViewWithTag("battery");
            if (bat instanceof BatteryView) {
                ((BatteryView) bat).setCable(c.onCable());
            }
            onFocusShow(r, c.addr);
        }
        if (pairingOpen) {
            ui.post(tick);
        }
        rebuilding = false;
        if (focusedTag != null) {
            focusTag(list, focusedTag.toString());
        } else if (loaded && (focused() == null || f == null)) {
            focusTag(list, selected == null ? TAG_PAIR : selected);
        }
    }

    /** Beim Wandern durch die Liste rechts gleich den Controller zeigen. */
    private void onFocusShow(View row, final String addr) {
        row.setOnFocusChangeListener(new View.OnFocusChangeListener() {
            @Override
            public void onFocusChange(View v, boolean hasFocus) {
                updateBatteryInvert(v, hasFocus);
                if (hasFocus && !rebuilding && !same(addr, selected)) {
                    select(addr, false);
                }
            }
        });
    }

    private static boolean same(String a, String b) {
        return a == null ? b == null : a.equals(b);
    }

    private void select(String addr, boolean enter) {
        if (!same(addr, selected)) {
            flushSave();
            selected = addr;
            page = PAGE_DETAIL;
            confirmRemove = false;
            Controllers.Item c = addr == null ? null : Controllers.find(items, addr);
            if (c != null) {
                edit = Controllers.copy(c.profile);
                editSlot = c.slot;
            }
            renderDetail();
        }
        if (enter && addr != null) {
            focusFirst(detail);
        }
    }

    private static boolean focusFirst(ViewGroup box) {
        for (int i = 0; i < box.getChildCount(); i++) {
            View v = box.getChildAt(i);
            if (v.isFocusable() && v.isEnabled() && v.getVisibility() == View.VISIBLE) {
                return v.requestFocus();
            }
        }
        return false;
    }

    private void togglePairing() {
        if (!inputOnline || receivers == 0) {
            showToast(getString(!inputOnline ? R.string.rh_ctrl_input_offline : R.string.rh_ctrl_no_receiver));
            return;
        }
        final boolean open = !pairingOpen;
        select(null, false);
        io.execute(new Runnable() {
            @Override
            public void run() {
                try {
                    JSONObject body = new JSONObject().put("open", open);
                    if (open) {
                        body.put("seconds", PAIR_SECONDS);
                    }
                    final JSONObject res = Api.post("/api/tv/controllers/pairing", body, 6000);
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            setPairing(res);
                        }
                    });
                } catch (IOException | JSONException e) {
                    toastLater(e.getMessage());
                }
            }
        });
    }

    // ------------------------------------------------------------------ Rechte Seite
    private void renderDetail() {
        View f = focused();
        Object focusedTag = f != null && isInside(f, detail) ? f.getTag() : null;
        rebuilding = true;
        detail.removeAllViews();
        detailHead.removeAllViews();
        Controllers.Item c = selected == null ? null : Controllers.find(items, selected);
        detailDigest = (c == null ? "pair" + pairingOpen + receivers + inputOnline : c.digest()) + page;
        if (c == null) {
            renderPairingHelp();
            hint.setText(R.string.rh_ctrl_hint_list);
        } else if (page == PAGE_REMAP) {
            renderRemap(c);
            hint.setText(R.string.rh_ctrl_hint_values);
        } else {
            renderController(c);
            hint.setText(R.string.rh_ctrl_hint_values);
        }
        rebuilding = false;
        if (focusedTag != null && !focusTag(detail, focusedTag.toString())) {
            focusFirst(detail);
        }
    }

    private void renderPairingHelp() {
        heading(getString(R.string.rh_ctrl_pair_title));
        if (pairingOpen) {
            TextView big = text(detail, "", 44, R.color.rh_text);
            big.setTag("countdown");
            big.setTypeface(Fonts.display());
            text(detail, getString(R.string.rh_ctrl_pair_now), 16, R.color.rh_text);
        } else {
            text(detail, getString(R.string.rh_ctrl_pair_intro), 16, R.color.rh_text_2);
        }
        TextView how = text(detail, getString(R.string.rh_ctrl_pair_how), 15, R.color.rh_text_2);
        how.setPadding(0, dp(14), 0, 0);
        how.setLineSpacing(0, 1.25f);
        if (pairingOpen) {
            ui.post(tick);
        }
    }

    private void heading(String title) {
        TextView t = text(detailHead, title, 26, R.color.rh_text);
        t.setTypeface(Fonts.display());
        t.setSingleLine(true);
    }

    private void renderController(final Controllers.Item c) {
        heading(c.name);
        LinearLayout status = new LinearLayout(this);
        status.setOrientation(LinearLayout.HORIZONTAL);
        status.setGravity(Gravity.CENTER_VERTICAL);
        TextView sub = new TextView(this);
        sub.setText(c.customName ? c.model + " · " + c.status() : c.status());
        style(sub, 15, R.color.rh_text_2);
        status.addView(sub, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1));
        if (c.connected) {
            BatteryView bat = new BatteryView(this);
            bat.setPercent(c.battery);
            bat.setCable(c.onCable());
            status.addView(bat);
            TextView pct = new TextView(this);
            pct.setText(c.battery < 0 ? getString(R.string.rh_ctrl_battery_unknown) : c.battery + " %");
            style(pct, 15, R.color.rh_text);
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT);
            lp.leftMargin = dp(8);
            status.addView(pct, lp);
        }
        LinearLayout.LayoutParams sp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT);
        sp.topMargin = dp(2);
        sp.bottomMargin = dp(6);
        detailHead.addView(status, sp);

        valueRow("slot", getString(R.string.rh_ctrl_slot), new Value() {
            @Override
            public String text() {
                return editSlot == 0 ? getString(R.string.rh_ctrl_slot_auto) : getString(R.string.rh_ctrl_player, editSlot);
            }

            @Override
            public void step(int dir) {
                editSlot = (editSlot + dir + 5) % 5;
                saveSlot = true;
                scheduleSave();
            }
        });
        numberRow("deadzone", getString(R.string.rh_ctrl_deadzone), 0, 0.5, 0.02, 0.12, false);
        numberRow("sensitivity", getString(R.string.rh_ctrl_sensitivity), 0.5, 2.0, 0.1, 1.0, false);
        numberRow("trigger", getString(R.string.rh_ctrl_trigger), 0, 0.8, 0.05, 0.0, false);
        numberRow("rumble", getString(R.string.rh_ctrl_rumble), 0, 100, 10, 100, true);
        int changed = edit.optJSONObject("remap") == null ? 0 : edit.optJSONObject("remap").length();
        row(detail, "remap", getString(R.string.rh_ctrl_remap),
                changed == 0 ? getString(R.string.rh_ctrl_remap_default) : getString(R.string.rh_ctrl_remap_changed, changed),
                -2, new View.OnClickListener() {
                    @Override
                    public void onClick(View v) {
                        page = PAGE_REMAP;
                        renderDetail();
                        focusFirst(detail);
                    }
                });
        View test = row(detail, "test", getString(R.string.rh_ctrl_test), null, -2, new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                rumbleTest(c.addr);
            }
        });
        test.setEnabled(c.connected);
        test.setFocusable(c.connected);
        if (c.customProfile || editSlot != 0) {
            row(detail, "reset", getString(R.string.rh_ctrl_reset), null, -2, new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    resetProfile(c.addr);
                }
            });
        }
        View rm = row(detail, "remove", getString(confirmRemove ? R.string.rh_ctrl_remove_confirm : R.string.rh_ctrl_remove),
                receiversOld > 0 ? getString(R.string.rh_ctrl_remove_old_fw) : null, -2, new View.OnClickListener() {
                    @Override
                    public void onClick(View v) {
                        if (!confirmRemove) {
                            confirmRemove = true;
                            ((TextView) v.findViewWithTag("label")).setText(R.string.rh_ctrl_remove_confirm);
                            ui.removeCallbacks(disarmRemove);
                            ui.postDelayed(disarmRemove, 4000);
                        } else {
                            remove(c);
                        }
                    }
                });
        rm.setOnFocusChangeListener(new View.OnFocusChangeListener() {
            @Override
            public void onFocusChange(View v, boolean hasFocus) {
                if (!hasFocus) {
                    disarmRemove.run();
                }
            }
        });
    }

    private final Runnable disarmRemove = new Runnable() {
        @Override
        public void run() {
            if (confirmRemove) {
                confirmRemove = false;
                View rm = detail.findViewWithTag("remove");
                if (rm != null) {
                    ((TextView) rm.findViewWithTag("label")).setText(R.string.rh_ctrl_remove);
                }
            }
        }
    };

    private void renderRemap(final Controllers.Item c) {
        heading(getString(R.string.rh_ctrl_remap));
        TextView intro = text(detailHead, getString(R.string.rh_ctrl_remap_intro, c.name), 15, R.color.rh_text_2);
        intro.setPadding(0, dp(2), 0, dp(6));
        for (final String src : Controllers.BUTTONS) {
            valueRow("map_" + src, Controllers.buttonLabel(c.model, src), new Value() {
                @Override
                public String text() {
                    return Controllers.buttonLabel(c.model, target(src));
                }

                @Override
                public void step(int dir) {
                    int i = indexOf(target(src));
                    String next = Controllers.BUTTONS[(i + dir + Controllers.BUTTONS.length) % Controllers.BUTTONS.length];
                    setTarget(src, next);
                }
            });
        }
        row(detail, "remap_reset", getString(R.string.rh_ctrl_remap_reset), null, -2, new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                try {
                    edit.put("remap", new JSONObject());
                } catch (JSONException ignored) {
                    return;
                }
                saveProfile = true;
                scheduleSave();
                renderDetail();
                focusTag(detail, "remap_reset");
            }
        });
    }

    private String target(String src) {
        JSONObject m = edit.optJSONObject("remap");
        return m == null ? src : m.optString(src, src);
    }

    private static int indexOf(String key) {
        for (int i = 0; i < Controllers.BUTTONS.length; i++) {
            if (Controllers.BUTTONS[i].equals(key)) {
                return i;
            }
        }
        return 0;
    }

    private void setTarget(String src, String dst) {
        try {
            JSONObject m = edit.optJSONObject("remap");
            if (m == null) {
                m = new JSONObject();
                edit.put("remap", m);
            }
            if (src.equals(dst)) {
                m.remove(src);
            } else {
                m.put(src, dst);
            }
        } catch (JSONException ignored) {
            return;
        }
        saveProfile = true;
        scheduleSave();
    }

    private void numberRow(final String key, String label, final double min, final double max, final double step,
                           final double def, final boolean rumble) {
        valueRow(key, label, new Value() {
            @Override
            public String text() {
                double v = edit.optDouble(key, def);
                if (rumble) {
                    return v <= 0 ? getString(R.string.rh_ctrl_off) : Math.round(v) + " %";
                }
                return Math.round(v * 100) + " %";
            }

            @Override
            public void step(int dir) {
                double v = edit.optDouble(key, def) + dir * step;
                v = Math.max(min, Math.min(max, Math.round(v / step) * step));
                try {
                    edit.put(key, rumble ? (Object) (int) Math.round(v) : (Object) (Math.round(v * 100) / 100.0));
                } catch (JSONException ignored) {
                    return;
                }
                saveProfile = true;
                scheduleSave();
            }
        });
    }

    // ------------------------------------------------------------------ Speichern
    private void scheduleSave() {
        ui.removeCallbacks(saveTask);
        ui.postDelayed(saveTask, 600);
    }

    private final Runnable saveTask = new Runnable() {
        @Override
        public void run() {
            flushSave();
        }
    };

    private void flushSave() {
        ui.removeCallbacks(saveTask);
        if (selected == null || (!saveProfile && !saveSlot)) {
            return;
        }
        final String addr = selected;
        final JSONObject body = new JSONObject();
        try {
            if (saveProfile) {
                body.put("profile", Controllers.copy(edit));
            }
            if (saveSlot) {
                body.put("set_slot", true).put("slot", editSlot);
            }
        } catch (JSONException e) {
            return;
        }
        saveProfile = false;
        saveSlot = false;
        io.execute(new Runnable() {
            @Override
            public void run() {
                try {
                    Api.request("PUT", "/api/tv/controllers/" + Api.enc(addr), body, 6000);
                } catch (IOException e) {
                    toastLater(getString(R.string.rh_ctrl_save_failed));
                }
            }
        });
    }

    private void resetProfile(final String addr) {
        ui.removeCallbacks(saveTask);
        saveProfile = false;
        saveSlot = false;
        io.execute(new Runnable() {
            @Override
            public void run() {
                try {
                    Api.request("PUT", "/api/tv/controllers/" + Api.enc(addr),
                            new JSONObject().put("reset_profile", true).put("set_slot", true).put("slot", 0), 6000);
                    toastLater(getString(R.string.rh_ctrl_reset_done));
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            detailDigest = "";
                            load();
                        }
                    });
                } catch (IOException | JSONException e) {
                    toastLater(getString(R.string.rh_ctrl_save_failed));
                }
            }
        });
    }

    private void rumbleTest(final String addr) {
        final int strength = edit.optInt("rumble", 100);
        io.execute(new Runnable() {
            @Override
            public void run() {
                try {
                    Api.post("/api/tv/controllers/" + Api.enc(addr) + "/rumble",
                            new JSONObject().put("rumble", strength), 6000);
                    if (strength == 0) {
                        toastLater(getString(R.string.rh_ctrl_rumble_off));
                    }
                } catch (IOException | JSONException e) {
                    toastLater(e.getMessage());
                }
            }
        });
    }

    private void remove(final Controllers.Item c) {
        confirmRemove = false;
        ui.removeCallbacks(saveTask);
        saveProfile = false;
        saveSlot = false;
        io.execute(new Runnable() {
            @Override
            public void run() {
                try {
                    Api.request("DELETE", "/api/tv/controllers/" + Api.enc(c.addr), null, 8000);
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            showToast(getString(R.string.rh_ctrl_removed, c.name));
                            List<Controllers.Item> rest = new ArrayList<>(items);
                            rest.remove(Controllers.find(rest, c.addr));
                            selected = null;
                            focusTag(list, TAG_PAIR);
                            listDigest = "";
                            setItems(rest);
                            renderDetail();
                            focusTag(list, TAG_PAIR);
                        }
                    });
                } catch (IOException e) {
                    toastLater(e.getMessage());
                }
            }
        });
    }

    // ------------------------------------------------------------------ Bausteine
    interface Value {
        String text();

        void step(int dir);
    }

    /** Zeile mit Titel, optional Untertitel und rechts Akku (battery >= -1) oder nichts (-2). */
    private View row(ViewGroup parent, String tag, String label, String sub, int battery, View.OnClickListener click) {
        LinearLayout r = new LinearLayout(this);
        r.setOrientation(LinearLayout.HORIZONTAL);
        r.setGravity(Gravity.CENTER_VERTICAL);
        r.setBackgroundResource(R.drawable.rh_button_bg);
        r.setPadding(dp(18), dp(sub == null ? 0 : 8), dp(18), dp(sub == null ? 0 : 8));
        r.setMinimumHeight(dp(48));
        r.setFocusable(true);
        r.setFocusableInTouchMode(true);
        r.setClickable(true);
        r.setTag(tag);
        r.setOnClickListener(click);
        LinearLayout texts = new LinearLayout(this);
        texts.setOrientation(LinearLayout.VERTICAL);
        texts.setDuplicateParentStateEnabled(true);
        TextView t = new TextView(this);
        t.setText(label);
        t.setTag("label");
        t.setTypeface(Fonts.bold());
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, 17);
        t.setTextColor(getResources().getColorStateList(R.color.rh_focus_text));
        t.setSingleLine(true);
        t.setDuplicateParentStateEnabled(true);
        texts.addView(t);
        if (sub != null) {
            TextView s = new TextView(this);
            s.setText(sub);
            s.setTag("sub");
            s.setTypeface(Fonts.text());
            s.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
            s.setTextColor(getResources().getColorStateList(R.color.rh_focus_sub));
            s.setSingleLine(true);
            s.setDuplicateParentStateEnabled(true);
            texts.addView(s);
        }
        r.addView(texts, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1));
        if (battery >= -1) {
            BatteryView bat = new BatteryView(this);
            bat.setPercent(battery);
            bat.setTag("battery");
            r.addView(bat);
            TextView pct = new TextView(this);
            pct.setText(Controllers.batteryText(battery));
            pct.setTypeface(Fonts.text());
            pct.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
            pct.setTextColor(getResources().getColorStateList(R.color.rh_focus_text));
            pct.setDuplicateParentStateEnabled(true);
            pct.setGravity(Gravity.END);
            r.addView(pct, new LinearLayout.LayoutParams(dp(46), ViewGroup.LayoutParams.WRAP_CONTENT));
        }
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.topMargin = parent.getChildCount() == 0 ? 0 : dp(8);
        parent.addView(r, lp);
        r.setOnFocusChangeListener(new View.OnFocusChangeListener() {
            @Override
            public void onFocusChange(View v, boolean hasFocus) {
                updateBatteryInvert(v, hasFocus);
            }
        });
        return r;
    }

    private static void updateBatteryInvert(View row, boolean focused) {
        View b = row.findViewWithTag("battery");
        if (b instanceof BatteryView) {
            ((BatteryView) b).setInverted(focused);
        }
    }

    /** Zeile mit Wert: links/rechts ändert, OK schaltet weiter. */
    private void valueRow(String tag, String label, final Value value) {
        final LinearLayout r = new LinearLayout(this);
        r.setOrientation(LinearLayout.HORIZONTAL);
        r.setGravity(Gravity.CENTER_VERTICAL);
        r.setBackgroundResource(R.drawable.rh_button_bg);
        r.setPadding(dp(18), 0, dp(12), 0);
        r.setMinimumHeight(dp(46));
        r.setFocusable(true);
        r.setFocusableInTouchMode(true);
        r.setClickable(true);
        r.setTag(tag);
        TextView t = new TextView(this);
        t.setText(label);
        t.setTypeface(Fonts.bold());
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, 16);
        t.setTextColor(getResources().getColorStateList(R.color.rh_focus_text));
        t.setSingleLine(true);
        t.setDuplicateParentStateEnabled(true);
        r.addView(t, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1));
        final TextView v = new TextView(this);
        v.setTag("value");
        v.setTypeface(Fonts.bold());
        v.setTextSize(TypedValue.COMPLEX_UNIT_SP, 16);
        v.setTextColor(getResources().getColorStateList(R.color.rh_focus_text));
        v.setSingleLine(true);
        v.setDuplicateParentStateEnabled(true);
        v.setText("‹  " + value.text() + "  ›");
        r.addView(v);
        r.setOnKeyListener(new View.OnKeyListener() {
            @Override
            public boolean onKey(View view, int keyCode, KeyEvent e) {
                if (keyCode != KeyEvent.KEYCODE_DPAD_LEFT && keyCode != KeyEvent.KEYCODE_DPAD_RIGHT) {
                    return false;
                }
                if (e.getAction() == KeyEvent.ACTION_DOWN) {
                    value.step(keyCode == KeyEvent.KEYCODE_DPAD_RIGHT ? 1 : -1);
                    v.setText("‹  " + value.text() + "  ›");
                }
                return true;
            }
        });
        r.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View view) {
                value.step(1);
                v.setText("‹  " + value.text() + "  ›");
            }
        });
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(8);
        detail.addView(r, lp);
    }

    private TextView text(ViewGroup parent, String s, int sp, int color) {
        TextView t = new TextView(this);
        t.setText(s);
        style(t, sp, color);
        parent.addView(t, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT));
        return t;
    }

    private TextView note(ViewGroup parent, String s) {
        TextView t = text(parent, s, 15, R.color.rh_text_3);
        t.setLineSpacing(0, 1.2f);
        return t;
    }

    private void style(TextView t, int sp, int color) {
        t.setTypeface(Fonts.text());
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, sp);
        t.setTextColor(getResources().getColor(color));
    }

    private int dp(int v) {
        return (int) (v * getResources().getDisplayMetrics().density + 0.5f);
    }

    private final Runnable hideToast = new Runnable() {
        @Override
        public void run() {
            toast.animate().alpha(0f).setDuration(250).start();
        }
    };

    private void showToast(String text) {
        if (text == null || text.isEmpty()) {
            return;
        }
        toast.setText(text);
        toast.animate().cancel();
        toast.animate().alpha(1f).setDuration(150).start();
        ui.removeCallbacks(hideToast);
        ui.postDelayed(hideToast, 2800);
    }

    private void toastLater(final String text) {
        ui.post(new Runnable() {
            @Override
            public void run() {
                showToast(text);
            }
        });
    }

    /** Für Tests: was rechts gerade gezeigt wird. */
    String selectedAddr() {
        return selected;
    }

    int page() {
        return page;
    }
}
