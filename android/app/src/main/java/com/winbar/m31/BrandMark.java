package com.winbar.m31;

import android.graphics.Canvas;
import android.graphics.LinearGradient;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.RectF;
import android.graphics.Shader;

/**
 * Draws the WinBAR app-icon tile (gradient rounded square with the phone-and-bar
 * glyph) on any Canvas. Coordinates are designed against a 409-unit reference
 * tile and scaled to the requested size.
 */
final class BrandMark {
    private static final float REF = 409f;

    private BrandMark() {
    }

    static void draw(Canvas canvas, float x, float y, float size, Paint paint, RectF r) {
        float k = size / REF;
        paint.setStyle(Paint.Style.FILL);

        // Tile fill: deep navy gradient.
        r.set(x, y, x + 409 * k, y + 409 * k);
        paint.setShader(new LinearGradient(x + 32 * k, y + 24 * k, x + 384 * k, y + 392 * k,
                new int[]{0xFF061C32, 0xFF08162F, 0xFF110F3A, 0xFF180A3E}, null, Shader.TileMode.CLAMP));
        canvas.drawRoundRect(r, 88 * k, 88 * k, paint);

        // Tile border: cyan -> blue -> purple gradient stroke.
        paint.setStyle(Paint.Style.STROKE);
        paint.setStrokeWidth(14 * k);
        r.set(x + 7 * k, y + 7 * k, x + 402 * k, y + 402 * k);
        paint.setShader(new LinearGradient(x + 40 * k, y + 33 * k, x + 368 * k, y + 376 * k,
                new int[]{0xFF00E4FC, 0xFF12AEFF, 0xFF4E76FF, 0xFF9646FD, 0xFFB14AFA}, null, Shader.TileMode.CLAMP));
        canvas.drawRoundRect(r, 81 * k, 81 * k, paint);

        // Phone body + outline.
        paint.setStyle(Paint.Style.FILL);
        paint.setShader(null);
        paint.setColor(0xFF07182F);
        r.set(x + 82 * k, y + 107 * k, x + 327 * k, y + 240 * k);
        canvas.drawRoundRect(r, 48 * k, 48 * k, paint);

        paint.setStyle(Paint.Style.STROKE);
        paint.setStrokeWidth(14 * k);
        r.set(x + 89 * k, y + 114 * k, x + 320 * k, y + 233 * k);
        paint.setShader(new LinearGradient(x + 82 * k, y + 107 * k, x + 327 * k, y + 233 * k,
                new int[]{0xFF0CE0FA, 0xFF28A6FF, 0xFF666AFF, 0xFFAA50FD}, null, Shader.TileMode.CLAMP));
        canvas.drawRoundRect(r, 41 * k, 41 * k, paint);

        // Camera dot.
        paint.setStyle(Paint.Style.FILL);
        paint.setShader(null);
        paint.setColor(0xFF466CD2);
        canvas.drawCircle(x + 204.5f * k, y + 150 * k, 7.6f * k, paint);

        // Stretched bar: fill covers the phone outline behind it, then gradient stroke.
        paint.setColor(0xFF07142A);
        r.set(x + 29 * k, y + 193 * k, x + 380 * k, y + 302 * k);
        canvas.drawRoundRect(r, 50 * k, 50 * k, paint);

        paint.setStyle(Paint.Style.STROKE);
        paint.setStrokeWidth(14 * k);
        r.set(x + 36 * k, y + 200 * k, x + 373 * k, y + 295 * k);
        paint.setShader(new LinearGradient(x + 29 * k, y + 193 * k, x + 380 * k, y + 302 * k,
                new int[]{0xFF00E5FF, 0xFF22ADFF, 0xFF4A7CFF, 0xFF964EFD, 0xFFB04AFA}, null, Shader.TileMode.CLAMP));
        canvas.drawRoundRect(r, 43 * k, 43 * k, paint);

        // Windows logo (four slightly slanted panes).
        paint.setStyle(Paint.Style.FILL);
        paint.setShader(null);
        paint.setColor(0xFF1AD6FF);
        drawPane(canvas, paint, x, y, k, 63, 232, 84, 229, 84, 247, 62, 248);
        drawPane(canvas, paint, x, y, k, 88, 228, 112, 224, 110, 244, 88, 246);
        drawPane(canvas, paint, x, y, k, 60, 251, 83, 250, 83, 269, 59, 270);
        drawPane(canvas, paint, x, y, k, 88, 249, 110, 247, 110, 266, 88, 268);

        // Separator.
        paint.setColor(0xFF70EBFA);
        r.set(x + 132.5f * k, y + 224 * k, x + 136.3f * k, y + 272 * k);
        canvas.drawRoundRect(r, 1.9f * k, 1.9f * k, paint);

        // Clock.
        paint.setStyle(Paint.Style.STROKE);
        paint.setStrokeWidth(4.4f * k);
        paint.setStrokeCap(Paint.Cap.ROUND);
        paint.setStrokeJoin(Paint.Join.ROUND);
        paint.setColor(0xFFF0EEFF);
        canvas.drawCircle(x + 175 * k, y + 248 * k, 17.4f * k, paint);
        canvas.drawLine(x + 174.5f * k, y + 237.5f * k, x + 174.5f * k, y + 249.5f * k, paint);
        canvas.drawLine(x + 174.5f * k, y + 249.5f * k, x + 185.5f * k, y + 259f * k, paint);
        paint.setStrokeCap(Paint.Cap.BUTT);

        // Cloud outline: filled silhouette with a smaller cut-out in the bar colour.
        paint.setStyle(Paint.Style.FILL);
        paint.setColor(0xFFE8E6FF);
        drawCloud(canvas, x, y, k, false);
        paint.setColor(0xFF07142A);
        drawCloud(canvas, x, y, k, true);

        // Music note.
        paint.setColor(0xFFC9B8FF);
        canvas.drawOval(oval(x, y, k, 273.8f, 250.8f, 288.2f, 265.2f), paint);
        canvas.drawOval(oval(x, y, k, 291.3f, 247.3f, 305.7f, 261.7f), paint);
        r.set(x + 280.2f * k, y + 231.5f * k, x + 286.4f * k, y + 258 * k);
        canvas.drawRoundRect(r, 3.1f * k, 3.1f * k, paint);
        r.set(x + 297.7f * k, y + 226 * k, x + 303.9f * k, y + 254.5f * k);
        canvas.drawRoundRect(r, 3.1f * k, 3.1f * k, paint);
        drawPane(canvas, paint, x, y, k, 280.2f, 229, 303.9f, 222, 303.9f, 230.4f, 280.2f, 237.4f);

        // Signal bars.
        paint.setColor(0xFFC3AEFF);
        float[] barsX = {319.5f, 330.5f, 341.5f, 352.5f};
        float[] barsTop = {250f, 242f, 234f, 224f};
        for (int i = 0; i < barsX.length; i++) {
            r.set(x + barsX[i] * k, y + barsTop[i] * k, x + (barsX[i] + 6.6f) * k, y + 267 * k);
            canvas.drawRoundRect(r, 3.3f * k, 3.3f * k, paint);
        }
    }

    private static void drawPane(Canvas canvas, Paint paint, float x, float y, float k,
                                 float x0, float y0, float x1, float y1, float x2, float y2, float x3, float y3) {
        Path p = new Path();
        p.moveTo(x + x0 * k, y + y0 * k);
        p.lineTo(x + x1 * k, y + y1 * k);
        p.lineTo(x + x2 * k, y + y2 * k);
        p.lineTo(x + x3 * k, y + y3 * k);
        p.close();
        canvas.drawPath(p, paint);
    }

    private static RectF oval(float x, float y, float k, float l, float t, float r, float b) {
        return new RectF(x + l * k, y + t * k, x + r * k, y + b * k);
    }

    private static void drawCloud(Canvas canvas, float x, float y, float k, boolean inner) {
        Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
        p.setStyle(Paint.Style.FILL);
        RectF r = new RectF();
        if (inner) {
            r.set(x + 211.5f * k, y + 253.5f * k, x + 252 * k, y + 264.5f * k);
            canvas.drawRoundRect(r, 5.5f * k, 5.5f * k, p);
            canvas.drawCircle(x + 220 * k, y + 254 * k, 7.9f * k, p);
            canvas.drawCircle(x + 235.5f * k, y + 243 * k, 9.9f * k, p);
            canvas.drawCircle(x + 247.5f * k, y + 254 * k, 6.9f * k, p);
        } else {
            r.set(x + 207 * k, y + 249 * k, x + 256 * k, y + 268 * k);
            canvas.drawRoundRect(r, 9.5f * k, 9.5f * k, p);
            canvas.drawCircle(x + 220 * k, y + 254 * k, 11.5f * k, p);
            canvas.drawCircle(x + 235.5f * k, y + 243 * k, 13.5f * k, p);
            canvas.drawCircle(x + 247.5f * k, y + 254 * k, 10.5f * k, p);
        }
    }
}
