package de.retrohub.tv

import android.app.Activity
import android.graphics.Color
import android.os.Bundle
import android.text.InputType
import android.view.Gravity
import android.view.inputmethod.EditorInfo
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.Executors

/** Server-Adresse eingeben oder im Netz suchen. */
class SetupActivity : Activity() {

    private val pool = Executors.newFixedThreadPool(6)
    private lateinit var input: EditText
    private lateinit var status: TextView

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val pad = (resources.displayMetrics.density * 48).toInt()
        val title = TextView(this).apply {
            setText(R.string.setup_title)
            textSize = 34f
            setTextColor(Color.WHITE)
        }
        input = EditText(this).apply {
            setText(Prefs.server(this@SetupActivity) ?: "http://retrohub:8787")
            hint = getString(R.string.setup_hint)
            textSize = 24f
            setTextColor(Color.WHITE)
            setHintTextColor(Color.GRAY)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
            imeOptions = EditorInfo.IME_ACTION_DONE
            setSingleLine()
            setOnEditorActionListener { _, _, _ -> save(); true }
        }
        status = TextView(this).apply {
            textSize = 20f
            setTextColor(Color.rgb(220, 210, 255))
        }
        val search = Button(this).apply {
            setText(R.string.setup_search)
            textSize = 20f
            setOnClickListener { searchNetwork() }
        }
        val save = Button(this).apply {
            setText(R.string.setup_save)
            textSize = 20f
            setOnClickListener { save() }
        }
        val buttons = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            addView(save)
            addView(search)
        }
        setContentView(LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(pad * 2, pad, pad * 2, pad)
            setBackgroundColor(Color.rgb(42, 29, 99))
            addView(title)
            addView(input)
            addView(buttons)
            addView(status)
        })
        if (Prefs.server(this) == null) searchNetwork()
        input.requestFocus()
    }

    private fun probe(url: String): Boolean = try {
        val c = URL("$url/api/info").openConnection() as HttpURLConnection
        c.connectTimeout = 1500
        c.readTimeout = 1500
        val ok = c.responseCode == 200 && c.inputStream.bufferedReader().readText().contains("\"moonlight\"")
        c.disconnect()
        ok
    } catch (e: Exception) {
        false
    }

    private fun save() {
        val url = Prefs.normalize(input.text.toString())
        status.setText(R.string.setup_searching)
        pool.execute {
            val ok = probe(url)
            runOnUiThread {
                if (ok) {
                    Prefs.setServer(this, url)
                    finish()
                } else {
                    status.setText(R.string.setup_bad)
                }
            }
        }
    }

    private fun searchNetwork() {
        status.setText(R.string.setup_searching)
        val candidates = listOf("retrohub", "retrohub.local", "retrohub.fritz.box", "retrohub.lan", "retrohub.home")
            .map { "http://$it:8787" }
        pool.execute {
            val found = candidates.firstOrNull { probe(it) }
            runOnUiThread {
                if (found != null) {
                    input.setText(found)
                    status.text = getString(R.string.setup_found, found)
                } else {
                    status.setText(R.string.setup_not_found)
                }
            }
        }
    }

    override fun onDestroy() {
        pool.shutdownNow()
        super.onDestroy()
    }
}
