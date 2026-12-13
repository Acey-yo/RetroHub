package de.retrohub.tv;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.LinearGradient;
import android.graphics.Matrix;
import android.graphics.Paint;
import android.graphics.PorterDuff;
import android.graphics.PorterDuffXfermode;
import android.graphics.Shader;
import android.util.AttributeSet;
import android.view.View;

/**
 * Szene aus dem gewählten Spiel oben rechts hinter der Startseite: Pixel bleiben scharf, nach
 * links und unten läuft das Bild weich in den Hintergrund aus. Wechsel werden überblendet.
 */
public class HeroImage extends View {
    private final Paint pixels = new Paint();
    private final Paint mask = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Matrix matrix = new Matrix();
    private Bitmap current;
    private Bitmap previous;
    private float mix = 1f;
    private LinearGradient fadeLeft;
    private LinearGradient fadeBottom;
    private LinearGradient fadeTop;

    public HeroImage(Context c) {
        this(c, null);
    }

    public HeroImage(Context c, AttributeSet attrs) {
        super(c, attrs);
        pixels.setFilterBitmap(false);   // Retro-Pixel nicht verwischen
        pixels.setDither(false);
        mask.setXfermode(new PorterDuffXfermode(PorterDuff.Mode.DST_IN));
        setLayerType(LAYER_TYPE_HARDWARE, null);
        setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_NO);
    }

    Bitmap bitmap() {
        return current;
    }

    /** Neues Bild (oder null) – das alte wird ausgeblendet. */
    void show(Bitmap next) {
        if (next == current) {
            return;
        }
        previous = current;
        current = next;
        animate().cancel();
        mix = 0f;
        final long start = System.currentTimeMillis();
        postOnAnimation(new Runnable() {
            @Override
            public void run() {
                mix = Math.min(1f, (System.currentTimeMillis() - start) / 420f);
                invalidate();
                if (mix < 1f) {
                    postOnAnimation(this);
                } else {
                    previous = null;
                }
            }
        });
    }

    @Override
    protected void onSizeChanged(int w, int h, int oldw, int oldh) {
        // links gut die Hälfte ausblenden, unten ab der Mitte, oben ein Stück unter der Leiste
        fadeLeft = new LinearGradient(0, 0, w * 0.6f, 0, 0x00000000, 0xFF000000, Shader.TileMode.CLAMP);
        fadeBottom = new LinearGradient(0, h * 0.4f, 0, h, 0xFF000000, 0x00000000, Shader.TileMode.CLAMP);
        fadeTop = new LinearGradient(0, 0, 0, h * 0.22f, 0x33000000, 0xFF000000, Shader.TileMode.CLAMP);
    }

    @Override
    protected void onDraw(Canvas canvas) {
        int w = getWidth();
        int h = getHeight();
        if (w == 0 || h == 0 || (current == null && previous == null)) {
            return;
        }
        int layer = canvas.saveLayer(0, 0, w, h, null);
        if (previous != null && mix < 1f) {
            drawCropped(canvas, previous, w, h, (int) (255 * (1f - mix)));
        }
        if (current != null) {
            drawCropped(canvas, current, w, h, (int) (255 * mix));
        }
        mask.setShader(fadeLeft);
        canvas.drawRect(0, 0, w, h, mask);
        mask.setShader(fadeBottom);
        canvas.drawRect(0, 0, w, h, mask);
        mask.setShader(fadeTop);
        canvas.drawRect(0, 0, w, h, mask);
        canvas.restoreToCount(layer);
    }

    private void drawCropped(Canvas canvas, Bitmap b, int w, int h, int alpha) {
        float scale = Math.max(w / (float) b.getWidth(), h / (float) b.getHeight());
        matrix.setScale(scale, scale);
        matrix.postTranslate((w - b.getWidth() * scale) / 2f, (h - b.getHeight() * scale) / 2f);
        pixels.setAlpha(alpha);
        canvas.drawBitmap(b, matrix, pixels);
    }
}
