package de.retrohub.tv;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.io.UnsupportedEncodingException;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;

/** Schlanker HTTP-Zugriff auf die RetroHub-API (blockierend, nur aus Hintergrund-Threads). */
final class Api {
    static final class HttpError extends IOException {
        final int code;

        HttpError(int code, String message) {
            super(message);
            this.code = code;
        }
    }

    static volatile String base = "";

    private Api() {}

    static JSONObject get(String path, int timeoutMs) throws IOException {
        return request("GET", path, null, timeoutMs);
    }

    static JSONObject post(String path, JSONObject body, int timeoutMs) throws IOException {
        return request("POST", path, body == null ? new JSONObject() : body, timeoutMs);
    }

    static JSONObject getAbsolute(String url, int timeoutMs) throws IOException {
        return requestUrl("GET", url, null, Math.min(timeoutMs, 4000), timeoutMs);
    }

    static JSONObject getAbsolute(String url, int connectMs, int readMs) throws IOException {
        return requestUrl("GET", url, null, connectMs, readMs);
    }

    static JSONObject request(String method, String path, JSONObject body, int timeoutMs) throws IOException {
        return requestUrl(method, base + path, body, Math.min(timeoutMs, 4000), timeoutMs);
    }

    private static JSONObject requestUrl(String method, String url, JSONObject body, int connectMs, int timeoutMs)
            throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        try {
            c.setConnectTimeout(connectMs);
            c.setReadTimeout(timeoutMs);
            c.setUseCaches(false);
            c.setRequestMethod(method);
            c.setRequestProperty("Accept", "application/json");
            if (body != null) {
                byte[] data = body.toString().getBytes("UTF-8");
                c.setDoOutput(true);
                c.setRequestProperty("Content-Type", "application/json; charset=utf-8");
                c.setFixedLengthStreamingMode(data.length);
                OutputStream out = c.getOutputStream();
                try {
                    out.write(data);
                } finally {
                    out.close();
                }
            }
            int code = c.getResponseCode();
            InputStream in = code >= 400 ? c.getErrorStream() : c.getInputStream();
            String text = in == null ? "" : readAll(in);
            if (code >= 400) {
                String message = text.isEmpty() ? ("HTTP " + code) : text;
                try {
                    Object detail = new JSONObject(text).opt("detail");
                    if (detail != null) {
                        message = detail.toString();
                    }
                } catch (JSONException ignored) {
                    // keine JSON-Antwort, Rohtext verwenden
                }
                throw new HttpError(code, message);
            }
            try {
                return new JSONObject(text.isEmpty() ? "{}" : text);
            } catch (JSONException e) {
                throw new IOException("Ungültige Antwort vom Server", e);
            }
        } finally {
            c.disconnect();
        }
    }

    static String readAll(InputStream in) throws IOException {
        return new String(readBytes(in), "UTF-8");
    }

    static byte[] readBytes(InputStream in) throws IOException {
        try {
            ByteArrayOutputStream out = new ByteArrayOutputStream(16 * 1024);
            byte[] buf = new byte[16 * 1024];
            int n;
            while ((n = in.read(buf)) != -1) {
                out.write(buf, 0, n);
            }
            return out.toByteArray();
        } finally {
            in.close();
        }
    }

    static String enc(String s) {
        try {
            return URLEncoder.encode(s, "UTF-8");
        } catch (UnsupportedEncodingException e) {
            return s;
        }
    }

    static String coverUrl(Game g, int width) {
        return base + "/api/games/" + enc(g.id) + "/cover?w=" + width + "&v=" + g.coverVersion;
    }

    static String snapUrl(Game g) {
        return base + "/api/games/" + enc(g.id) + "/snap?v=" + g.snapVersion;
    }

    static String backdropUrl(Game g) {
        return base + "/api/games/" + enc(g.id) + "/backdrop?v=" + g.coverVersion;
    }
}
