package de.retrohub.tv;

import android.app.ActivityManager;
import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.net.http.HttpResponseCache;
import android.os.Handler;
import android.os.Looper;
import android.os.Process;
import android.util.LruCache;
import android.widget.ImageView;

import com.limelight.R;

import java.io.File;
import java.io.IOException;
import java.lang.ref.WeakReference;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.concurrent.LinkedBlockingDeque;
import java.util.concurrent.ThreadFactory;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * Lädt Cover vom RetroHub-Server: Arbeitsspeicher-Cache, Platten-Cache (HTTP-Cache, die Adressen
 * sind versioniert) und eine Warteschlange, die immer zuerst die zuletzt angeforderten Bilder holt –
 * beim schnellen Scrollen kommen so die gerade sichtbaren Cover zuerst.
 */
final class ImageLoader {
    /** Ergebnis: Bild, Mini-Fassung für den weichen Schein dahinter und Durchschnittsfarbe. */
    static final class Entry {
        final Bitmap bitmap;
        final Bitmap tiny;
        final int color;

        Entry(Bitmap bitmap, Bitmap tiny, int color) {
            this.bitmap = bitmap;
            this.tiny = tiny;
            this.color = color;
        }
    }

    interface Callback {
        void onLoaded(Entry entry, boolean immediate);
    }

    private static ImageLoader instance;

    private final LruCache<String, Entry> cache;
    private final ThreadPoolExecutor pool;
    private final Handler main = new Handler(Looper.getMainLooper());

    static synchronized ImageLoader get(Context c) {
        if (instance == null) {
            instance = new ImageLoader(c.getApplicationContext());
        }
        return instance;
    }

    private ImageLoader(Context c) {
        ActivityManager am = (ActivityManager) c.getSystemService(Context.ACTIVITY_SERVICE);
        int memClassMb = am != null ? am.getMemoryClass() : 128;
        int cacheKb = Math.max(12 * 1024, memClassMb * 1024 / 5);
        cache = new LruCache<String, Entry>(cacheKb) {
            @Override
            protected int sizeOf(String key, Entry e) {
                int size = e.bitmap.getByteCount();
                if (e.tiny != null) {
                    size += e.tiny.getByteCount();
                }
                return Math.max(1, size / 1024);
            }
        };
        // Stapel statt Schlange: neueste Anfrage zuerst
        LinkedBlockingDeque<Runnable> stack = new LinkedBlockingDeque<Runnable>() {
            @Override
            public boolean offer(Runnable r) {
                return super.offerFirst(r);
            }
        };
        final AtomicInteger n = new AtomicInteger();
        pool = new ThreadPoolExecutor(3, 3, 20, TimeUnit.SECONDS, stack, new ThreadFactory() {
            @Override
            public Thread newThread(final Runnable r) {
                Thread t = new Thread(new Runnable() {
                    @Override
                    public void run() {
                        Process.setThreadPriority(Process.THREAD_PRIORITY_BACKGROUND);
                        r.run();
                    }
                }, "rh-img-" + n.incrementAndGet());
                t.setDaemon(true);
                return t;
            }
        });
        pool.allowCoreThreadTimeOut(true);
        try {
            if (HttpResponseCache.getInstalled() == null) {
                HttpResponseCache.install(new File(c.getCacheDir(), "rh-http"), 96L * 1024 * 1024);
            }
        } catch (IOException | RuntimeException ignored) {
            // ohne Platten-Cache geht es auch
        }
    }

    Entry cached(String url) {
        return url == null ? null : cache.get(url);
    }

    /**
     * Bild für {@code target} laden. Die Adresse wird am View vermerkt; ist der View inzwischen
     * für ein anderes Spiel im Einsatz, wird das Ergebnis nur gecacht, aber nicht angezeigt.
     */
    void load(ImageView target, final String url, final int maxWidth, final boolean withTiny, final Callback cb) {
        target.setTag(R.id.rh_tag_url, url);
        if (url == null) {
            return;
        }
        Entry e = cache.get(url);
        if (e != null) {
            cb.onLoaded(e, true);
            return;
        }
        final WeakReference<ImageView> ref = new WeakReference<>(target);
        pool.execute(new Runnable() {
            @Override
            public void run() {
                if (!wanted(ref, url)) {
                    return;
                }
                Entry r = cache.get(url);
                if (r == null) {
                    r = fetch(url, maxWidth, withTiny);
                    if (r == null) {
                        return;
                    }
                    cache.put(url, r);
                }
                final Entry result = r;
                main.post(new Runnable() {
                    @Override
                    public void run() {
                        if (wanted(ref, url)) {
                            cb.onLoaded(result, false);
                        }
                    }
                });
            }
        });
    }

    /** Im Voraus laden (nächste Reihen), ohne etwas anzuzeigen. */
    void prefetch(final String url, final int maxWidth, final boolean withTiny) {
        if (url == null || cache.get(url) != null) {
            return;
        }
        pool.execute(new Runnable() {
            @Override
            public void run() {
                if (cache.get(url) == null) {
                    Entry r = fetch(url, maxWidth, withTiny);
                    if (r != null) {
                        cache.put(url, r);
                    }
                }
            }
        });
    }

    static void cancel(ImageView target) {
        target.setTag(R.id.rh_tag_url, null);
    }

    private static boolean wanted(WeakReference<ImageView> ref, String url) {
        ImageView v = ref.get();
        return v != null && url.equals(v.getTag(R.id.rh_tag_url));
    }

    private static Entry fetch(String url, int maxWidth, boolean withTiny) {
        HttpURLConnection c = null;
        try {
            c = (HttpURLConnection) new URL(url).openConnection();
            c.setConnectTimeout(4000);
            c.setReadTimeout(10000);
            if (c.getResponseCode() != 200) {
                return null;
            }
            byte[] data = Api.readBytes(c.getInputStream());
            BitmapFactory.Options o = new BitmapFactory.Options();
            o.inJustDecodeBounds = true;
            BitmapFactory.decodeByteArray(data, 0, data.length, o);
            if (o.outWidth <= 0) {
                return null;
            }
            int sample = 1;
            while (o.outWidth / (sample * 2) >= maxWidth) {
                sample *= 2;
            }
            o.inJustDecodeBounds = false;
            o.inSampleSize = sample;
            o.inPreferredConfig = Bitmap.Config.ARGB_8888;
            Bitmap b = BitmapFactory.decodeByteArray(data, 0, data.length, o);
            if (b == null) {
                return null;
            }
            b.prepareToDraw();
            Bitmap tiny = null;
            int color = 0xFF22242C;
            if (withTiny) {
                tiny = Bitmap.createScaledBitmap(b, 6, 8, true);
                Bitmap one = Bitmap.createScaledBitmap(tiny, 1, 1, true);
                color = one.getPixel(0, 0) | 0xFF000000;
                one.recycle();
            }
            return new Entry(b, tiny, color);
        } catch (IOException | RuntimeException | OutOfMemoryError e) {
            return null;
        } finally {
            if (c != null) {
                c.disconnect();
            }
        }
    }

    void trim() {
        cache.trimToSize(cache.maxSize() / 2);
    }
}
