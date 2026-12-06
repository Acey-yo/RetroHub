package de.retrohub.tv;

import android.app.Activity;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.KeyEvent;
import android.view.LayoutInflater;
import android.view.View;
import android.view.inputmethod.EditorInfo;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;

import com.limelight.R;

import org.json.JSONObject;

import java.io.IOException;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.InterfaceAddress;
import java.net.NetworkInterface;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicInteger;

/** Ersteinrichtung: RetroHub-Server im Heimnetz finden oder Adresse eingeben. */
public class SetupActivity extends Activity {
    static final String EXTRA_CHANGE = "change";

    private final Handler ui = new Handler(Looper.getMainLooper());
    private ExecutorService scanPool;
    private final Set<String> found = new LinkedHashSet<>();
    private int scanGeneration;
    private boolean changeMode;
    private boolean connecting;

    private TextView text;
    private ProgressBar progress;
    private LinearLayout foundList;
    private EditText address;
    private TextView status;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.rh_setup);
        Fonts.init(this);
        Fonts.applyText(findViewById(android.R.id.content));
        Fonts.display((TextView) findViewById(R.id.rh_setup_brand));
        changeMode = getIntent().getBooleanExtra(EXTRA_CHANGE, false);

        text = findViewById(R.id.rh_setup_text);
        progress = findViewById(R.id.rh_setup_progress);
        foundList = findViewById(R.id.rh_setup_found);
        address = findViewById(R.id.rh_setup_address);
        status = findViewById(R.id.rh_setup_status);
        TextView connect = findViewById(R.id.rh_setup_connect);
        TextView rescan = findViewById(R.id.rh_setup_rescan);
        Fonts.bold(connect, rescan);

        String current = Prefs.host(this);
        if (current != null) {
            address.setText(current);
        }
        connect.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                connectTo(address.getText().toString());
            }
        });
        address.setOnEditorActionListener(new TextView.OnEditorActionListener() {
            @Override
            public boolean onEditorAction(TextView v, int actionId, KeyEvent event) {
                if (actionId == EditorInfo.IME_ACTION_GO || actionId == EditorInfo.IME_ACTION_DONE
                        || (event != null && event.getKeyCode() == KeyEvent.KEYCODE_ENTER)) {
                    connectTo(address.getText().toString());
                    return true;
                }
                return false;
            }
        });
        rescan.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                startScan();
            }
        });
        startScan();
    }

    @Override
    protected void onDestroy() {
        super.onDestroy();
        if (scanPool != null) {
            scanPool.shutdownNow();
        }
    }

    // ------------------------------------------------------------------ Suche im Netz
    private void startScan() {
        final int gen = ++scanGeneration;
        if (scanPool != null) {
            scanPool.shutdownNow();
        }
        found.clear();
        foundList.removeAllViews();
        status.setVisibility(View.GONE);
        text.setText(R.string.rh_setup_searching);
        progress.setVisibility(View.VISIBLE);

        final List<String> hosts = candidates();
        final ExecutorService pool = Executors.newFixedThreadPool(48);
        scanPool = pool;
        final AtomicInteger left = new AtomicInteger(hosts.size());
        if (hosts.isEmpty()) {
            scanFinished(gen);
            return;
        }
        for (final String host : hosts) {
            pool.execute(new Runnable() {
                @Override
                public void run() {
                    final String name = probe(host, 700, 1500);
                    if (name != null) {
                        ui.post(new Runnable() {
                            @Override
                            public void run() {
                                if (gen == scanGeneration) {
                                    addFound(host, name);
                                }
                            }
                        });
                    }
                    if (left.decrementAndGet() == 0) {
                        ui.post(new Runnable() {
                            @Override
                            public void run() {
                                scanFinished(gen);
                            }
                        });
                    }
                }
            });
        }
        pool.shutdown();
    }

    /** Eigenes /24-Netz, die zuletzt genutzte Adresse zuerst. */
    private List<String> candidates() {
        Set<String> out = new LinkedHashSet<>();
        String last = Prefs.host(this);
        if (last != null) {
            out.add(last);
        }
        try {
            List<NetworkInterface> nis = Collections.list(NetworkInterface.getNetworkInterfaces());
            for (NetworkInterface ni : nis) {
                if (!ni.isUp() || ni.isLoopback()) {
                    continue;
                }
                for (InterfaceAddress ia : ni.getInterfaceAddresses()) {
                    InetAddress a = ia.getAddress();
                    if (!(a instanceof Inet4Address) || !a.isSiteLocalAddress()) {
                        continue;
                    }
                    byte[] b = a.getAddress();
                    String prefix = (b[0] & 0xff) + "." + (b[1] & 0xff) + "." + (b[2] & 0xff) + ".";
                    String own = a.getHostAddress();
                    for (int i = 1; i < 255; i++) {
                        String h = prefix + i;
                        if (!h.equals(own)) {
                            out.add(h);
                        }
                    }
                }
            }
        } catch (IOException | RuntimeException ignored) {
            // kein Netz – dann bleibt nur die Eingabe
        }
        return new ArrayList<>(out);
    }

    /** Liefert den Servernamen, wenn unter {@code host} ein RetroHub antwortet. */
    private static String probe(String host, int connectMs, int readMs) {
        try {
            JSONObject info = Api.getAbsolute("http://" + host + ":8787/api/info", connectMs, readMs);
            if (info.has("version") && info.has("moonlight")) {
                return info.optString("name", "RetroHub");
            }
        } catch (IOException | RuntimeException ignored) {
            // nichts gefunden
        }
        return null;
    }

    private void addFound(final String host, String name) {
        if (!found.add(host)) {
            return;
        }
        text.setText(R.string.rh_setup_found);
        TextView b = (TextView) LayoutInflater.from(this).inflate(R.layout.rh_button, foundList, false);
        b.setText(name + "   " + host);
        b.setTypeface(Fonts.bold());
        b.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                connectTo(host);
            }
        });
        foundList.addView(b);
        if (foundList.getChildCount() == 1) {
            b.requestFocus();
        }
    }

    private void scanFinished(int gen) {
        if (gen != scanGeneration) {
            return;
        }
        progress.setVisibility(View.GONE);
        if (found.isEmpty()) {
            text.setText(R.string.rh_setup_none);
            address.requestFocus();
        } else if (found.size() == 1 && !changeMode && Prefs.server(this) == null) {
            // genau ein Server und noch nichts eingerichtet: direkt verbinden
            connectTo(found.iterator().next());
        }
    }

    // ------------------------------------------------------------------ Verbinden
    private void connectTo(String input) {
        if (connecting) {
            return;
        }
        final String url = Prefs.normalize(input);
        if (url == null) {
            showStatus(getString(R.string.rh_setup_failed, input));
            return;
        }
        connecting = true;
        progress.setVisibility(View.VISIBLE);
        text.setText(getString(R.string.rh_setup_checking, url.replaceFirst("^https?://", "")));
        new Thread(new Runnable() {
            @Override
            public void run() {
                boolean ok;
                try {
                    JSONObject info = Api.getAbsolute(url + "/api/info", 4000);
                    ok = info.has("version");
                } catch (IOException | RuntimeException e) {
                    ok = false;
                }
                final boolean success = ok;
                ui.post(new Runnable() {
                    @Override
                    public void run() {
                        connecting = false;
                        progress.setVisibility(View.GONE);
                        if (success) {
                            Prefs.setServer(SetupActivity.this, url);
                            setResult(RESULT_OK);
                            finish();
                        } else {
                            text.setText(found.isEmpty() ? R.string.rh_setup_none : R.string.rh_setup_found);
                            showStatus(getString(R.string.rh_setup_failed, url.replaceFirst("^https?://", "")));
                        }
                    }
                });
            }
        }, "rh-setup-connect").start();
    }

    private void showStatus(String s) {
        status.setText(s);
        status.setVisibility(View.VISIBLE);
    }

    @Override
    public void onBackPressed() {
        setResult(RESULT_CANCELED);
        super.onBackPressed();
    }

    @Override
    protected void onStop() {
        super.onStop();
        if (isFinishing() && scanPool != null) {
            scanPool.shutdownNow();
        }
    }
}
