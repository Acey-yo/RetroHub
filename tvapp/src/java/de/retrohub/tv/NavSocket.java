package de.retrohub.tv;

import android.os.Handler;
import android.os.Looper;

import org.json.JSONException;
import org.json.JSONObject;

import java.util.concurrent.TimeUnit;

import okhttp3.OkHttpClient;
import okhttp3.Request;
import okhttp3.Response;
import okhttp3.WebSocket;
import okhttp3.WebSocketListener;

/**
 * Live-Verbindung zum RetroHub-Server: Controller-Navigation vom ESP32, Sitzungsstatus,
 * geänderte Bibliothek. Baut sich nach Abbrüchen selbst wieder auf.
 */
final class NavSocket {
    interface Listener {
        void onServerEvent(JSONObject event);

        void onSocketState(boolean connected);
    }

    private static OkHttpClient client;

    private final Handler main = new Handler(Looper.getMainLooper());
    private final Listener listener;
    private WebSocket socket;
    private String url;
    private boolean running;
    private int delayMs = 1000;

    private final Runnable reconnect = new Runnable() {
        @Override
        public void run() {
            connect();
        }
    };

    NavSocket(Listener listener) {
        this.listener = listener;
    }

    private static synchronized OkHttpClient client() {
        if (client == null) {
            client = new OkHttpClient.Builder()
                    .connectTimeout(4, TimeUnit.SECONDS)
                    .readTimeout(0, TimeUnit.MILLISECONDS)
                    .pingInterval(20, TimeUnit.SECONDS)
                    .build();
        }
        return client;
    }

    void start(String httpBase) {
        // client=tv: der Server zeigt das Menü im Spiel nur, wenn eine RetroHub-App zuhört
        String wsUrl = httpBase.replaceFirst("^http", "ws") + "/ws?client=tv";
        if (running && wsUrl.equals(url)) {
            return;
        }
        stop();
        url = wsUrl;
        running = true;
        delayMs = 1000;
        connect();
    }

    void stop() {
        running = false;
        main.removeCallbacks(reconnect);
        if (socket != null) {
            socket.close(1000, null);
            socket = null;
        }
    }

    private void connect() {
        if (!running) {
            return;
        }
        Request request = new Request.Builder().url(url).build();
        socket = client().newWebSocket(request, new WebSocketListener() {
            @Override
            public void onOpen(final WebSocket webSocket, Response response) {
                main.post(new Runnable() {
                    @Override
                    public void run() {
                        if (running && webSocket == socket) {
                            delayMs = 1000;
                            listener.onSocketState(true);
                        }
                    }
                });
            }

            @Override
            public void onMessage(final WebSocket webSocket, String text) {
                final JSONObject event;
                try {
                    event = new JSONObject(text);
                } catch (JSONException e) {
                    return;
                }
                main.post(new Runnable() {
                    @Override
                    public void run() {
                        if (running && webSocket == socket) {
                            listener.onServerEvent(event);
                        }
                    }
                });
            }

            @Override
            public void onClosed(WebSocket webSocket, int code, String reason) {
                retry(webSocket);
            }

            @Override
            public void onFailure(WebSocket webSocket, Throwable t, Response response) {
                retry(webSocket);
            }
        });
    }

    private void retry(final WebSocket ws) {
        main.post(new Runnable() {
            @Override
            public void run() {
                if (!running || ws != socket) {
                    return;
                }
                socket = null;
                listener.onSocketState(false);
                main.removeCallbacks(reconnect);
                main.postDelayed(reconnect, delayMs);
                delayMs = Math.min(delayMs * 2, 15000);
            }
        });
    }
}
