package com.winbar.m31;

import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.Typeface;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.util.TypedValue;

/** Shared brand palette and small UI helpers (no AndroidX needed). */
final class Ui {
    static final int INK = 0xFF070B14;
    static final int CARD = 0xFF101A2E;
    static final int CARD_DEEP = 0xFF0B1424;
    static final int INPUT = 0xFF0A1324;
    static final int LINE = 0xFF223252;
    static final int LINE_SOFT = 0xFF1A2840;
    static final int TEXT = 0xFFF3F7FC;
    static final int MUTED = 0xFF8B98B3;
    static final int FAINT = 0xFF5F6E8C;
    static final int MINT = 0xFF5EEAD4;
    static final int MINT_TEXT = 0xFF05201D;
    static final int MINT_DARK = 0xFF0E3B39;
    static final int AMBER = 0xFFFFB454;
    static final int CORAL = 0xFFFB7185;
    static final int GREEN = 0xFF4ADE80;

    private Ui() {}

    static int dp(Context context, float value) {
        return Math.round(TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, value, context.getResources().getDisplayMetrics()));
    }

    static float sp(Context context, float value) {
        return TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_SP, value, context.getResources().getDisplayMetrics());
    }

    static Typeface regular() {
        return Typeface.create("sans-serif", Typeface.NORMAL);
    }

    static Typeface medium() {
        return Typeface.create("sans-serif-medium", Typeface.NORMAL);
    }

    static Typeface bold() {
        return Typeface.create("sans-serif", Typeface.BOLD);
    }

    static Typeface black() {
        return Typeface.create("sans-serif-black", Typeface.NORMAL);
    }

    static Typeface mono() {
        return Typeface.create("monospace", Typeface.BOLD);
    }

    static GradientDrawable rounded(int fill, int strokeColor, float strokePx, float radiusPx) {
        GradientDrawable d = new GradientDrawable();
        d.setShape(GradientDrawable.RECTANGLE);
        d.setColor(fill);
        d.setCornerRadius(radiusPx);
        if (strokePx > 0) {
            d.setStroke(Math.max(1, Math.round(strokePx)), strokeColor);
        }
        return d;
    }

    static Drawable rippleRounded(Context context, int fill, int strokeColor, float strokeDp, float radiusDp, int rippleColor) {
        GradientDrawable content = rounded(fill, strokeColor, dp(context, strokeDp), dp(context, radiusDp));
        return new RippleDrawable(ColorStateList.valueOf(rippleColor), content, null);
    }
}
