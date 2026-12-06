package de.retrohub.tv;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Rect;
import android.graphics.RectF;
import android.graphics.Typeface;
import android.util.AttributeSet;
import android.util.TypedValue;
import android.view.View;

/**
 * Senkrechte A–Z-Leiste neben dem Raster. Ein einziger fokussierbarer View, der selbst zeichnet –
 * schneller als 27 einzelne Textfelder und einfacher zu bedienen.
 */
public final class LetterRail extends View {
    interface Listener {
        void onLetterPicked(int index);
    }

    private static final int INK = 0xFF15171D;

    private final Paint textPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint dotPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint trackPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final RectF track = new RectF();
    private final float maxStep;
    private final float maxText;
    private Typeface regular = Typeface.DEFAULT;
    private Typeface strong = Typeface.DEFAULT_BOLD;
    private String[] letters = new String[0];
    private int current = -1;
    private Listener listener;

    public LetterRail(Context context) {
        this(context, null);
    }

    public LetterRail(Context context, AttributeSet attrs) {
        super(context, attrs);
        maxStep = TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, 21, getResources().getDisplayMetrics());
        maxText = TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_SP, 12.5f, getResources().getDisplayMetrics());
        textPaint.setTextAlign(Paint.Align.CENTER);
        trackPaint.setColor(0x1FFFFFFF);
        setFocusable(true);
        setFocusableInTouchMode(true);
        setContentDescription("A–Z");
    }

    void setTypefaces(Typeface regular, Typeface strong) {
        this.regular = regular;
        this.strong = strong;
        invalidate();
    }

    void setListener(Listener l) {
        listener = l;
    }

    void setLetters(String[] l) {
        letters = l;
        if (current >= letters.length) {
            current = letters.length - 1;
        }
        invalidate();
    }

    int count() {
        return letters.length;
    }

    int current() {
        return current;
    }

    void setCurrent(int index) {
        if (index != current) {
            current = index;
            invalidate();
        }
    }

    /** Einen Buchstaben weiter oder zurück; meldet die Wahl an den Listener. */
    boolean step(int delta) {
        if (letters.length == 0) {
            return false;
        }
        int next = Math.max(0, Math.min(letters.length - 1, (current < 0 ? 0 : current) + delta));
        if (next == current) {
            return false;
        }
        current = next;
        invalidate();
        if (listener != null) {
            listener.onLetterPicked(current);
        }
        return true;
    }

    @Override
    protected void onFocusChanged(boolean gainFocus, int direction, Rect previouslyFocusedRect) {
        super.onFocusChanged(gainFocus, direction, previouslyFocusedRect);
        invalidate();
    }

    @Override
    protected void onDraw(Canvas canvas) {
        int n = letters.length;
        if (n == 0) {
            return;
        }
        float top = getPaddingTop();
        float height = getHeight() - top - getPaddingBottom();
        float step = Math.min(maxStep, height / n);
        float block = step * n;
        float y0 = top + (height - block) / 2f;
        float cx = getWidth() / 2f;
        boolean focused = isFocused();
        textPaint.setTextSize(Math.min(maxText, step * 0.7f));

        if (focused) {
            float w = Math.min(getWidth(), step * 1.7f);
            track.set(cx - w / 2f, y0 - step * 0.35f, cx + w / 2f, y0 + block + step * 0.35f);
            canvas.drawRoundRect(track, w / 2f, w / 2f, trackPaint);
        }
        for (int i = 0; i < n; i++) {
            float cy = y0 + step * i + step / 2f;
            if (i == current) {
                dotPaint.setColor(focused ? 0xF5FFFFFF : 0x3DFFFFFF);
                float r = Math.min(step * 0.62f, maxStep * 0.62f) * (focused ? 1.18f : 1f);
                canvas.drawCircle(cx, cy, r, dotPaint);
                textPaint.setColor(focused ? INK : 0xFFFFFFFF);
                textPaint.setTypeface(strong);
            } else {
                textPaint.setColor(focused ? 0xC2FFFFFF : 0x80FFFFFF);
                textPaint.setTypeface(regular);
            }
            float baseline = cy - (textPaint.descent() + textPaint.ascent()) / 2f;
            canvas.drawText(letters[i], cx, baseline, textPaint);
        }
    }
}
