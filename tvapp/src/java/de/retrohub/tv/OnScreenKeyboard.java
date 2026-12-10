package de.retrohub.tv;

import android.content.Context;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.widget.LinearLayout;
import android.widget.TextView;

import com.limelight.R;

/**
 * Bildschirmtastatur für die Suche – bedienbar mit Fernbedienung und Controller (über den Server).
 * Die Systemtastatur lässt sich vom Controller nicht steuern, deshalb eine eigene wie in der
 * Couch-Oberfläche: A–Z, Leerzeichen, 0–9, Löschen, Fertig in zehn Spalten.
 */
final class OnScreenKeyboard {
    interface Listener {
        void onKeyboardText(String text);

        void onKeyboardDone();
    }

    static final int COLUMNS = 10;
    static final int MAX_LENGTH = 40;
    static final String DEL = "\u0008";
    static final String DONE = "\n";

    private static final String[] LABELS;
    private static final String[] VALUES;
    private static final int[] SPANS;
    static final int[] ROW;
    static final int[] COL;

    static {
        int n = 26 + 1 + 10 + 2;
        LABELS = new String[n];
        VALUES = new String[n];
        SPANS = new int[n];
        int i = 0;
        for (char c = 'A'; c <= 'Z'; c++, i++) {
            LABELS[i] = String.valueOf(c);
            VALUES[i] = String.valueOf(c).toLowerCase();
            SPANS[i] = 1;
        }
        LABELS[i] = "Leerzeichen";
        VALUES[i] = " ";
        SPANS[i++] = 4;
        for (char c = '0'; c <= '9'; c++, i++) {
            LABELS[i] = String.valueOf(c);
            VALUES[i] = String.valueOf(c);
            SPANS[i] = 1;
        }
        LABELS[i] = "Löschen";
        VALUES[i] = DEL;
        SPANS[i++] = 5;
        LABELS[i] = "Fertig";
        VALUES[i] = DONE;
        SPANS[i] = 5;
        ROW = new int[n];
        COL = new int[n];
        int row = 0;
        int col = 0;
        for (int k = 0; k < n; k++) {
            if (col + SPANS[k] > COLUMNS) {
                row++;
                col = 0;
            }
            ROW[k] = row;
            COL[k] = col;
            col += SPANS[k];
        }
    }

    private final Listener listener;
    private final TextView[] keys = new TextView[LABELS.length];
    private final StringBuilder text = new StringBuilder();
    private int index;

    OnScreenKeyboard(Context ctx, LinearLayout container, Listener listener) {
        this.listener = listener;
        float d = ctx.getResources().getDisplayMetrics().density;
        LinearLayout rowView = null;
        int row = -1;
        for (int k = 0; k < LABELS.length; k++) {
            if (ROW[k] != row) {
                row = ROW[k];
                rowView = new LinearLayout(ctx);
                rowView.setOrientation(LinearLayout.HORIZONTAL);
                rowView.setWeightSum(COLUMNS);
                LinearLayout.LayoutParams rp = new LinearLayout.LayoutParams(
                        LinearLayout.LayoutParams.MATCH_PARENT, (int) (38 * d));
                rp.topMargin = row == 0 ? 0 : (int) (5 * d);
                container.addView(rowView, rp);
            }
            TextView key = new TextView(ctx);
            key.setText(LABELS[k]);
            key.setGravity(Gravity.CENTER);
            key.setTextSize(TypedValue.COMPLEX_UNIT_SP, SPANS[k] > 1 ? 16 : 18);
            key.setTextColor(ctx.getResources().getColorStateList(R.color.rh_sel_text));
            key.setBackgroundResource(R.drawable.rh_key_bg);
            key.setTypeface(Fonts.bold());
            key.setSingleLine(true);
            final int which = k;
            key.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    select(which);
                    press();
                }
            });
            LinearLayout.LayoutParams kp = new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.MATCH_PARENT, SPANS[k]);
            int gap = (int) (3 * d);
            kp.leftMargin = COL[k] == 0 ? 0 : gap;
            kp.rightMargin = COL[k] + SPANS[k] >= COLUMNS ? 0 : gap;
            rowView.addView(key, kp);
            keys[k] = key;
        }
        select(0);
    }

    String text() {
        return text.toString();
    }

    void setText(String t) {
        text.setLength(0);
        text.append(t == null ? "" : t);
    }

    int index() {
        return index;
    }

    String selectedLabel() {
        return LABELS[index];
    }

    void select(int k) {
        if (k < 0 || k >= keys.length) {
            return;
        }
        keys[index].setSelected(false);
        index = k;
        keys[index].setSelected(true);
    }

    /** Auswahl in eine Richtung bewegen (View.FOCUS_*) – gleiche Logik wie in der Couch-Oberfläche. */
    void move(int dir) {
        select(neighbour(index, dir));
    }

    static int neighbour(int from, int dir) {
        int row = ROW[from];
        if (dir == View.FOCUS_LEFT) {
            return from > 0 && ROW[from - 1] == row ? from - 1 : from;
        }
        if (dir == View.FOCUS_RIGHT) {
            return from < ROW.length - 1 && ROW[from + 1] == row ? from + 1 : from;
        }
        int target = row + (dir == View.FOCUS_UP ? -1 : 1);
        float centre = COL[from] + SPANS[from] / 2f;
        int best = -1;
        float bestDist = Float.MAX_VALUE;
        for (int k = 0; k < ROW.length; k++) {
            if (ROW[k] != target) {
                continue;
            }
            if (COL[k] <= centre && centre < COL[k] + SPANS[k]) {
                return k;
            }
            float dist = Math.abs(COL[k] + SPANS[k] / 2f - centre);
            if (dist < bestDist) {
                bestDist = dist;
                best = k;
            }
        }
        return best >= 0 ? best : from;
    }

    void press() {
        String v = VALUES[index];
        if (DONE.equals(v)) {
            listener.onKeyboardDone();
        } else if (DEL.equals(v)) {
            backspace();
        } else {
            type(v);
        }
    }

    void backspace() {
        if (text.length() > 0) {
            text.setLength(text.length() - 1);
            listener.onKeyboardText(text.toString());
        }
    }

    /** Ein Zeichen anhängen (auch von einer echten Tastatur). Kein Leerzeichen am Anfang. */
    void type(String s) {
        if (text.length() >= MAX_LENGTH || (text.length() == 0 && " ".equals(s))) {
            return;
        }
        text.append(s.toLowerCase());
        listener.onKeyboardText(text.toString());
    }
}
