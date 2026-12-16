package de.retrohub.tv;

import android.app.Activity;
import android.app.Application;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Log;

import com.limelight.Game;

import org.json.JSONObject;

/**
 * Passt auf Moonlights Streaming-Fenster auf. Normalerweise schließt Moonlight es selbst, wenn der
 * Stream endet. Bleibt es trotzdem im Vollbild stehen, kommt man mit dem Controller nicht mehr
 * heraus – der steuert ja das Spiel, nicht den Fire TV. Dann schließt RetroHub es selbst:
 * <ul>
 *   <li>der Server meldet „Stream zu Ende“, Moonlight hängt aber noch ({@link #ENDED_GRACE_MS}),</li>
 *   <li>Moonlight zeigt eine Fehlermeldung (Verbindung abgebrochen), die niemand wegdrückt
 *       ({@link #ERROR_GRACE_MS}) – die Meldung erscheint danach auf der Startseite.</li>
 * </ul>
 */
final class StreamWatch implements NavSocket.Listener, Application.ActivityLifecycleCallbacks {
    private static final String TAG = "RetroHub";
    /** Schickt der Moonlight-Patch, wenn Moonlight im Stream eine Fehlermeldung zeigt. */
    static final String ACTION_ERROR = "de.retrohub.tv.STREAM_ERROR";
    /** So lange darf der Start dauern, bevor „Server streamt nicht“ zählt. */
    static final long START_GRACE_MS = 30000;
    /** Server meldet das Ende, Moonlight hat das Fenster noch nicht geschlossen. */
    static final long ENDED_GRACE_MS = 8000;
    /** Fehlermeldung von Moonlight bleibt so lange stehen. */
    static final long ERROR_GRACE_MS = 6000;

    /** Klasse des Streaming-Fensters; Tests setzen eine eigene. */
    static Class<? extends Activity> streamClass = Game.class;
    /** Nur mit Verbindung zum Server eingreifen (Tests haben keine). */
    static boolean needLink = true;

    private static StreamWatch instance;

    private final Handler ui = new Handler(Looper.getMainLooper());
    private Application app;
    private Activity stream;
    private long resumedAt;
    private boolean serverStreaming;
    private long endedAt = -1;
    private long errorAt = -1;
    private String errorText;
    // Hinweis für die Startseite, nachdem RetroHub das Fenster geschlossen hat
    private boolean closedNotice;
    private String closedError;

    private final BroadcastReceiver errors = new BroadcastReceiver() {
        @Override
        public void onReceive(Context c, Intent i) {
            if (stream == null) {
                return;
            }
            errorAt = SystemClock.uptimeMillis();
            errorText = i.getStringExtra("message");
            schedule();
        }
    };

    private final Runnable check = new Runnable() {
        @Override
        public void run() {
            schedule();
        }
    };

    private StreamWatch() {}

    static void install(Application app) {
        if (instance == null) {
            instance = new StreamWatch();
            ServerLink.get().addListener(instance);
        }
        if (instance.app != app) {
            if (instance.app != null) {
                instance.app.unregisterActivityLifecycleCallbacks(instance);
                try {
                    instance.app.unregisterReceiver(instance.errors);
                } catch (IllegalArgumentException ignored) {
                    // war nicht angemeldet
                }
            }
            instance.app = app;
            app.registerActivityLifecycleCallbacks(instance);
            IntentFilter f = new IntentFilter(ACTION_ERROR);
            if (Build.VERSION.SDK_INT >= 33) {
                app.registerReceiver(instance.errors, f, Context.RECEIVER_NOT_EXPORTED);
            } else {
                app.registerReceiver(instance.errors, f);
            }
        }
    }

    /**
     * Für die Startseite: hat RetroHub gerade ein hängendes Streaming-Fenster geschlossen?
     * Liefert {@code null} (nichts), "" (Stream hing nach dem Ende) oder Moonlights Fehlermeldung.
     */
    static String takeClosedNotice() {
        if (instance == null || !instance.closedNotice) {
            return null;
        }
        instance.closedNotice = false;
        String e = instance.closedError;
        instance.closedError = null;
        return e == null ? "" : e;
    }

    /** Für Tests: so tun, als käme das Fenster gerade nach vorn (Robolectric verstellt beim Aufbau die Uhr). */
    static void resumedForTest(Activity a) {
        if (instance != null) {
            instance.onActivityResumed(a);
        }
    }

    /** Für Tests: Zustand vergessen (die Klasse lebt über Tests hinweg). */
    static void resetForTest() {
        if (instance != null) {
            instance.ui.removeCallbacks(instance.check);
            instance.stream = null;
            instance.serverStreaming = false;
            instance.endedAt = -1;
            instance.errorAt = -1;
            instance.errorText = null;
            instance.closedNotice = false;
            instance.closedError = null;
        }
    }

    // ------------------------------------------------------------------ Server
    @Override
    public void onServerEvent(JSONObject ev) {
        if (!"session".equals(ev.optString("type"))) {
            return;
        }
        boolean active = ev.optBoolean("stream_active");
        if (active) {
            endedAt = -1;
        } else if (serverStreaming || endedAt < 0) {
            endedAt = SystemClock.uptimeMillis();
        }
        serverStreaming = active;
        schedule();
    }

    @Override
    public void onSocketState(boolean connected) {
        // beim Verbinden schickt der Server den Zustand neu
    }

    // ------------------------------------------------------------------ Prüfen
    private void schedule() {
        ui.removeCallbacks(check);
        Activity a = stream;
        if (a == null || a.isFinishing()) {
            return;
        }
        long now = SystemClock.uptimeMillis();
        long due = Long.MAX_VALUE;
        if (errorAt >= 0) {
            if (now - errorAt >= ERROR_GRACE_MS) {
                close(a, errorText == null ? "" : errorText);
                return;
            }
            due = errorAt + ERROR_GRACE_MS;
        }
        if (!serverStreaming && endedAt >= 0) {
            long at = Math.max(endedAt + ENDED_GRACE_MS, resumedAt + START_GRACE_MS);
            if (now >= at) {
                if (!needLink || ServerLink.get().connected()) {
                    close(a, null);
                    return;
                }
                at = now + ENDED_GRACE_MS;   // ohne Verbindung zum Server nicht eingreifen
            }
            due = Math.min(due, at);
        }
        if (due != Long.MAX_VALUE) {
            ui.postAtTime(check, due);
        }
    }

    /** Für Tests und Fehlersuche: warum zuletzt geschlossen wurde. */
    static String lastClose = "";

    private void close(Activity a, String error) {
        lastClose = "now=" + SystemClock.uptimeMillis() + " resumedAt=" + resumedAt + " endedAt=" + endedAt
                + " errorAt=" + errorAt + " streaming=" + serverStreaming + " error=" + (error != null);
        Log.w(TAG, "Streaming-Fenster hängt – wird geschlossen (" + lastClose + ")");
        closedNotice = true;
        closedError = error;
        errorAt = -1;
        a.finish();
    }

    // ------------------------------------------------------------------ Lebenszyklus
    @Override
    public void onActivityResumed(Activity a) {
        if (streamClass.isInstance(a)) {
            stream = a;
            resumedAt = SystemClock.uptimeMillis();
            errorAt = -1;
            errorText = null;
            schedule();
        }
    }

    @Override
    public void onActivityPaused(Activity a) {
        if (a == stream) {
            stream = null;
            ui.removeCallbacks(check);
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
        if (a == stream) {
            stream = null;
            ui.removeCallbacks(check);
        }
    }
}
