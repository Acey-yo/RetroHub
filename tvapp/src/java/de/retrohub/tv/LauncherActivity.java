package de.retrohub.tv;

import android.app.Activity;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Bitmap;
import android.opengl.GLSurfaceView;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.preference.PreferenceManager;
import android.util.DisplayMetrics;
import android.view.KeyEvent;
import android.view.LayoutInflater;
import android.view.View;
import android.view.ViewGroup;
import android.view.ViewTreeObserver;
import android.view.WindowManager;
import android.view.inputmethod.EditorInfo;
import android.widget.FrameLayout;
import android.widget.HorizontalScrollView;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;

import androidx.leanback.widget.BaseGridView;
import androidx.leanback.widget.VerticalGridView;
import androidx.recyclerview.widget.RecyclerView;

import com.limelight.PcView;
import com.limelight.R;
import com.limelight.preferences.GlPreferences;
import com.limelight.preferences.StreamSettings;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

import javax.microedition.khronos.egl.EGLConfig;
import javax.microedition.khronos.opengles.GL10;

/**
 * Startbildschirm der RetroHub-App: große Cover, Filter nach Konsole, Suche, A–Z-Sprung.
 * Ein Spiel startet direkt im eingebauten Moonlight.
 */
public class LauncherActivity extends Activity
        implements CoverAdapter.Host, LetterRail.Listener, NavSocket.Listener {

    private static final int REQ_SETUP = 1;
    private static final int COLUMNS = 6;
    private static final String TAB_ALL = "all";
    private static final String TAB_FAV = "fav";
    private static final String TAB_RECENT = "recent";
    private static final int RAIL_MIN_GAMES = 18;
    /** Moonlight-Einstellung "Leistungsstatistik einblenden" */
    private static final String PERF_OVERLAY_KEY = "checkbox_enable_perf_overlay";

    private static final int MSG_NONE = 0;
    private static final int MSG_OFFLINE = 1;
    private static final int MSG_PAIRING = 2;
    private static final int MSG_ERROR = 3;

    private final Handler ui = new Handler(Looper.getMainLooper());
    private final ExecutorService io = Executors.newFixedThreadPool(2);

    private ImageLoader images;
    private MoonlightLink moonlight;
    private CoverAdapter adapter;

    // Ansicht
    private FrameLayout root;
    private LinearLayout main;
    private ImageView bgFront;
    private ImageView bgFade;
    private LinearLayout tabs;
    private HorizontalScrollView tabsScroll;
    private TextView search;
    private View searchBox;
    private ImageView settingsButton;
    private TextView title;
    private View sysDot;
    private TextView sysName;
    private TextView meta;
    private LinearLayout hints;
    private VerticalGridView grid;
    private LetterRail rail;
    private TextView empty;
    private TextView bubble;
    private TextView toast;
    private View launchLayer;
    private ImageView launchCover;
    private ImageView launchGlow;
    private TextView launchTitle;
    private TextView launchSystem;
    private TextView launchStatus;
    private View menuLayer;
    private TextView menuTitle;
    private TextView menuSub;
    private LinearLayout menuItems;
    private TextView menuAbout;
    private View msgLayer;
    private View kbLayer;
    private TextView kbText;
    private TextView kbCount;
    private OnScreenKeyboard keyboard;
    private TextView msgTitle;
    private TextView msgText;
    private TextView msgPin;
    private ProgressBar msgProgress;
    private LinearLayout msgButtons;

    // Zustand
    private Library library;
    private List<Game> shown = Collections.emptyList();
    private String tab = TAB_ALL;
    private String query = "";
    private String typed = "";
    private String[] letters = new String[0];
    private int[] letterStart = new int[0];
    private int[] letterOfPos = new int[0];
    private Game focusedGame;
    private int focusedPos = -1;
    private String runningGameId;
    private boolean resumed;
    private boolean launching;
    private boolean streamStarted;
    private int launchToken;
    private boolean prepared;
    private int msgMode = MSG_NONE;
    private View focusBeforeOverlay;
    private Bitmap currentBackdrop;
    private String currentBackdropUrl;
    private HeroImage hero;
    private ImageView heroTarget;
    private String currentHeroUrl;
    private Game pendingBackdrop;
    private String pendingTab;
    private int lift;
    private boolean gridFocusPending;
    private boolean linkHeld;

    // ------------------------------------------------------------------ Lebenszyklus
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        setContentView(R.layout.rh_launcher);
        Fonts.init(this);
        images = ImageLoader.get(this);
        bindViews();
        styleText();
        setupGrid();
        setupSearch();
        settingsButton.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                openMenu(null);
            }
        });
        moonlight = new MoonlightLink(this);
        moonlight.bind();
        ServerLink.get().addListener(this);
        GameMenu.install(getApplication());
        StreamWatch.install(getApplication());
        cacheGlRenderer();

        if (Prefs.server(this) == null) {
            startActivityForResult(new Intent(this, SetupActivity.class), REQ_SETUP);
        } else {
            startWithServer();
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        resumed = true;
        if (streamStarted) {
            // zurück aus dem Stream
            streamStarted = false;
            launching = false;
            hideLaunch();
        }
        String hung = StreamWatch.takeClosedNotice();
        if (hung != null) {
            showStreamClosed(hung);
        }
        if (Prefs.server(this) != null) {
            holdLink(true);
            if (library != null) {
                reloadLibrary(false);
            }
        }
    }

    @Override
    protected void onPause() {
        super.onPause();
        resumed = false;
        if (launching) {
            streamStarted = true;
        }
        holdLink(false);
        if (focusedGame != null) {
            Prefs.setLastGame(this, focusedGame.id);
        }
    }

    /** Für Tests. */
    OnScreenKeyboard keyboard() {
        return keyboard;
    }

    private void holdLink(boolean hold) {
        if (hold != linkHeld) {
            linkHeld = hold;
            if (hold) {
                ServerLink.get().retain();
            } else {
                ServerLink.get().release();
            }
        }
    }

    @Override
    protected void onDestroy() {
        super.onDestroy();
        ServerLink.get().removeListener(this);
        moonlight.unbind();
        io.shutdownNow();
    }

    @Override
    public void onTrimMemory(int level) {
        super.onTrimMemory(level);
        if (level >= TRIM_MEMORY_BACKGROUND) {
            images.trim();
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == REQ_SETUP) {
            if (Prefs.server(this) == null) {
                finish();
                return;
            }
            if (resultCode == RESULT_OK || library == null) {
                library = null;
                prepared = false;
                startWithServer();
            }
        }
    }

    private void startWithServer() {
        Api.base = Prefs.server(this);
        hideMessage();
        showEmpty(getString(R.string.rh_empty_loading));
        loadCachedLibrary();
        reloadLibrary(true);
        ServerLink.get().restart();
        if (resumed) {
            holdLink(true);
        }
    }

    // ------------------------------------------------------------------ Aufbau
    private void bindViews() {
        root = findViewById(R.id.rh_root);
        main = findViewById(R.id.rh_main);
        bgFront = findViewById(R.id.rh_bg_a);
        hero = findViewById(R.id.rh_hero);
        heroTarget = new ImageView(this);
        bgFade = findViewById(R.id.rh_bg_b);
        tabs = findViewById(R.id.rh_tabs);
        tabsScroll = findViewById(R.id.rh_tabs_scroll);
        search = findViewById(R.id.rh_search);
        searchBox = findViewById(R.id.rh_search_box);
        settingsButton = findViewById(R.id.rh_settings);
        title = findViewById(R.id.rh_title);
        sysDot = findViewById(R.id.rh_sys_dot);
        sysName = findViewById(R.id.rh_sys_name);
        meta = findViewById(R.id.rh_meta);
        hints = findViewById(R.id.rh_hints);
        grid = findViewById(R.id.rh_grid);
        rail = findViewById(R.id.rh_rail);
        empty = findViewById(R.id.rh_empty);
        bubble = findViewById(R.id.rh_letter_bubble);
        toast = findViewById(R.id.rh_toast);
        launchLayer = findViewById(R.id.rh_launch);
        launchCover = findViewById(R.id.rh_launch_cover);
        launchGlow = findViewById(R.id.rh_launch_glow);
        launchTitle = findViewById(R.id.rh_launch_title);
        launchSystem = findViewById(R.id.rh_launch_system);
        launchStatus = findViewById(R.id.rh_launch_status);
        menuLayer = findViewById(R.id.rh_menu_layer);
        menuTitle = findViewById(R.id.rh_menu_title);
        menuSub = findViewById(R.id.rh_menu_sub);
        menuItems = findViewById(R.id.rh_menu_items);
        menuAbout = findViewById(R.id.rh_menu_about);
        msgLayer = findViewById(R.id.rh_msg_layer);
        msgTitle = findViewById(R.id.rh_msg_title);
        msgText = findViewById(R.id.rh_msg_text);
        msgPin = findViewById(R.id.rh_msg_pin);
        msgProgress = findViewById(R.id.rh_msg_progress);
        msgButtons = findViewById(R.id.rh_msg_buttons);
        kbLayer = findViewById(R.id.rh_kb_layer);
        kbText = findViewById(R.id.rh_kb_text);
        kbCount = findViewById(R.id.rh_kb_count);
        launchGlow.setColorFilter(0x80000000, android.graphics.PorterDuff.Mode.SRC_ATOP);
        View launchTile = findViewById(R.id.rh_launch_tile);
        launchTile.setClipToOutline(true);
    }

    private void styleText() {
        Fonts.applyText(root);
        Fonts.display((TextView) findViewById(R.id.rh_brand), title, bubble, launchTitle, menuTitle, msgTitle, msgPin);
        Fonts.bold(sysName);
        rail.setTypefaces(Fonts.text(), Fonts.bold());
    }

    /** Fokussierter View (direkt aus der Fensterhierarchie, wie ihn auch die Tastenverarbeitung sieht). */
    private View focusedView() {
        View decor = getWindow() != null ? getWindow().peekDecorView() : null;
        return decor != null ? decor.findFocus() : null;
    }

    private int dp(float v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    private void setupGrid() {
        DisplayMetrics dm = getResources().getDisplayMetrics();
        int gap = getResources().getDimensionPixelSize(R.dimen.rh_tile_gap);
        // Ränder wie in rh_launcher.xml (Padding ist vor dem ersten Layout noch nicht aufgelöst)
        int width = dm.widthPixels - getResources().getDimensionPixelSize(R.dimen.rh_safe_x) - dp(28)
                - getResources().getDimensionPixelSize(R.dimen.rh_rail_width) - dp(10) - dp(14);
        int tileW = (width - gap * (COLUMNS - 1)) / COLUMNS;
        int tileH = tileW * 4 / 3;
        lift = dp(12);

        grid.setNumColumns(COLUMNS);
        grid.setHorizontalSpacing(gap);
        grid.setVerticalSpacing(gap);
        grid.setHasFixedSize(true);
        grid.setItemAnimator(null);
        grid.setItemViewCacheSize(COLUMNS * 2);
        // Fokussierte Reihe oben halten; am Listenende nicht über den letzten Eintrag hinaus scrollen
        grid.setWindowAlignment(BaseGridView.WINDOW_ALIGN_BOTH_EDGE);
        grid.setWindowAlignmentOffsetPercent(0f);
        grid.setWindowAlignmentOffset(grid.getPaddingTop());
        grid.setItemAlignmentOffsetPercent(0f);
        grid.setItemAlignmentOffset(0);
        grid.setFocusScrollStrategy(BaseGridView.FOCUS_SCROLL_ALIGNED);

        adapter = new CoverAdapter(this, images, tileW, tileH,
                getResources().getDimension(R.dimen.rh_tile_radius), lift);
        grid.setAdapter(adapter);
        rail.setListener(this);
        rail.setVisibility(View.INVISIBLE);
    }

    private void setupSearch() {
        searchBox.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                openKeyboard();
            }
        });
        keyboard = new OnScreenKeyboard(this, (LinearLayout) findViewById(R.id.rh_kb_keys),
                new OnScreenKeyboard.Listener() {
                    @Override
                    public void onKeyboardText(String text) {
                        setTyped(text);
                    }

                    @Override
                    public void onKeyboardDone() {
                        closeKeyboard(true);
                    }
                });
        kbLayer.setFocusable(true);
        kbLayer.setFocusableInTouchMode(true);
    }

    /** Suchtext setzen (Tastatur oder Zurücksetzen); gefiltert wird kurz verzögert. */
    private void setTyped(String text) {
        typed = text;
        search.setText(text);
        kbText.setText(text);
        if (keyboard != null && !keyboard.text().equals(text)) {
            keyboard.setText(text);
        }
        String q = text.trim();
        if (!q.equals(query)) {
            query = q;
            ui.removeCallbacks(searchTask);
            ui.postDelayed(searchTask, 140);
        }
    }

    private boolean keyboardOpen() {
        return kbLayer.getVisibility() == View.VISIBLE;
    }

    private void openKeyboard() {
        if (overlayOpen()) {
            return;
        }
        gridFocusPending = false;
        keyboard.setText(typed);
        kbText.setText(typed);
        updateKbCount();
        main.setDescendantFocusability(ViewGroup.FOCUS_BLOCK_DESCENDANTS);
        kbLayer.setAlpha(0f);
        kbLayer.setVisibility(View.VISIBLE);
        kbLayer.requestFocus();
        kbLayer.animate().alpha(1f).setDuration(150).start();
    }

    /** Tastatur schließen: mit „Fertig“ zu den Treffern, mit Zurück auf das Suchfeld. */
    private void closeKeyboard(boolean toResults) {
        if (!keyboardOpen()) {
            return;
        }
        ui.removeCallbacks(searchTask);
        searchTask.run();
        kbLayer.setVisibility(View.GONE);
        main.setDescendantFocusability(ViewGroup.FOCUS_AFTER_DESCENDANTS);
        if (toResults && !shown.isEmpty()) {
            focusGrid();
        } else {
            searchBox.requestFocus();
        }
    }

    private void updateKbCount() {
        if (query.isEmpty()) {
            kbCount.setText("");
        } else {
            int n = shown.size();
            kbCount.setText(n == 1 ? getString(R.string.rh_kb_result_one) : getString(R.string.rh_kb_results, n));
        }
    }

    private final Runnable searchTask = new Runnable() {
        @Override
        public void run() {
            applyFilter(false);
            updateChipStates();
            updateKbCount();
        }
    };

    /** OpenGL-Renderer einmal ermitteln – Moonlight wählt damit Decoder-Einstellungen. */
    private void cacheGlRenderer() {
        final GlPreferences prefs = GlPreferences.readPreferences(this);
        if (Build.FINGERPRINT.equals(prefs.savedFingerprint) && !prefs.glRenderer.isEmpty()
                || "robolectric".equals(Build.FINGERPRINT)) {
            return;
        }
        final GLSurfaceView probe = new GLSurfaceView(this);
        probe.setRenderer(new GLSurfaceView.Renderer() {
            private boolean done;

            @Override
            public void onSurfaceCreated(GL10 gl, EGLConfig config) {
                if (done) {
                    return;
                }
                done = true;
                prefs.glRenderer = gl.glGetString(GL10.GL_RENDERER);
                prefs.savedFingerprint = Build.FINGERPRINT;
                prefs.writePreferences();
                ui.post(new Runnable() {
                    @Override
                    public void run() {
                        root.removeView(probe);
                    }
                });
            }

            @Override
            public void onSurfaceChanged(GL10 gl, int width, int height) {
            }

            @Override
            public void onDrawFrame(GL10 gl) {
            }
        });
        probe.setRenderMode(GLSurfaceView.RENDERMODE_WHEN_DIRTY);
        root.addView(probe, 0, new FrameLayout.LayoutParams(1, 1));
    }

    // ------------------------------------------------------------------ Bibliothek
    private File cacheFile() {
        return new File(getFilesDir(), "library.json");
    }

    private void loadCachedLibrary() {
        final String server = Api.base;
        io.execute(new Runnable() {
            @Override
            public void run() {
                File f = cacheFile();
                if (!f.isFile()) {
                    return;
                }
                try {
                    FileInputStream in = new FileInputStream(f);
                    JSONObject o = new JSONObject(Api.readAll(in));
                    if (!server.equals(o.optString("_server"))) {
                        return;
                    }
                    final Library lib = Library.parse(o);
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            if (library == null && server.equals(Api.base)) {
                                applyLibrary(lib, null);
                            }
                        }
                    });
                } catch (IOException | JSONException ignored) {
                    // Cache unbrauchbar – der Server liefert gleich frische Daten
                }
            }
        });
    }

    private void reloadLibrary(final boolean firstLoad) {
        final String server = Api.base;
        io.execute(new Runnable() {
            @Override
            public void run() {
                try {
                    JSONObject o = Api.get("/api/tv/library", 10000);
                    final Library lib = Library.parse(o);
                    final JSONObject session = o.optJSONObject("session");
                    o.remove("session");
                    o.put("_server", server);
                    FileOutputStream out = new FileOutputStream(cacheFile());
                    try {
                        out.write(o.toString().getBytes("UTF-8"));
                    } finally {
                        out.close();
                    }
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            if (server.equals(Api.base)) {
                                applyLibrary(lib, session);
                            }
                        }
                    });
                } catch (final IOException | JSONException e) {
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            onLibraryFailed(firstLoad);
                        }
                    });
                }
            }
        });
    }

    private void onLibraryFailed(boolean firstLoad) {
        if (library == null) {
            showOffline();
        } else if (firstLoad) {
            showToast(getString(R.string.rh_err_server));
        }
    }

    private void applyLibrary(Library lib, JSONObject session) {
        boolean first = library == null;
        library = lib;
        if (session != null) {
            updateSession(session);
        }
        if (msgMode == MSG_OFFLINE) {
            hideMessage();
        }
        if (TAB_FAV.equals(tab) && !lib.hasFavorites() || TAB_RECENT.equals(tab) && !lib.hasRecent()
                || !isSpecialTab(tab) && !lib.systemById.containsKey(tab)) {
            tab = TAB_ALL;
        }
        buildTabs();
        String keep = focusedGame != null ? focusedGame.id : (first ? Prefs.lastGame(this) : null);
        applyFilter(keep);
        if (first) {
            focusGrid();
            preparePairing();
        }
    }

    private static boolean isSpecialTab(String t) {
        return TAB_ALL.equals(t) || TAB_FAV.equals(t) || TAB_RECENT.equals(t);
    }

    private void buildTabs() {
        View focused = focusedView();
        String focusedKey = focused != null && focused.getParent() == tabs ? (String) focused.getTag() : null;
        tabs.removeAllViews();
        addChip(TAB_ALL, getString(R.string.rh_tab_all));
        if (library.hasFavorites()) {
            addChip(TAB_FAV, getString(R.string.rh_tab_favorites));
        }
        if (library.hasRecent()) {
            addChip(TAB_RECENT, getString(R.string.rh_tab_recent));
        }
        for (SystemInfo s : library.systems) {
            addChip(s.id, s.shortName);
        }
        updateChipStates();
        if (focusedKey != null) {
            View again = tabs.findViewWithTag(focusedKey);
            if (again != null) {
                again.requestFocus();
            }
        }
    }

    private void addChip(final String key, String label) {
        TextView chip = (TextView) LayoutInflater.from(this).inflate(R.layout.rh_chip, tabs, false);
        chip.setText(label);
        chip.setTag(key);
        chip.setTypeface(Fonts.bold());
        chip.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                ui.removeCallbacks(tabTask);
                selectTab(key);
                focusGrid();
            }
        });
        tabs.addView(chip);
    }

    private final Runnable tabTask = new Runnable() {
        @Override
        public void run() {
            if (pendingTab != null) {
                selectTab(pendingTab);
            }
        }
    };

    private void selectTab(String key) {
        boolean hadQuery = !query.isEmpty();
        if (key.equals(tab) && !hadQuery) {
            return;
        }
        tab = key;
        if (hadQuery) {
            setTyped("");
            ui.removeCallbacks(searchTask);
        }
        applyFilter(false);
        updateChipStates();
    }

    private void updateChipStates() {
        for (int i = 0; i < tabs.getChildCount(); i++) {
            View c = tabs.getChildAt(i);
            c.setSelected(query.isEmpty() && tab.equals(c.getTag()));
        }
    }

    private void applyFilter(boolean keepSelection) {
        applyFilter(keepSelection && focusedGame != null ? focusedGame.id : null);
    }

    private void applyFilter(String keepId) {
        if (library == null) {
            return;
        }
        List<Game> out = new ArrayList<>();
        boolean alphabetical = true;
        if (!query.isEmpty()) {
            List<String> tokens = Search.tokens(query);
            for (Game g : library.games) {
                if (Search.matches(g, tokens)) {
                    out.add(g);
                }
            }
        } else if (TAB_ALL.equals(tab)) {
            out.addAll(library.games);
        } else if (TAB_FAV.equals(tab)) {
            for (Game g : library.games) {
                if (g.favorite) {
                    out.add(g);
                }
            }
        } else if (TAB_RECENT.equals(tab)) {
            for (Game g : library.games) {
                if (g.lastPlayed > 0) {
                    out.add(g);
                }
            }
            Collections.sort(out, new Comparator<Game>() {
                @Override
                public int compare(Game a, Game b) {
                    return Long.compare(b.lastPlayed, a.lastPlayed);
                }
            });
            if (out.size() > 36) {
                out = new ArrayList<>(out.subList(0, 36));
            }
            alphabetical = false;
        } else {
            for (Game g : library.games) {
                if (tab.equals(g.system)) {
                    out.add(g);
                }
            }
        }
        boolean gridHadFocus = grid.hasFocus();
        shown = out;
        adapter.setItems(out);
        computeLetters(alphabetical);

        if (out.isEmpty()) {
            View f = focusedView();
            if (gridHadFocus || f == null || f == grid || f == rail) {
                if (!query.isEmpty()) {
                    searchBox.requestFocus();
                } else {
                    focusActiveChip();
                }
            }
            if (!query.isEmpty()) {
                showEmpty(getString(R.string.rh_empty_search, query));
            } else if (TAB_FAV.equals(tab)) {
                showEmpty(getString(R.string.rh_empty_favorites));
            } else {
                showEmpty(getString(R.string.rh_empty_library, Prefs.host(this)));
            }
            showGame(null, -1);
            return;
        }
        empty.setVisibility(View.GONE);
        int sel = 0;
        if (keepId != null) {
            for (int i = 0; i < out.size(); i++) {
                if (out.get(i).id.equals(keepId)) {
                    sel = i;
                    break;
                }
            }
        }
        grid.setSelectedPosition(sel);
        showGame(out.get(sel), sel);
        if (gridHadFocus) {
            focusGrid();
        }
    }

    private void computeLetters(boolean alphabetical) {
        int n = shown.size();
        letterOfPos = new int[n];
        if (!alphabetical || n < RAIL_MIN_GAMES) {
            letters = new String[0];
            letterStart = new int[0];
            rail.setLetters(letters);
            rail.setVisibility(View.INVISIBLE);
            if (rail.hasFocus()) {
                focusGrid();
            }
            return;
        }
        List<String> ls = new ArrayList<>();
        List<Integer> starts = new ArrayList<>();
        for (int i = 0; i < n; i++) {
            String l = shown.get(i).letter;
            if (ls.isEmpty() || !ls.get(ls.size() - 1).equals(l)) {
                ls.add(l);
                starts.add(i);
            }
            letterOfPos[i] = ls.size() - 1;
        }
        letters = ls.toArray(new String[0]);
        letterStart = new int[starts.size()];
        for (int i = 0; i < starts.size(); i++) {
            letterStart[i] = starts.get(i);
        }
        rail.setLetters(letters);
        rail.setVisibility(letters.length > 1 ? View.VISIBLE : View.INVISIBLE);
    }

    private void showEmpty(String text) {
        empty.setText(text);
        empty.setVisibility(View.VISIBLE);
    }

    // ------------------------------------------------------------------ Gewähltes Spiel
    @Override
    public SystemInfo systemOf(Game game) {
        return library == null ? null : library.systemById.get(game.system);
    }

    @Override
    public boolean isRunning(Game game) {
        return game != null && game.id.equals(runningGameId);
    }

    @Override
    public void onGameFocused(int position, Game game) {
        if (game != focusedGame) {
            showGame(game, position);
        }
        adapter.prefetch(position + COLUMNS, position + COLUMNS * 3);
    }

    @Override
    public void onGameClicked(int position, Game game) {
        launch(game);
    }

    private void showGame(Game g, int pos) {
        focusedGame = g;
        focusedPos = pos;
        if (g == null) {
            title.setText("");
            sysName.setText("");
            meta.setText("");
            sysDot.setVisibility(View.INVISIBLE);
            buildHints(false);
            scheduleBackdrop(null);
            return;
        }
        title.setText(g.title);
        SystemInfo s = systemOf(g);
        sysDot.setVisibility(View.VISIBLE);
        sysDot.getBackground().mutate().setTint(s != null ? s.color : 0xFFFFFFFF);
        sysName.setText(s != null ? s.name : g.system);
        StringBuilder m = new StringBuilder();
        boolean running = isRunning(g);
        if (running) {
            appendMeta(m, getString(R.string.rh_session_running));
        }
        appendMeta(m, g.year);
        appendMeta(m, g.genre);
        if (!g.players.isEmpty() && !"1".equals(g.players)) {
            appendMeta(m, getString(R.string.rh_players, g.players.replace('-', '–')));
        }
        appendMeta(m, g.developer);
        appendMeta(m, playtimeText(this, g.playtime));
        meta.setText(m);
        buildHints(running);
        if (pos >= 0 && pos < letterOfPos.length && letters.length > 0) {
            rail.setCurrent(letterOfPos[pos]);
        }
        scheduleBackdrop(g);
    }

    private static void appendMeta(StringBuilder m, String part) {
        if (part == null || part.isEmpty()) {
            return;
        }
        if (m.length() > 0) {
            m.append(" ");
        }
        m.append(part);
    }

    private void buildHints(boolean running) {
        hints.removeAllViews();
        addHint(getString(R.string.rh_key_ok), 0, getString(running ? R.string.rh_hint_resume : R.string.rh_hint_play));
        addHint("", R.drawable.rh_ic_menu, getString(R.string.rh_hint_menu));
        if (letters.length > 1) {
            addHint("«  »", 0, getString(R.string.rh_hint_letters));
        }
    }

    private void addHint(String key, int icon, String label) {
        View h = LayoutInflater.from(this).inflate(R.layout.rh_hint, hints, false);
        TextView k = h.findViewById(R.id.rh_hint_key);
        TextView l = h.findViewById(R.id.rh_hint_label);
        k.setText(key);
        k.setTypeface(Fonts.bold());
        if (icon != 0) {
            k.setCompoundDrawablesWithIntrinsicBounds(icon, 0, 0, 0);
        }
        l.setText(label);
        l.setTypeface(Fonts.text());
        hints.addView(h);
    }

    private final Runnable backdropTask = new Runnable() {
        @Override
        public void run() {
            final Game g = pendingBackdrop;
            showHero(g);
            final String url = g != null && g.hasCover() ? Api.backdropUrl(g) : null;
            if (url == null ? currentBackdropUrl == null : url.equals(currentBackdropUrl)) {
                return;
            }
            currentBackdropUrl = url;
            if (url == null) {
                crossfadeBackdrop(null);
                return;
            }
            images.load(bgFront, url, 256, false, new ImageLoader.Callback() {
                @Override
                public void onLoaded(ImageLoader.Entry e, boolean immediate) {
                    if (url.equals(currentBackdropUrl)) {
                        crossfadeBackdrop(e.bitmap);
                    }
                }
            });
        }
    };

    /** Spielszene oben rechts (geladene Snaps von libretro-thumbnails). */
    private void showHero(Game g) {
        final String url = g != null && g.hasSnap() ? Api.snapUrl(g) : null;
        if (url == null ? currentHeroUrl == null : url.equals(currentHeroUrl)) {
            return;
        }
        currentHeroUrl = url;
        if (url == null) {
            hero.show(null);
            return;
        }
        images.load(heroTarget, url, 640, false, new ImageLoader.Callback() {
            @Override
            public void onLoaded(ImageLoader.Entry e, boolean immediate) {
                if (url.equals(currentHeroUrl)) {
                    hero.show(e.bitmap);
                }
            }
        });
    }

    /** Für Tests. */
    HeroImage hero() {
        return hero;
    }

    static String playtimeText(android.content.Context c, int seconds) {
        if (seconds < 60) {
            return "";
        }
        if (seconds < 3600) {
            return c.getString(R.string.rh_playtime_min, seconds / 60);
        }
        double h = seconds / 3600.0;
        String v = h < 10 ? String.format(java.util.Locale.GERMAN, "%.1f", h).replace(",0", "")
                : String.valueOf(Math.round(h));
        return c.getString(R.string.rh_playtime_h, v);
    }

    private void scheduleBackdrop(Game g) {
        pendingBackdrop = g;
        ui.removeCallbacks(backdropTask);
        ui.postDelayed(backdropTask, 240);
    }

    /** Altes Bild oben ausblenden, neues liegt schon darunter. */
    private void crossfadeBackdrop(Bitmap next) {
        if (next == currentBackdrop) {
            return;
        }
        bgFade.animate().cancel();
        bgFade.setImageBitmap(currentBackdrop);
        bgFade.setAlpha(currentBackdrop == null ? 0f : 1f);
        bgFront.setImageBitmap(next);
        currentBackdrop = next;
        bgFade.animate().alpha(0f).setDuration(480).start();
    }

    // ------------------------------------------------------------------ A–Z
    @Override
    public void onLetterPicked(int index) {
        jumpToLetter(index, false);
    }

    private void jumpLetter(int delta) {
        if (letters.length < 2 || shown.isEmpty()) {
            return;
        }
        int pos = Math.max(0, grid.getSelectedPosition());
        int cur = pos < letterOfPos.length ? letterOfPos[pos] : 0;
        int next = Math.max(0, Math.min(letters.length - 1, cur + delta));
        if (next != cur) {
            jumpToLetter(next, grid.hasFocus());
        }
    }

    private void jumpToLetter(int index, boolean keepGridFocus) {
        if (index < 0 || index >= letterStart.length) {
            return;
        }
        int pos = letterStart[index];
        grid.setSelectedPosition(pos);
        rail.setCurrent(index);
        showGame(shown.get(pos), pos);
        if (keepGridFocus) {
            focusGrid();
        }
        showBubble(letters[index]);
    }

    private final Runnable hideBubble = new Runnable() {
        @Override
        public void run() {
            bubble.animate().alpha(0f).setDuration(220).start();
        }
    };

    private void showBubble(String letter) {
        bubble.setText(letter);
        bubble.animate().cancel();
        bubble.setAlpha(1f);
        ui.removeCallbacks(hideBubble);
        ui.postDelayed(hideBubble, 650);
    }

    // ------------------------------------------------------------------ Fokus & Tasten
    private void focusGrid() {
        if (shown.isEmpty()) {
            focusActiveChip();
            return;
        }
        int sel = grid.getSelectedPosition();
        if (sel < 0 || sel >= shown.size()) {
            sel = 0;
            grid.setSelectedPosition(0);
        }
        RecyclerView.ViewHolder vh = grid.findViewHolderForAdapterPosition(sel);
        if (vh != null && vh.itemView.requestFocus()) {
            gridFocusPending = false;
            return;
        }
        // Raster noch nicht ausgelegt: Fokus vorerst aufs Raster, nach dem nächsten Layout auf die Kachel
        grid.requestFocus();
        if (!gridFocusPending) {
            gridFocusPending = true;
            grid.getViewTreeObserver().addOnGlobalLayoutListener(new ViewTreeObserver.OnGlobalLayoutListener() {
                @Override
                public void onGlobalLayout() {
                    if (grid.getChildCount() == 0) {
                        return;
                    }
                    grid.getViewTreeObserver().removeOnGlobalLayoutListener(this);
                    // nur wenn seither niemand den Fokus bewegt hat (navigate/Suche heben den Wunsch auf)
                    if (gridFocusPending) {
                        gridFocusPending = false;
                        if (!overlayOpen()) {
                            focusGrid();
                        }
                    }
                }
            });
        }
    }

    private void focusActiveChip() {
        gridFocusPending = false;
        View chip = query.isEmpty() ? tabs.findViewWithTag(tab) : null;
        if (chip == null && !query.isEmpty()) {
            searchBox.requestFocus();
            return;
        }
        if (chip == null && tabs.getChildCount() > 0) {
            chip = tabs.getChildAt(0);
        }
        if (chip != null) {
            ui.removeCallbacks(tabTask);
            pendingTab = null;
            chip.requestFocus();
        }
    }

    private void focusSearch() {
        openKeyboard();
    }

    private boolean overlayOpen() {
        return menuLayer.getVisibility() == View.VISIBLE || msgLayer.getVisibility() == View.VISIBLE
                || launchLayer.getVisibility() == View.VISIBLE || kbLayer.getVisibility() == View.VISIBLE;
    }

    private int gridPosition(View v) {
        if (v == null) {
            return -1;
        }
        View item = grid.findContainingItemView(v);
        return item == null ? -1 : grid.getChildAdapterPosition(item);
    }

    private boolean inHeader(View v) {
        while (v != null && v != root) {
            if (v == tabs || v == searchBox || v == settingsButton) {
                return true;
            }
            v = v.getParent() instanceof View ? (View) v.getParent() : null;
        }
        return false;
    }

    /** Eine Richtung weiter – für Fernbedienung und Controller (über den Server) gleich. */
    private void navigate(int dir) {
        gridFocusPending = false;
        View f = focusedView();
        if (launchLayer.getVisibility() == View.VISIBLE) {
            return;
        }
        if (keyboardOpen()) {
            keyboard.move(dir);
            return;
        }
        if (menuLayer.getVisibility() == View.VISIBLE || msgLayer.getVisibility() == View.VISIBLE) {
            if (f == null || !(menuLayer.getVisibility() == View.VISIBLE ? menuItems : msgButtons).hasFocus()) {
                focusFirstOverlayButton();
                return;
            }
            moveFocus(f, dir);
            return;
        }
        if (f == null || f == root || f == grid) {
            focusGrid();
            return;
        }
        if (f == rail) {
            if (dir == View.FOCUS_UP) {
                rail.step(-1);
            } else if (dir == View.FOCUS_DOWN) {
                rail.step(1);
            } else if (dir == View.FOCUS_LEFT) {
                focusGrid();
            }
            return;
        }
        int pos = gridPosition(f);
        if (pos >= 0) {
            int col = pos % COLUMNS;
            int count = shown.size();
            if (dir == View.FOCUS_UP && pos < COLUMNS) {
                focusActiveChip();
                return;
            }
            if (dir == View.FOCUS_RIGHT && (col == COLUMNS - 1 || pos == count - 1)) {
                if (rail.getVisibility() == View.VISIBLE) {
                    rail.requestFocus();
                }
                return;
            }
            if (dir == View.FOCUS_LEFT && col == 0) {
                return;
            }
            if (dir == View.FOCUS_DOWN && pos + COLUMNS >= count) {
                int lastRowStart = (count - 1) / COLUMNS * COLUMNS;
                if (pos < lastRowStart) {
                    grid.setSelectedPositionSmooth(count - 1);
                }
                return;
            }
            moveFocus(f, dir);
            return;
        }
        if (inHeader(f)) {
            if (dir == View.FOCUS_DOWN) {
                focusGrid();
                return;
            }
            if (dir == View.FOCUS_UP) {
                return;
            }
            moveFocus(f, dir);
            View now = focusedView();
            if (now != null && now != f && now.getParent() == tabs) {
                // beim Darüberfahren umschalten, kurz verzögert damit schnelles Wandern flüssig bleibt
                pendingTab = (String) now.getTag();
                ui.removeCallbacks(tabTask);
                ui.postDelayed(tabTask, 170);
            }
            return;
        }
        moveFocus(f, dir);
    }

    private static void moveFocus(View f, int dir) {
        if (f == null) {
            return;
        }
        View next = f.focusSearch(dir);
        if (next != null && next != f) {
            next.requestFocus(dir);
        }
    }

    private static int direction(int keyCode) {
        switch (keyCode) {
            case KeyEvent.KEYCODE_DPAD_UP:
                return View.FOCUS_UP;
            case KeyEvent.KEYCODE_DPAD_DOWN:
                return View.FOCUS_DOWN;
            case KeyEvent.KEYCODE_DPAD_LEFT:
                return View.FOCUS_LEFT;
            default:
                return View.FOCUS_RIGHT;
        }
    }

    @Override
    public boolean dispatchKeyEvent(KeyEvent e) {
        int code = e.getKeyCode();
        boolean down = e.getAction() == KeyEvent.ACTION_DOWN;
        boolean up = e.getAction() == KeyEvent.ACTION_UP;
        View f = focusedView();
        switch (code) {
            case KeyEvent.KEYCODE_DPAD_UP:
            case KeyEvent.KEYCODE_DPAD_DOWN:
            case KeyEvent.KEYCODE_DPAD_LEFT:
            case KeyEvent.KEYCODE_DPAD_RIGHT:
                if (down) {
                    navigate(direction(code));
                }
                return true;
            case KeyEvent.KEYCODE_DPAD_CENTER:
            case KeyEvent.KEYCODE_ENTER:
            case KeyEvent.KEYCODE_NUMPAD_ENTER:
                if (keyboardOpen()) {
                    if (up) {
                        keyboard.press();
                    }
                    return true;
                }
                if (f == rail) {
                    if (up) {
                        focusGrid();
                    }
                    return true;
                }
                return super.dispatchKeyEvent(e);
            case KeyEvent.KEYCODE_BUTTON_A:
                if (up) {
                    pressOk();
                }
                return true;
            case KeyEvent.KEYCODE_BACK:
            case KeyEvent.KEYCODE_BUTTON_B:
            case KeyEvent.KEYCODE_ESCAPE:
                if (up && !e.isCanceled()) {
                    onBackAction();
                }
                return true;
            case KeyEvent.KEYCODE_MENU:
            case KeyEvent.KEYCODE_BUTTON_START:
                if (up) {
                    handleNav("start");
                }
                return true;
            case KeyEvent.KEYCODE_BUTTON_Y:
                if (up) {
                    handleNav("y");
                }
                return true;
            case KeyEvent.KEYCODE_BUTTON_X:
            case KeyEvent.KEYCODE_BUTTON_SELECT:
            case KeyEvent.KEYCODE_SEARCH:
            case KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE:
                if (up) {
                    handleNav("x");
                }
                return true;
            case KeyEvent.KEYCODE_BUTTON_L1:
            case KeyEvent.KEYCODE_MEDIA_REWIND:
                if (down) {
                    handleNav("l1");
                }
                return true;
            case KeyEvent.KEYCODE_BUTTON_R1:
            case KeyEvent.KEYCODE_MEDIA_FAST_FORWARD:
                if (down) {
                    handleNav("r1");
                }
                return true;
            case KeyEvent.KEYCODE_DEL:
                if (keyboardOpen()) {
                    if (down) {
                        keyboard.backspace();
                    }
                    return true;
                }
                return super.dispatchKeyEvent(e);
            default:
                // echte Tastatur (USB/Bluetooth am Fire TV): Buchstaben direkt in die Suche
                int ch = e.getUnicodeChar();
                if (ch > 0 && (Character.isLetterOrDigit(ch) || ch == ' ')) {
                    if (down) {
                        if (!keyboardOpen()) {
                            openKeyboard();
                        }
                        if (keyboardOpen()) {
                            keyboard.type(String.valueOf((char) ch));
                        }
                    }
                    return true;
                }
                return super.dispatchKeyEvent(e);
        }
    }

    private void pressOk() {
        if (keyboardOpen()) {
            keyboard.press();
            return;
        }
        View f = focusedView();
        if (f == rail) {
            focusGrid();
        } else if (f != null) {
            f.performClick();
        }
    }

    private void onBackAction() {
        if (keyboardOpen()) {
            closeKeyboard(false);
            return;
        }
        if (msgLayer.getVisibility() == View.VISIBLE) {
            if (msgMode == MSG_OFFLINE) {
                finish();
            } else {
                hideMessage();
            }
            return;
        }
        if (menuLayer.getVisibility() == View.VISIBLE) {
            closeMenu();
            return;
        }
        if (launchLayer.getVisibility() == View.VISIBLE) {
            launchToken++;
            launching = false;
            hideLaunch();
            return;
        }
        View f = focusedView();
        if (!query.isEmpty() || !typed.isEmpty()) {
            setTyped("");
            ui.removeCallbacks(searchTask);
            applyFilter(false);
            updateChipStates();
            focusGrid();
            return;
        }
        if (f == searchBox || f == rail) {
            focusGrid();
            return;
        }
        if (gridPosition(f) >= 0) {
            focusActiveChip();
            return;
        }
        if (!TAB_ALL.equals(tab)) {
            selectTab(TAB_ALL);
            View all = tabs.findViewWithTag(TAB_ALL);
            if (all != null) {
                all.requestFocus();
            }
            return;
        }
        finish();
    }

    // ------------------------------------------------------------------ Server-Ereignisse
    @Override
    public void onServerEvent(JSONObject ev) {
        String type = ev.optString("type");
        if ("nav".equals(type)) {
            if (resumed && !launching && !GameMenu.isOpen() && !ev.optBoolean("capture")) {
                handleNav(ev.optString("action"));
            }
        } else if ("session".equals(type)) {
            updateSession(ev);
        } else if ("library".equals(type) || "covers".equals(type)) {
            ui.removeCallbacks(libraryChanged);
            ui.postDelayed(libraryChanged, 800);
        } else if ("error".equals(type) && resumed) {
            if (launching && !streamStarted) {
                failLaunch(getString(R.string.rh_err_launch), ev.optString("message"));
            } else {
                showToast(ev.optString("message"));
            }
        }
    }

    @Override
    public void onSocketState(boolean connected) {
        // nichts anzuzeigen – die Bibliothek bleibt bedienbar
    }

    private final Runnable libraryChanged = new Runnable() {
        @Override
        public void run() {
            reloadLibrary(false);
        }
    };

    private void handleNav(String action) {
        if (keyboardOpen()) {
            switch (action) {
                case "up":
                    keyboard.move(View.FOCUS_UP);
                    return;
                case "down":
                    keyboard.move(View.FOCUS_DOWN);
                    return;
                case "left":
                    keyboard.move(View.FOCUS_LEFT);
                    return;
                case "right":
                    keyboard.move(View.FOCUS_RIGHT);
                    return;
                case "a":
                    keyboard.press();
                    return;
                case "y":
                case "l1":
                    keyboard.backspace();
                    return;
                case "r1":
                    keyboard.type(" ");
                    return;
                case "b":
                    closeKeyboard(false);
                    return;
                case "x":
                case "select":
                case "start":
                case "home":
                    closeKeyboard(true);
                    return;
                default:
                    return;
            }
        }
        switch (action) {
            case "up":
                navigate(View.FOCUS_UP);
                break;
            case "down":
                navigate(View.FOCUS_DOWN);
                break;
            case "left":
                navigate(View.FOCUS_LEFT);
                break;
            case "right":
                navigate(View.FOCUS_RIGHT);
                break;
            case "a":
                pressOk();
                break;
            case "b":
                onBackAction();
                break;
            case "y":
                toggleFavorite(focusedGame);
                break;
            case "x":
            case "select":
                focusSearch();
                break;
            case "start":
            case "home":
                toggleMenu();
                break;
            case "l1":
                if (!overlayOpen()) {
                    jumpLetter(-1);
                }
                break;
            case "r1":
                if (!overlayOpen()) {
                    jumpLetter(1);
                }
                break;
            default:
                break;
        }
    }

    private void updateSession(JSONObject s) {
        JSONObject game = s.optJSONObject("game");
        String running = "playing".equals(s.optString("state")) && game != null ? game.optString("id", null) : null;
        if (running == null ? runningGameId == null : running.equals(runningGameId)) {
            return;
        }
        String before = runningGameId;
        runningGameId = running;
        refreshTile(before);
        refreshTile(running);
        if (focusedGame != null && (focusedGame.id.equals(before) || focusedGame.id.equals(running))) {
            showGame(focusedGame, focusedPos);
        }
        if (before != null && running == null && resumed && library != null) {
            // Spiel zu Ende: "Zuletzt gespielt" aktualisieren
            reloadLibrary(false);
        }
    }

    private void refreshTile(String gameId) {
        if (gameId == null || library == null) {
            return;
        }
        Game g = library.gameById.get(gameId);
        int i = adapter.indexOf(g);
        if (i >= 0) {
            adapter.notifyItemChanged(i);
        }
    }

    // ------------------------------------------------------------------ Spielstart
    private void launch(final Game g) {
        if (launching || g == null) {
            return;
        }
        launching = true;
        streamStarted = false;
        final int token = ++launchToken;
        showLaunch(g);
        final String host = Prefs.host(this);
        io.execute(new Runnable() {
            @Override
            public void run() {
                try {
                    JSONObject req = new JSONObject().put("game_id", g.id).put("mode", "app");
                    JSONObject r = Api.post("/api/launch", req, 15000);
                    if ("start_stream".equals(r.optString("action"))) {
                        // Der vorige Stream muss in Sunshine erst ganz zu Ende sein. Beim Beenden
                        // räumt er auf und vergisst dabei den Spielwunsch – danach also neu anmelden.
                        boolean waited = moonlight.ensureIdle(host, new Runnable() {
                            @Override
                            public void run() {
                                setLaunchStatus(token, getString(R.string.rh_launch_previous));
                            }
                        });
                        if (waited) {
                            r = Api.post("/api/launch", req, 15000);
                        }
                    }
                    JSONObject ml = r.optJSONObject("moonlight");
                    String appName = ml != null ? ml.optString("app_name", "RetroHub") : "RetroHub";
                    setLaunchStatus(token, getString(R.string.rh_launch_connecting));
                    final Intent intent = moonlight.prepareStream(host, appName, pairingUi);
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            if (token == launchToken && launching) {
                                startActivity(intent);
                                overridePendingTransition(android.R.anim.fade_in, android.R.anim.fade_out);
                            }
                        }
                    });
                } catch (MoonlightLink.OfflineException e) {
                    failLaunchAsync(token, getString(R.string.rh_err_sunshine), getString(R.string.rh_err_sunshine_text, host));
                } catch (MoonlightLink.AppMissingException e) {
                    failLaunchAsync(token, getString(R.string.rh_err_launch), getString(R.string.rh_err_app_missing, e.getMessage()));
                } catch (MoonlightLink.PairingException e) {
                    failLaunchAsync(token, getString(R.string.rh_pair_failed), e.getMessage());
                } catch (Api.HttpError e) {
                    failLaunchAsync(token, getString(R.string.rh_err_launch), e.getMessage());
                } catch (IOException e) {
                    failLaunchAsync(token, getString(R.string.rh_err_server), getString(R.string.rh_err_server_text, host));
                } catch (JSONException e) {
                    failLaunchAsync(token, getString(R.string.rh_err_launch), e.getMessage());
                }
            }
        });
    }

    private void setLaunchStatus(final int token, final String text) {
        ui.post(new Runnable() {
            @Override
            public void run() {
                if (token == launchToken) {
                    launchStatus.setText(text);
                }
            }
        });
    }

    private void failLaunchAsync(final int token, final String head, final String text) {
        ui.post(new Runnable() {
            @Override
            public void run() {
                if (token == launchToken && launching) {
                    failLaunch(head, text);
                }
            }
        });
    }

    private void failLaunch(String head, String text) {
        launching = false;
        launchToken++;
        hideLaunch();
        showMessage(MSG_ERROR, head, text, null, false);
        addMessageButton(getString(R.string.rh_close), new Runnable() {
            @Override
            public void run() {
                hideMessage();
            }
        });
        focusFirstOverlayButton();
    }

    private void showLaunch(Game g) {
        saveFocus();
        main.setDescendantFocusability(ViewGroup.FOCUS_BLOCK_DESCENDANTS);
        launchLayer.setFocusable(true);
        launchLayer.setFocusableInTouchMode(true);
        SystemInfo s = systemOf(g);
        launchTitle.setText(g.title);
        launchSystem.setText(s != null ? s.name : "");
        launchStatus.setText(getString(isRunning(g) ? R.string.rh_launch_connecting : R.string.rh_launch_preparing));
        ImageLoader.Entry e = images.cached(adapter.coverUrl(g));
        if (e != null) {
            launchCover.setImageBitmap(e.bitmap);
            launchGlow.setImageBitmap(e.tiny);
        } else {
            launchCover.setImageDrawable(null);
            launchGlow.setImageDrawable(null);
        }
        launchLayer.setAlpha(0f);
        launchLayer.setVisibility(View.VISIBLE);
        launchLayer.requestFocus();
        launchLayer.animate().alpha(1f).setDuration(180).start();
    }

    private void hideLaunch() {
        if (launchLayer.getVisibility() != View.VISIBLE) {
            return;
        }
        launchLayer.setVisibility(View.GONE);
        if (!overlayOpen()) {
            main.setDescendantFocusability(ViewGroup.FOCUS_AFTER_DESCENDANTS);
            restoreFocus();
        }
    }

    private final MoonlightLink.PairingUi pairingUi = new MoonlightLink.PairingUi() {
        @Override
        public void onPairing(final String manualPin) {
            ui.post(new Runnable() {
                @Override
                public void run() {
                    showPairing(manualPin);
                }
            });
        }

        @Override
        public void onPairingDone(final boolean ok) {
            ui.post(new Runnable() {
                @Override
                public void run() {
                    if (msgMode == MSG_PAIRING) {
                        hideMessage();
                    }
                    if (ok) {
                        showToast(getString(R.string.rh_pair_done));
                    }
                }
            });
        }
    };

    private void showPairing(String manualPin) {
        showMessage(MSG_PAIRING, getString(R.string.rh_pair_title),
                getString(manualPin == null ? R.string.rh_pair_auto : R.string.rh_pair_manual), manualPin, manualPin == null);
        addMessageButton(getString(R.string.rh_close), new Runnable() {
            @Override
            public void run() {
                hideMessage();
            }
        });
        focusFirstOverlayButton();
    }

    /** Beim ersten Start schon koppeln, damit das erste Spiel ohne Wartezeit startet. */
    private void preparePairing() {
        if (prepared) {
            return;
        }
        prepared = true;
        final String host = Prefs.host(this);
        io.execute(new Runnable() {
            @Override
            public void run() {
                try {
                    moonlight.prepare(host, pairingUi);
                } catch (IOException e) {
                    // Sunshine aus oder Koppeln abgebrochen – beim Spielstart erneut
                    prepared = false;
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            if (msgMode == MSG_PAIRING) {
                                hideMessage();
                            }
                        }
                    });
                }
            }
        });
    }

    // ------------------------------------------------------------------ Favoriten & Menü
    private void toggleFavorite(final Game g) {
        if (g == null || library == null || overlayOpen()) {
            return;
        }
        final boolean fav = !g.favorite;
        boolean hadFavorites = library.hasFavorites();
        g.favorite = fav;
        refreshTile(g.id);
        showToast(getString(fav ? R.string.rh_fav_added : R.string.rh_fav_removed, g.title));
        if (hadFavorites != library.hasFavorites()) {
            buildTabs();
        }
        io.execute(new Runnable() {
            @Override
            public void run() {
                try {
                    Api.post("/api/games/" + Api.enc(g.id) + "/favorite", new JSONObject().put("favorite", fav), 6000);
                } catch (IOException | JSONException e) {
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            g.favorite = !fav;
                            refreshTile(g.id);
                            showToast(getString(R.string.rh_err_server));
                        }
                    });
                }
            }
        });
    }

    private void toggleMenu() {
        if (menuLayer.getVisibility() == View.VISIBLE) {
            closeMenu();
        } else if (!overlayOpen()) {
            openMenu(gridPosition(focusedView()) >= 0 ? focusedGame : null);
        }
    }

    private void openMenu(final Game g) {
        if (overlayOpen()) {
            return;
        }
        saveFocus();
        menuItems.removeAllViews();
        if (g != null) {
            menuTitle.setText(g.title);
            SystemInfo s = systemOf(g);
            menuSub.setText(s != null ? s.name : "");
            menuSub.setVisibility(View.VISIBLE);
            addMenuItem(getString(g.favorite ? R.string.rh_menu_fav_remove : R.string.rh_menu_fav_add), new Runnable() {
                @Override
                public void run() {
                    closeMenu();
                    toggleFavorite(g);
                }
            });
        } else {
            menuTitle.setText(getString(R.string.rh_menu_general));
            menuSub.setVisibility(View.GONE);
        }
        if (runningGameId != null) {
            addMenuItem(getString(R.string.rh_menu_stop), new Runnable() {
                @Override
                public void run() {
                    closeMenu();
                    stopRunningGame();
                }
            });
        }
        addMenuItem(getString(R.string.rh_menu_controllers), new Runnable() {
            @Override
            public void run() {
                closeMenu();
                startActivity(new Intent(LauncherActivity.this, ControllersActivity.class));
            }
        });
        addMenuItem(getString(R.string.rh_menu_stream_settings), new Runnable() {
            @Override
            public void run() {
                closeMenu();
                startActivity(new Intent(LauncherActivity.this, StreamSettings.class));
            }
        });
        final SharedPreferences moonlightPrefs = PreferenceManager.getDefaultSharedPreferences(this);
        final boolean perf = moonlightPrefs.getBoolean(PERF_OVERLAY_KEY, false);
        addMenuItem(getString(perf ? R.string.rh_menu_perf_off : R.string.rh_menu_perf_on), new Runnable() {
            @Override
            public void run() {
                closeMenu();
                moonlightPrefs.edit().putBoolean(PERF_OVERLAY_KEY, !perf).apply();
                showToast(getString(perf ? R.string.rh_perf_off : R.string.rh_perf_on));
            }
        });
        addMenuItem(getString(R.string.rh_menu_reload), new Runnable() {
            @Override
            public void run() {
                closeMenu();
                reloadLibrary(true);
            }
        });
        addMenuItem(getString(R.string.rh_menu_repair), new Runnable() {
            @Override
            public void run() {
                closeMenu();
                repair();
            }
        });
        addMenuItem(getString(R.string.rh_menu_server), new Runnable() {
            @Override
            public void run() {
                closeMenu();
                startActivityForResult(new Intent(LauncherActivity.this, SetupActivity.class)
                        .putExtra(SetupActivity.EXTRA_CHANGE, true), REQ_SETUP);
            }
        });
        addMenuItem(getString(R.string.rh_menu_moonlight), new Runnable() {
            @Override
            public void run() {
                closeMenu();
                startActivity(new Intent(LauncherActivity.this, PcView.class));
            }
        });
        menuAbout.setText(getString(R.string.rh_menu_about, appVersion(), Prefs.host(this),
                getString(R.string.rh_moonlight_version)));
        main.setDescendantFocusability(ViewGroup.FOCUS_BLOCK_DESCENDANTS);
        menuLayer.setAlpha(0f);
        menuLayer.setVisibility(View.VISIBLE);
        menuLayer.animate().alpha(1f).setDuration(150).start();
        focusFirstOverlayButton();
    }

    private void addMenuItem(String label, final Runnable action) {
        TextView b = (TextView) LayoutInflater.from(this).inflate(R.layout.rh_button, menuItems, false);
        b.setText(label);
        b.setTypeface(Fonts.bold());
        b.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                action.run();
            }
        });
        menuItems.addView(b);
    }

    private void closeMenu() {
        if (menuLayer.getVisibility() != View.VISIBLE) {
            return;
        }
        menuLayer.setVisibility(View.GONE);
        if (!overlayOpen()) {
            main.setDescendantFocusability(ViewGroup.FOCUS_AFTER_DESCENDANTS);
            restoreFocus();
        }
    }

    private void stopRunningGame() {
        io.execute(new Runnable() {
            @Override
            public void run() {
                try {
                    Api.post("/api/session/stop-game", null, 8000);
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            showToast(getString(R.string.rh_game_stopped));
                        }
                    });
                } catch (IOException e) {
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            showToast(getString(R.string.rh_err_server));
                        }
                    });
                }
            }
        });
    }

    private void repair() {
        showToast(getString(R.string.rh_paired_again));
        io.execute(new Runnable() {
            @Override
            public void run() {
                try {
                    moonlight.forget();
                } catch (IOException ignored) {
                    // dann eben beim nächsten Start
                }
                ui.post(new Runnable() {
                    @Override
                    public void run() {
                        prepared = false;
                        preparePairing();
                    }
                });
            }
        });
    }

    private String appVersion() {
        try {
            return getPackageManager().getPackageInfo(getPackageName(), 0).versionName;
        } catch (PackageManager.NameNotFoundException e) {
            return "?";
        }
    }

    // ------------------------------------------------------------------ Meldungen
    private void showOffline() {
        final String host = Prefs.host(this);
        showMessage(MSG_OFFLINE, getString(R.string.rh_err_server), getString(R.string.rh_err_server_text, host), null, false);
        addMessageButton(getString(R.string.rh_retry), new Runnable() {
            @Override
            public void run() {
                msgProgress.setVisibility(View.VISIBLE);
                reloadLibrary(true);
            }
        });
        addMessageButton(getString(R.string.rh_change_server), new Runnable() {
            @Override
            public void run() {
                startActivityForResult(new Intent(LauncherActivity.this, SetupActivity.class)
                        .putExtra(SetupActivity.EXTRA_CHANGE, true), REQ_SETUP);
            }
        });
        focusFirstOverlayButton();
        // selbst weiter versuchen, falls der Container gerade erst startet
        ui.removeCallbacks(offlineRetry);
        ui.postDelayed(offlineRetry, 6000);
    }

    private final Runnable offlineRetry = new Runnable() {
        @Override
        public void run() {
            if (msgMode == MSG_OFFLINE && resumed) {
                reloadLibrary(true);
            }
        }
    };

    private void showMessage(int mode, String head, String text, String pin, boolean progress) {
        if (msgLayer.getVisibility() != View.VISIBLE && menuLayer.getVisibility() != View.VISIBLE
                && launchLayer.getVisibility() != View.VISIBLE) {
            saveFocus();
        }
        msgMode = mode;
        msgTitle.setText(head);
        msgText.setText(text);
        msgPin.setText(pin == null ? "" : pin);
        msgPin.setVisibility(pin == null ? View.GONE : View.VISIBLE);
        msgProgress.setVisibility(progress ? View.VISIBLE : View.GONE);
        msgButtons.removeAllViews();
        main.setDescendantFocusability(ViewGroup.FOCUS_BLOCK_DESCENDANTS);
        msgLayer.setVisibility(View.VISIBLE);
    }

    private void addMessageButton(String label, final Runnable action) {
        TextView b = (TextView) LayoutInflater.from(this).inflate(R.layout.rh_button, msgButtons, false);
        b.setText(label);
        b.setTypeface(Fonts.bold());
        b.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                action.run();
            }
        });
        msgButtons.addView(b);
    }

    private void hideMessage() {
        ui.removeCallbacks(offlineRetry);
        if (msgLayer.getVisibility() != View.VISIBLE) {
            msgMode = MSG_NONE;
            return;
        }
        msgMode = MSG_NONE;
        msgLayer.setVisibility(View.GONE);
        if (!overlayOpen()) {
            main.setDescendantFocusability(ViewGroup.FOCUS_AFTER_DESCENDANTS);
            restoreFocus();
        }
    }

    private void focusFirstOverlayButton() {
        LinearLayout box = msgLayer.getVisibility() == View.VISIBLE ? msgButtons
                : menuLayer.getVisibility() == View.VISIBLE ? menuItems : null;
        if (box != null && box.getChildCount() > 0) {
            box.getChildAt(0).requestFocus();
        }
    }

    private void saveFocus() {
        View f = focusedView();
        if (f != null && f != root && !overlayOpen()) {
            focusBeforeOverlay = f;
        }
    }

    private void restoreFocus() {
        View f = focusBeforeOverlay;
        focusBeforeOverlay = null;
        if (f != null && f.isAttachedToWindow() && f.isShown() && gridPosition(f) < 0 && f.requestFocus()) {
            return;
        }
        focusGrid();
    }

    private final Runnable hideToast = new Runnable() {
        @Override
        public void run() {
            toast.animate().alpha(0f).setDuration(250).start();
        }
    };

    /** RetroHub hat ein hängendes Streaming-Fenster geschlossen. */
    private void showStreamClosed(String moonlightError) {
        if (moonlightError.isEmpty()) {
            showToast(getString(R.string.rh_stream_hung));
            return;
        }
        showMessage(MSG_ERROR, getString(R.string.rh_stream_lost), moonlightError, null, false);
        addMessageButton(getString(R.string.rh_close), new Runnable() {
            @Override
            public void run() {
                hideMessage();
            }
        });
        focusFirstOverlayButton();
    }

    private void showToast(String text) {
        if (text == null || text.isEmpty()) {
            return;
        }
        toast.setText(text);
        toast.animate().cancel();
        toast.animate().alpha(1f).setDuration(150).start();
        ui.removeCallbacks(hideToast);
        ui.postDelayed(hideToast, 2600);
    }
}
