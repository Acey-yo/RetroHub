package de.retrohub.tv;

import android.content.Context;
import android.graphics.Typeface;
import android.view.View;
import android.view.ViewGroup;
import android.widget.TextView;

/** Archivo in drei festen Schnitten (aus den Assets, funktioniert ab Fire OS 5). */
final class Fonts {
    private static Typeface display;
    private static Typeface text;
    private static Typeface bold;

    private Fonts() {}

    static synchronized void init(Context c) {
        if (display != null) {
            return;
        }
        try {
            display = Typeface.createFromAsset(c.getAssets(), "fonts/rh_display.ttf");
            text = Typeface.createFromAsset(c.getAssets(), "fonts/rh_text.ttf");
            bold = Typeface.createFromAsset(c.getAssets(), "fonts/rh_text_bold.ttf");
        } catch (RuntimeException e) {
            display = Typeface.DEFAULT_BOLD;
            text = Typeface.DEFAULT;
            bold = Typeface.DEFAULT_BOLD;
        }
    }

    static Typeface display() {
        return display;
    }

    static Typeface text() {
        return text;
    }

    static Typeface bold() {
        return bold;
    }

    /** Allen Texten die Grundschrift geben; Überschriften setzt der Aufrufer danach gezielt. */
    static void applyText(View v) {
        if (v instanceof TextView) {
            ((TextView) v).setTypeface(text);
        } else if (v instanceof ViewGroup) {
            ViewGroup g = (ViewGroup) v;
            for (int i = 0; i < g.getChildCount(); i++) {
                applyText(g.getChildAt(i));
            }
        }
    }

    static void display(TextView... views) {
        for (TextView v : views) {
            v.setTypeface(display);
        }
    }

    static void bold(TextView... views) {
        for (TextView v : views) {
            v.setTypeface(bold);
        }
    }
}
