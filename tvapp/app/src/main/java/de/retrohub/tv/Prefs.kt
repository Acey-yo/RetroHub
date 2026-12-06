package de.retrohub.tv

import android.content.Context

object Prefs {
    private const val FILE = "retrohub"
    private const val KEY_SERVER = "server"

    fun server(ctx: Context): String? =
        ctx.getSharedPreferences(FILE, Context.MODE_PRIVATE).getString(KEY_SERVER, null)

    fun setServer(ctx: Context, url: String) {
        ctx.getSharedPreferences(FILE, Context.MODE_PRIVATE).edit().putString(KEY_SERVER, url).apply()
    }

    /** "192.168.1.5" -> "http://192.168.1.5:8787", Schrägstrich am Ende entfernen. */
    fun normalize(input: String): String {
        var s = input.trim().trimEnd('/')
        if (!s.startsWith("http://") && !s.startsWith("https://")) s = "http://$s"
        val hostPart = s.substringAfter("://")
        if (!hostPart.contains(':')) s += ":8787"
        return s
    }
}
