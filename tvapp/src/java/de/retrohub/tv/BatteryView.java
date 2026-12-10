package de.retrohub.tv;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.RectF;
import android.view.View;

/** Kleine Akku-Anzeige: Umriss mit Füllstand, unter 20 % rot, unbekannt = gestrichelt leer. */
final class BatteryView extends View {
    private final Paint stroke = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint fill = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final RectF box = new RectF();
    private final float density;
    private int percent = -1;
    private boolean inverted;

    BatteryView(Context c) {
        super(c);
        density = c.getResources().getDisplayMetrics().density;
        stroke.setStyle(Paint.Style.STROKE);
        stroke.setStrokeWidth(1.5f * density);
        fill.setStyle(Paint.Style.FILL);
        setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_NO);
        updateColors();
    }

    /** -1 = unbekannt */
    void setPercent(int p) {
        percent = p < 0 ? -1 : Math.min(100, p);
        updateColors();
        invalidate();
    }

    /** Auf heller (fokussierter) Fläche dunkel zeichnen. */
    void setInverted(boolean inv) {
        if (inv != inverted) {
            inverted = inv;
            updateColors();
            invalidate();
        }
    }

    private void updateColors() {
        int base = inverted ? 0xFF15171D : 0xFFFFFFFF;
        stroke.setColor(percent < 0 ? (base & 0x00FFFFFF) | 0x66000000 : (base & 0x00FFFFFF) | 0xCC000000);
        fill.setColor(percent >= 0 && percent < 20 ? 0xFFFF5A5A : base);
    }

    @Override
    protected void onMeasure(int widthMeasureSpec, int heightMeasureSpec) {
        setMeasuredDimension((int) (30 * density), (int) (14 * density));
    }

    @Override
    protected void onDraw(Canvas canvas) {
        float d = density;
        float w = getWidth() - 3 * d;
        float h = getHeight();
        float r = 3 * d;
        float in = stroke.getStrokeWidth() / 2;
        box.set(in, in, w - in, h - in);
        canvas.drawRoundRect(box, r, r, stroke);
        // Pol
        box.set(w, h * 0.3f, w + 2.5f * d, h * 0.7f);
        canvas.drawRoundRect(box, d, d, percent < 0 ? stroke : fill);
        if (percent > 0) {
            float pad = 2.5f * d;
            float inner = (w - 2 * pad) * Math.max(0.08f, percent / 100f);
            box.set(pad, pad, pad + inner, h - pad);
            canvas.drawRoundRect(box, r / 2, r / 2, fill);
        }
    }
}
