package de.retrohub.tv

import android.annotation.SuppressLint
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.Gravity
import android.view.KeyEvent
import android.view.View
import android.view.WindowManager
import android.webkit.JavascriptInterface
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import android.widget.TextView
import android.widget.Toast

/**
 * Zeigt die Couch-Oberfläche des RetroHub-Servers im Vollbild und startet Moonlight,
 * sobald ein Spiel gewählt wurde. Moonlight wird über seine offene Shortcut-Schnittstelle
 * (com.limelight.ShortcutTrampoline, Extras "Name" und "AppName") direkt in den Stream gebracht.
 */
class MainActivity : Activity() {

    private lateinit var web: WebView
    private lateinit var offline: TextView
    private val handler = Handler(Looper.getMainLooper())
    private var loadedUrl: String? = null
    private var setupShown = false

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)

        web = WebView(this).apply {
            setBackgroundColor(Color.BLACK)
            isFocusable = true
            isFocusableInTouchMode = true
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.mediaPlaybackRequiresUserGesture = false
            settings.useWideViewPort = true
            settings.loadWithOverviewMode = true
            addJavascriptInterface(Bridge(), "RetroHubApp")
            webChromeClient = WebChromeClient()
            webViewClient = object : WebViewClient() {
                override fun onReceivedError(view: WebView?, request: WebResourceRequest?, error: WebResourceError?) {
                    if (request?.isForMainFrame == true) showOffline()
                }

                override fun onPageFinished(view: WebView?, url: String?) {
                    if (url?.contains("/couch/") == true) offline.visibility = View.GONE
                }
            }
        }
        offline = TextView(this).apply {
            setText(R.string.offline)
            setTextColor(Color.WHITE)
            textSize = 22f
            gravity = Gravity.CENTER
            setBackgroundColor(Color.rgb(20, 14, 40))
            visibility = View.GONE
        }
        setContentView(FrameLayout(this).apply {
            addView(web, FrameLayout.LayoutParams(-1, -1))
            addView(offline, FrameLayout.LayoutParams(-1, -1))
        })
        hideSystemUi()
    }

    override fun onResume() {
        super.onResume()
        hideSystemUi()
        val server = Prefs.server(this)
        if (server == null) {
            // Einrichtung ohne Adresse abgebrochen -> App schließen statt Endlosschleife
            if (setupShown) finish() else {
                setupShown = true
                startActivity(Intent(this, SetupActivity::class.java))
            }
            return
        }
        val url = "$server/couch/?mode=app"
        if (url != loadedUrl) {
            loadedUrl = url
            web.loadUrl(url)
        } else {
            // zurück aus Moonlight: Oberfläche auffrischen (zuletzt gespielt usw.)
            js("window.RetroHub && window.RetroHub.resume()")
        }
        web.requestFocus()
    }

    private fun showOffline() {
        offline.visibility = View.VISIBLE
        handler.removeCallbacksAndMessages(null)
        handler.postDelayed({ loadedUrl?.let { web.loadUrl(it) } }, 5000)
    }

    @Suppress("DEPRECATION")
    private fun hideSystemUi() {
        window.decorView.systemUiVisibility = (View.SYSTEM_UI_FLAG_FULLSCREEN or View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                or View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY or View.SYSTEM_UI_FLAG_LAYOUT_STABLE)
    }

    private fun js(code: String, callback: ((String?) -> Unit)? = null) {
        web.evaluateJavascript(code) { callback?.invoke(it) }
    }

    /** Fernbedienung und direkt am Fire TV gekoppelte Controller an die Oberfläche weitergeben. */
    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        if (offline.visibility == View.VISIBLE) {
            if (event.action == KeyEvent.ACTION_UP && event.keyCode == KeyEvent.KEYCODE_MENU) {
                startActivity(Intent(this, SetupActivity::class.java))
                return true
            }
            return super.dispatchKeyEvent(event)
        }
        val action = when (event.keyCode) {
            KeyEvent.KEYCODE_BACK, KeyEvent.KEYCODE_BUTTON_B -> "back"
            KeyEvent.KEYCODE_MENU, KeyEvent.KEYCODE_BUTTON_START -> "menu"
            KeyEvent.KEYCODE_BUTTON_A -> "ok"
            KeyEvent.KEYCODE_BUTTON_Y -> "fav"
            KeyEvent.KEYCODE_BUTTON_L1, KeyEvent.KEYCODE_MEDIA_REWIND -> "prev"
            KeyEvent.KEYCODE_BUTTON_R1, KeyEvent.KEYCODE_MEDIA_FAST_FORWARD -> "next"
            else -> null
        } ?: return super.dispatchKeyEvent(event)   // Steuerkreuz/OK übernimmt die WebView selbst

        if (event.action == KeyEvent.ACTION_UP) {
            if (action == "back") {
                js("window.RetroHub ? String(window.RetroHub.back()) : 'false'") { result ->
                    if (result?.contains("true") != true) finish()
                }
            } else {
                js("window.RetroHub && window.RetroHub.press('$action')")
            }
        }
        return true
    }

    private fun moonlightPackage(): String? {
        val candidates = listOf("com.limelight", "com.limelight.root", "com.limelight.unofficial", "com.limelight.debug")
        return candidates.firstOrNull {
            try {
                @Suppress("DEPRECATION")
                packageManager.getPackageInfo(it, 0)
                true
            } catch (e: PackageManager.NameNotFoundException) {
                false
            }
        }
    }

    /** Wird aus der Couch-Oberfläche (JavaScript) aufgerufen. */
    inner class Bridge {
        @JavascriptInterface
        fun startStream(pcName: String, appName: String): Boolean {
            val pkg = moonlightPackage() ?: run {
                runOnUiThread { Toast.makeText(this@MainActivity, R.string.no_moonlight, Toast.LENGTH_LONG).show() }
                return false
            }
            val intent = Intent().apply {
                setClassName(pkg, "com.limelight.ShortcutTrampoline")
                putExtra("Name", pcName)
                putExtra("AppName", appName)
            }
            runOnUiThread { startActivity(intent) }
            return true
        }

        @JavascriptInterface
        fun hasMoonlight(): Boolean = moonlightPackage() != null

        @JavascriptInterface
        fun openSettings() {
            runOnUiThread { startActivity(Intent(this@MainActivity, SetupActivity::class.java)) }
        }

        @JavascriptInterface
        fun exit() {
            runOnUiThread { finish() }
        }

        @JavascriptInterface
        fun version(): String = "${BuildConfigInfo.VERSION} (Android ${Build.VERSION.RELEASE})"
    }
}

/** Kleine Hilfe statt BuildConfig (bleibt so ohne zusätzliche Gradle-Optionen kompilierbar). */
object BuildConfigInfo {
    const val VERSION = "0.1.0"
}
