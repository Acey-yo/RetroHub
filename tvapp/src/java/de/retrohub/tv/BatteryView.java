package de.retrohub.tv;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.RectF;
import android.view.View;

/**
 * Kleine Akku-Anzeige: Umriss mit Füllstand, unter 20 % rot, unbekannt = leer.
 * Am Ladekabel grün mit Blitz.
 */
final class BatteryView extends View {
    static final int CHARGE_GREEN = 0xFF3DDC84;
    private final Paint stroke = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint fill = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint bolt = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint boltEdge = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Path boltPath = new Path();
    private final RectF box = new RectF();
    private final float density;
    private int percent = -1;
    private boolean inverted;
    private boolean cable;

    BatteryView(Context c) {
        super(c);
        density = c.getResources().getDisplayMetrics().density;
        stroke.setStyle(Paint.Style.STROKE);
        stroke.setStrokeWidth(1.5f * density);
        fill.setStyle(Paint.Style.FILL);
        bolt.setStyle(Paint.Style.FILL);
        boltEdge.setStyle(Paint.Style.STROKE);
        boltEdge.setStrokeJoin(Paint.Join.ROUND);
        boltEdge.setStrokeWidth(1.6f * density);
        setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_NO);
        updateColors();
    }

    /** -1 = unbekannt */
    void setPercent(int p) {
        percent = p < 0 ? -1 : Math.min(100, p);
        updateColors();
        invalidate();
    }

    /** Ladekabel steckt: grün füllen und einen Blitz zeigen. */
    void setCable(boolean on) {
        if (on != cable) {
            cable = on;
            updateColors();
            invalidate();
        }
    }

    boolean onCable() {
        return cable;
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
        fill.setColor(cable ? CHARGE_GREEN : percent >= 0 && percent < 20 ? 0xFFFF5A5A : base);
        bolt.setColor(base);
        boltEdge.setColor(inverted ? 0xFFFFFFFF : 0xFF15171D);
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
        if (cable) {
            // Blitz mittig im Gehäuse, mit Rand – sichtbar auf Füllung und auf leerem Teil
            float bh = h * 0.86f;
            float bw = bh * 0.62f;
            float x0 = (w - bw) / 2;
            float y0 = (h - bh) / 2;
            float[] pts = {0.62f, 0f, 0.08f, 0.56f, 0.44f, 0.56f, 0.34f, 1f, 0.92f, 0.42f, 0.55f, 0.42f};
            boltPath.reset();
            boltPath.moveTo(x0 + pts[0] * bw, y0 + pts[1] * bh);
            for (int i = 2; i < pts.length; i += 2) {
                boltPath.lineTo(x0 + pts[i] * bw, y0 + pts[i + 1] * bh);
            }
            boltPath.close();
            canvas.drawPath(boltPath, boltEdge);
            canvas.drawPath(boltPath, bolt);
        }
    }
}
