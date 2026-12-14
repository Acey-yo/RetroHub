package de.retrohub.tv;

import android.app.Activity;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.ServiceConnection;
import android.os.Build;
import android.os.IBinder;
import android.os.SystemClock;
import android.provider.Settings;

import com.limelight.binding.PlatformBinding;
import com.limelight.binding.crypto.AndroidCryptoProvider;
import com.limelight.computers.ComputerManagerService;
import com.limelight.nvstream.http.ComputerDetails;
import com.limelight.nvstream.http.NvApp;
import com.limelight.nvstream.http.NvHTTP;
import com.limelight.nvstream.http.PairingManager;
import com.limelight.utils.ServerHelper;

import org.json.JSONException;
import org.json.JSONObject;
import org.xmlpull.v1.XmlPullParserException;

import java.io.IOException;

/**
 * Brücke zum eingebauten Moonlight: Rechner (Sunshine im RetroHub-Container) anlegen,
 * automatisch koppeln und das Streaming-Fenster direkt mit der RetroHub-App starten.
 * Alle Methoden außer bind/unbind blockieren und laufen in Hintergrund-Threads.
 */
final class MoonlightLink {
    /** Sunshine antwortet nicht. */
    static final class OfflineException extends IOException {
        OfflineException(String host) {
            super(host);
        }
    }

    /** Die gesuchte App gibt es in Sunshine nicht. */
    static final class AppMissingException extends IOException {
        AppMissingException(String app) {
            super(app);
        }
    }

    /** Koppeln hat nicht geklappt. */
    static final class PairingException extends IOException {
        PairingException(String message) {
            super(message);
        }
    }

    interface PairingUi {
        /** Koppeln beginnt; bei {@code manualPin != null} muss die PIN von Hand eingegeben werden. */
        void onPairing(String manualPin);

        void onPairingDone(boolean ok);
    }

    private final Activity activity;
    private final Object lock = new Object();
    private ComputerManagerService.ComputerManagerBinder binder;
    private boolean bound;

    private final ServiceConnection connection = new ServiceConnection() {
        @Override
        public void onServiceConnected(ComponentName name, IBinder service) {
            if (!(service instanceof ComputerManagerService.ComputerManagerBinder)) {
                return;
            }
            final ComputerManagerService.ComputerManagerBinder local = (ComputerManagerService.ComputerManagerBinder) service;
            new Thread(new Runnable() {
                @Override
                public void run() {
                    local.waitForReady();
                    synchronized (lock) {
                        binder = local;
                        lock.notifyAll();
                    }
                    // Schlüsselpaar früh erzeugen, damit der erste Start nicht darauf warten muss
                    new AndroidCryptoProvider(activity).getClientCertificate();
                }
            }, "rh-moonlight-bind").start();
        }

        @Override
        public void onServiceDisconnected(ComponentName name) {
            synchronized (lock) {
                binder = null;
            }
        }
    };

    MoonlightLink(Activity activity) {
        this.activity = activity;
    }

    void bind() {
        if (!bound) {
            bound = activity.bindService(new Intent(activity, ComputerManagerService.class), connection,
                    Context.BIND_AUTO_CREATE);
        }
    }

    void unbind() {
        if (bound) {
            bound = false;
            activity.unbindService(connection);
            synchronized (lock) {
                binder = null;
            }
        }
    }

    private ComputerManagerService.ComputerManagerBinder binder() throws IOException {
        synchronized (lock) {
            long end = System.currentTimeMillis() + 15000;
            while (binder == null) {
                long left = end - System.currentTimeMillis();
                if (left <= 0) {
                    throw new IOException("Moonlight-Dienst startet nicht");
                }
                try {
                    lock.wait(left);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    throw new IOException("abgebrochen");
                }
            }
            return binder;
        }
    }

    /** Rechner neu abfragen (legt ihn beim ersten Mal an). Liefert den aktuellen Stand. */
    ComputerDetails refresh(String host) throws IOException {
        ComputerManagerService.ComputerManagerBinder b = binder();
        ComputerDetails probe = new ComputerDetails();
        probe.manualAddress = new ComputerDetails.AddressTuple(host, NvHTTP.DEFAULT_HTTP_PORT);
        boolean online;
        try {
            online = b.addComputerBlocking(probe);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new IOException("abgebrochen");
        } catch (IllegalArgumentException e) {
            throw new OfflineException(host);
        }
        if (!online || probe.uuid == null) {
            throw new OfflineException(host);
        }
        Prefs.setPcUuid(activity, probe.uuid);
        ComputerDetails c = b.getComputer(probe.uuid);
        return c != null ? c : probe;
    }

    boolean isPaired(ComputerDetails c) {
        return c.pairState == PairingManager.PairState.PAIRED && c.serverCert != null;
    }

    /** Koppeln: Moonlight erzeugt eine PIN, RetroHub trägt sie in Sunshine ein. */
    ComputerDetails pair(String host, ComputerDetails c, PairingUi ui) throws IOException {
        ComputerManagerService.ComputerManagerBinder b = binder();
        if (c.activeAddress == null) {
            throw new OfflineException(host);
        }
        try {
            NvHTTP http = new NvHTTP(ServerHelper.getCurrentAddressFromComputer(c), c.httpsPort, b.getUniqueId(),
                    c.serverCert, PlatformBinding.getCryptoProvider(activity));
            String serverInfo = http.getServerInfo(true);
            if (http.getPairState(serverInfo) == PairingManager.PairState.PAIRED && c.serverCert != null) {
                return c;
            }
            final String pin = PairingManager.generatePinString();
            ui.onPairing(null);
            startAutoPair(pin, ui);
            PairingManager pm = http.getPairingManager();
            PairingManager.PairState state = pm.pair(serverInfo, pin);
            if (state != PairingManager.PairState.PAIRED) {
                ui.onPairingDone(false);
                throw new PairingException(describe(state));
            }
            ComputerDetails stored = b.getComputer(c.uuid);
            if (stored != null) {
                stored.serverCert = pm.getPairedCert();
            }
            b.invalidateStateForComputer(c.uuid);
            ui.onPairingDone(true);
            // erneut abfragen: speichert das Zertifikat und liefert den gekoppelten Zustand
            return refresh(host);
        } catch (XmlPullParserException e) {
            throw new IOException(e.getMessage(), e);
        }
    }

    private void startAutoPair(final String pin, final PairingUi ui) {
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    // Moonlight muss die Kopplungsanfrage zuerst an Sunshine schicken
                    Thread.sleep(500);
                    JSONObject body = new JSONObject().put("pin", pin).put("name", deviceName(activity));
                    Api.post("/api/tv/pair", body, 30000);
                } catch (Api.HttpError e) {
                    // 403: automatisches Koppeln abgeschaltet -> PIN anzeigen
                    ui.onPairing(pin);
                } catch (IOException | JSONException e) {
                    ui.onPairing(pin);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                }
            }
        }, "rh-autopair").start();
    }

    /**
     * Alles für den Stream vorbereiten (Rechner prüfen, ggf. koppeln, App suchen) und das Intent für
     * Moonlights Streaming-Fenster liefern. Der Aufrufer startet es auf dem UI-Thread.
     */
    Intent prepareStream(String host, String appName, PairingUi ui) throws IOException {
        ComputerDetails c = refresh(host);
        if (!isPaired(c)) {
            c = pair(host, c, ui);
            if (!isPaired(c)) {
                throw new PairingException("Sunshine meldet keine Kopplung");
            }
        }
        ComputerManagerService.ComputerManagerBinder b = binder();
        NvApp app;
        try {
            NvHTTP http = new NvHTTP(ServerHelper.getCurrentAddressFromComputer(c), c.httpsPort, b.getUniqueId(),
                    c.serverCert, PlatformBinding.getCryptoProvider(activity));
            app = http.getAppByName(appName);
        } catch (XmlPullParserException e) {
            throw new IOException(e.getMessage(), e);
        }
        if (app == null) {
            throw new AppMissingException(appName);
        }
        return ServerHelper.createStartIntent(activity, app, c, b);
    }

    /**
     * Läuft in Sunshine noch eine App, obwohl RetroHub keinen Stream mehr hat? Dann wird der vorige
     * Stream gerade beendet oder ist hängen geblieben. Moonlight würde diese sterbende Sitzung
     * „fortsetzen“ und schwarz im Vollbild hängen. Also warten, bis sie weg ist – notfalls beenden.
     *
     * @param onWait läuft, sobald klar ist, dass gewartet werden muss (Hintergrund-Thread)
     * @return true, wenn gewartet werden musste
     */
    boolean ensureIdle(String host, Runnable onWait) throws IOException {
        ComputerDetails c = refresh(host);
        if (c.runningGameId == 0) {
            return false;
        }
        onWait.run();
        c = waitIdle(host, c, 10000);
        if (c.runningGameId != 0 && isPaired(c)) {
            try {
                ComputerManagerService.ComputerManagerBinder b = binder();
                NvHTTP http = new NvHTTP(ServerHelper.getCurrentAddressFromComputer(c), c.httpsPort, b.getUniqueId(),
                        c.serverCert, PlatformBinding.getCryptoProvider(activity));
                http.quitApp();
            } catch (IOException | XmlPullParserException e) {
                // weiter warten – vielleicht endet sie doch noch
            }
            waitIdle(host, c, 6000);
        }
        return true;
    }

    private ComputerDetails waitIdle(String host, ComputerDetails c, long ms) throws IOException {
        long end = SystemClock.elapsedRealtime() + ms;
        while (c.runningGameId != 0 && SystemClock.elapsedRealtime() < end) {
            try {
                Thread.sleep(700);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                throw new IOException("abgebrochen");
            }
            c = refresh(host);
        }
        return c;
    }

    /** Vorab koppeln, damit der erste Spielstart sofort losgeht. */
    void prepare(String host, PairingUi ui) throws IOException {
        ComputerDetails c = refresh(host);
        if (!isPaired(c)) {
            pair(host, c, ui);
        }
    }

    /** Kopplung vergessen; beim nächsten Start wird neu gekoppelt. */
    void forget() throws IOException {
        ComputerManagerService.ComputerManagerBinder b = binder();
        String uuid = Prefs.pcUuid(activity);
        if (uuid != null) {
            ComputerDetails c = b.getComputer(uuid);
            if (c != null) {
                b.removeComputer(c);
            }
        }
        Prefs.setPcUuid(activity, null);
    }

    static String deviceName() {
        return Build.MODEL == null ? "Fire TV" : "RetroHub-App (" + Build.MODEL + ")";
    }

    static String deviceName(Context c) {
        String name = null;
        if (Build.VERSION.SDK_INT >= 25) {
            name = Settings.Global.getString(c.getContentResolver(), Settings.Global.DEVICE_NAME);
        }
        return name == null || name.isEmpty() ? deviceName() : name;
    }

    private static String describe(PairingManager.PairState state) {
        switch (state) {
            case PIN_WRONG:
                return "Die PIN war falsch.";
            case ALREADY_IN_PROGRESS:
                return "Ein anderes Gerät koppelt gerade.";
            case FAILED:
            default:
                return "Sunshine hat das Koppeln abgelehnt.";
        }
    }
}
