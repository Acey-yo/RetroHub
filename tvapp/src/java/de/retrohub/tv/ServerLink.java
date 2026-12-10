package de.retrohub.tv;

import android.os.Handler;
import android.os.Looper;

import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;

/**
 * Eine Live-Verbindung zum Server für die ganze App: Startseite, Controller-Seite und das
 * RetroHub-Menü im Spiel hören mit. Läuft, solange irgendein Teil sie braucht (retain/release),
 * und schließt mit kurzer Verzögerung, damit ein Wechsel zwischen Ansichten sie nicht neu aufbaut.
 */
final class ServerLink implements NavSocket.Listener {
    private static ServerLink instance;

    private final Handler main = new Handler(Looper.getMainLooper());
    private final NavSocket socket = new NavSocket(this);
    private final List<NavSocket.Listener> listeners = new ArrayList<>();
    private int users;
    private boolean connected;

    private final Runnable stopLater = new Runnable() {
        @Override
        public void run() {
            if (users == 0) {
                socket.stop();
                setConnected(false);
            }
        }
    };

    private ServerLink() {}

    static synchronized ServerLink get() {
        if (instance == null) {
            instance = new ServerLink();
        }
        return instance;
    }

    void addListener(NavSocket.Listener l) {
        if (!listeners.contains(l)) {
            listeners.add(l);
        }
    }

    void removeListener(NavSocket.Listener l) {
        listeners.remove(l);
    }

    /** Verbindung wird gebraucht (Server-Adresse aus {@link Api#base}). */
    void retain() {
        users++;
        main.removeCallbacks(stopLater);
        if (!Api.base.isEmpty()) {
            socket.start(Api.base);
        }
    }

    void release() {
        if (users > 0) {
            users--;
        }
        if (users == 0) {
            main.removeCallbacks(stopLater);
            main.postDelayed(stopLater, 1500);
        }
    }

    /** Neue Server-Adresse übernehmen (nach dem Einrichten). */
    void restart() {
        if (users > 0 && !Api.base.isEmpty()) {
            socket.start(Api.base);
        }
    }

    boolean connected() {
        return connected;
    }

    private void setConnected(boolean c) {
        if (connected == c) {
            return;
        }
        connected = c;
        for (NavSocket.Listener l : new ArrayList<>(listeners)) {
            l.onSocketState(c);
        }
    }

    @Override
    public void onServerEvent(JSONObject event) {
        for (NavSocket.Listener l : new ArrayList<>(listeners)) {
            l.onServerEvent(event);
        }
    }

    @Override
    public void onSocketState(boolean c) {
        setConnected(c);
    }
}
