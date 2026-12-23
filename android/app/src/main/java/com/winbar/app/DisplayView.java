package com.winbar.app;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.LinearGradient;
import android.graphics.Paint;
import android.graphics.RadialGradient;
import android.graphics.Rect;
import android.graphics.RectF;
import android.graphics.Shader;
import android.graphics.Typeface;
import android.os.Handler;
import android.os.Looper;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewConfiguration;

import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.List;
import java.util.Locale;

/**
 * Full-screen display surface.
 *
 * Shows the newest decoded JPEG frame edge to edge, or a locally drawn idle
 * dashboard when no frames have arrived yet. Interactive regions ("hotspots")
 * sent by the host can be tapped even when touch passthrough is off; the
 * volume slider also supports dragging. Drags elsewhere and single taps
 * outside hotspots are forwarded only while touch passthrough is enabled. A
 * tap outside hotspots with touch off (or a two-finger tap) asks the activity
 * to reopen the controls overlay.
 */
final class DisplayView extends View {
    interface TouchForwarder {
        void onTouchForwarded(String action, float nx, float ny);
    }

    interface TapSender {
        void onHotspotTap(String id, float nx, float ny);
    }

    /** A tappable region in normalised (0..1) frame coordinates. */
    static final class Hotspot {
        final String id;
        final float x, y, w, h;

        Hotspot(String id, float x, float y, float w, float h) {
            this.id = id;
            this.x = x;
            this.y = y;
            this.w = w;
            this.h = h;
        }

        boolean contains(float nx, float ny) {
            return nx >= x && nx <= x + w && ny >= y && ny <= y + h;
        }
    }

    private static final String SLIDER_ID = "vol:slider";

    private final List<Hotspot> hotspots = new ArrayList<>();
    private TapSender tapSender;
    private Hotspot downHotspot;
    private boolean sliderDragging;
    private float lastSliderNx = -1f;

    private Bitmap frame;
    private final Rect dst = new Rect();
    private final RectF rect = new RectF();
    private final Paint bitmapPaint = new Paint(Paint.FILTER_BITMAP_FLAG | Paint.DITHER_FLAG);
    private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final int touchSlop;

    private boolean connected;
    private String statusTitle = "Waiting for your PC";
    private String statusSub = "Run WinBAR on your computer, then pair from this app.";
    private boolean touchEnabled;
    private TouchForwarder touchForwarder;
    private Runnable onRequestControls;

    private int activePointerId = MotionEvent.INVALID_POINTER_ID;
    private float downX, downY, lastSentX, lastSentY;
    private boolean dragging;

    private final Handler handler = new Handler(Looper.getMainLooper());
    private boolean clockScheduled;
    private final Runnable clockTick = new Runnable() {
        @Override
        public void run() {
            clockScheduled = false;
            invalidate();
            scheduleIdleClock();
        }
    };

    DisplayView(Context context) {
        super(context);
        touchSlop = ViewConfiguration.get(context).getScaledTouchSlop();
        setFocusable(true);
        setBackgroundColor(Ui.INK);
    }

    void setTouchForwarder(TouchForwarder forwarder) {
        this.touchForwarder = forwarder;
    }

    void setOnRequestControls(Runnable callback) {
        this.onRequestControls = callback;
    }

    void setTapSender(TapSender sender) {
        this.tapSender = sender;
    }

    /** Replaces the host's current hotspot map (main thread only). */
    void setHotspots(List<Hotspot> items) {
        hotspots.clear();
        if (items != null) {
            hotspots.addAll(items);
        }
    }

    void clearHotspots() {
        hotspots.clear();
        downHotspot = null;
    }

    void setFrame(Bitmap bitmap) {
        if (frame == bitmap) {
            return;
        }
        Bitmap old = frame;
        frame = bitmap;
        if (old != null && !old.isRecycled()) {
            old.recycle();
        }
        invalidate();
    }

    void clearFrame() {
        Bitmap old = frame;
        frame = null;
        if (old != null && !old.isRecycled()) {
            old.recycle();
        }
        invalidate();
        scheduleIdleClock();
    }

    void recycleFrame() {
        Bitmap old = frame;
        frame = null;
        if (old != null && !old.isRecycled()) {
            old.recycle();
        }
    }

    void setConnectionState(boolean connected, String title, String subtitle) {
        this.connected = connected;
        this.statusTitle = title == null ? "" : title;
        this.statusSub = subtitle == null ? "" : subtitle;
        invalidate();
    }

    void setTouchEnabled(boolean enabled) {
        this.touchEnabled = enabled;
        if (!enabled) {
            resetTouch();
        }
    }

    @Override
    protected void onAttachedToWindow() {
        super.onAttachedToWindow();
        scheduleIdleClock();
    }

    @Override
    protected void onDetachedFromWindow() {
        handler.removeCallbacks(clockTick);
        clockScheduled = false;
        super.onDetachedFromWindow();
    }

    private void scheduleIdleClock() {
        if (frame == null && !clockScheduled && isAttachedToWindow()) {
            clockScheduled = true;
            handler.postDelayed(clockTick, 1000);
        }
    }

    // ------------------------------------------------------------------- touch
    @Override
    public boolean onTouchEvent(MotionEvent event) {
        if (frame == null) {
            if (event.getActionMasked() == MotionEvent.ACTION_UP && onRequestControls != null) {
                onRequestControls.run();
            }
            return true;
        }
        switch (event.getActionMasked()) {
            case MotionEvent.ACTION_DOWN:
                activePointerId = event.getPointerId(0);
                downX = lastSentX = event.getX(0);
                downY = lastSentY = event.getY(0);
                dragging = false;
                sliderDragging = false;
                lastSliderNx = -1f;
                downHotspot = hotspotAt(downX, downY);
                return true;

            case MotionEvent.ACTION_POINTER_DOWN:
                // Two fingers: stop any gesture and ask for the controls overlay.
                if (dragging) {
                    forward("up", lastSentX, lastSentY);
                }
                activePointerId = MotionEvent.INVALID_POINTER_ID;
                dragging = false;
                sliderDragging = false;
                downHotspot = null;
                if (onRequestControls != null) {
                    onRequestControls.run();
                }
                return true;

            case MotionEvent.ACTION_MOVE: {
                int index = event.findPointerIndex(activePointerId);
                if (index < 0) {
                    return true;
                }
                float x = event.getX(index);
                float y = event.getY(index);
                if (sliderDragging) {
                    sendSliderTap(x, y, false);
                    return true;
                }
                if (downHotspot != null && SLIDER_ID.equals(downHotspot.id)) {
                    if (Math.abs(x - downX) > touchSlop * 0.5f || Math.abs(y - downY) > touchSlop * 0.5f) {
                        sliderDragging = true;
                        sendSliderTap(x, y, true);
                    }
                    return true;
                }
                if (!touchEnabled) {
                    return true;
                }
                if (!dragging) {
                    float dx = x - downX;
                    float dy = y - downY;
                    if (Math.hypot(dx, dy) > touchSlop) {
                        dragging = true;
                        forward("down", downX, downY);
                    } else {
                        return true;
                    }
                }
                if (Math.abs(x - lastSentX) >= 1.2f || Math.abs(y - lastSentY) >= 1.2f) {
                    forward("move", x, y);
                    lastSentX = x;
                    lastSentY = y;
                }
                return true;
            }

            case MotionEvent.ACTION_UP: {
                if (activePointerId == MotionEvent.INVALID_POINTER_ID) {
                    return true;
                }
                int index = event.findPointerIndex(activePointerId);
                float x = index >= 0 ? event.getX(index) : downX;
                float y = index >= 0 ? event.getY(index) : downY;
                if (sliderDragging) {
                    sendSliderTap(x, y, true);
                } else if (dragging) {
                    forward("up", x, y);
                } else if (downHotspot != null) {
                    tapHotspot(downHotspot, x, y);
                } else if (touchEnabled) {
                    forward("tap", downX, downY);
                } else if (onRequestControls != null) {
                    onRequestControls.run();
                }
                resetTouch();
                return true;
            }

            case MotionEvent.ACTION_CANCEL:
                if (dragging) {
                    forward("up", lastSentX, lastSentY);
                }
                resetTouch();
                return true;

            default:
                return true;
        }
    }

    private void resetTouch() {
        activePointerId = MotionEvent.INVALID_POINTER_ID;
        downHotspot = null;
        dragging = false;
        sliderDragging = false;
    }

    private Hotspot hotspotAt(float xPx, float yPx) {
        if (hotspots.isEmpty()) {
            return null;
        }
        int w = getWidth();
        int h = getHeight();
        if (w <= 0 || h <= 0) {
            return null;
        }
        float nx = xPx / w;
        float ny = yPx / h;
        for (int i = hotspots.size() - 1; i >= 0; i--) {
            Hotspot item = hotspots.get(i);
            if (item.contains(nx, ny)) {
                return item;
            }
        }
        return null;
    }

    private void tapHotspot(Hotspot hotspot, float xPx, float yPx) {
        TapSender sender = tapSender;
        if (sender == null) {
            return;
        }
        int w = Math.max(1, getWidth());
        int h = Math.max(1, getHeight());
        float nx = downX / w;
        float ny = downY / h;
        if (SLIDER_ID.equals(hotspot.id)) {
            nx = Math.max(hotspot.x, Math.min(hotspot.x + hotspot.w, xPx / w));
            ny = Math.max(hotspot.y, Math.min(hotspot.y + hotspot.h, yPx / h));
        }
        sender.onHotspotTap(hotspot.id, clamp01(nx), clamp01(ny));
    }

    /** Streams slider positions while dragging (throttled) and always sends the final one. */
    private void sendSliderTap(float xPx, float yPx, boolean force) {
        Hotspot slider = downHotspot;
        TapSender sender = tapSender;
        if (slider == null || sender == null) {
            return;
        }
        int w = Math.max(1, getWidth());
        int h = Math.max(1, getHeight());
        float nx = clamp01(xPx / w);
        nx = Math.max(slider.x, Math.min(slider.x + slider.w, nx));
        float ny = clamp01(yPx / h);
        ny = Math.max(slider.y, Math.min(slider.y + slider.h, ny));
        if (!force && lastSliderNx >= 0f && Math.abs(nx - lastSliderNx) < 0.004f) {
            return;
        }
        lastSliderNx = nx;
        sender.onHotspotTap(slider.id, nx, ny);
    }

    private static float clamp01(float value) {
        return Math.max(0f, Math.min(1f, value));
    }

    private void forward(String action, float x, float y) {
        if (touchForwarder == null) {
            return;
        }
        int w = Math.max(1, getWidth());
        int h = Math.max(1, getHeight());
        float nx = Math.max(0f, Math.min(1f, x / w));
        float ny = Math.max(0f, Math.min(1f, y / h));
        touchForwarder.onTouchForwarded(action, nx, ny);
    }

    // ------------------------------------------------------------------ drawing
    @Override
    protected void onDraw(Canvas canvas) {
        super.onDraw(canvas);
        int w = getWidth();
        int h = getHeight();
        if (w <= 0 || h <= 0) {
            return;
        }
        Bitmap current = frame;
        if (current != null && !current.isRecycled()) {
            dst.set(0, 0, w, h);
            canvas.drawBitmap(current, null, dst, bitmapPaint);
            return;
        }
        drawIdle(canvas, w, h);
    }

    private void drawIdle(Canvas canvas, int w, int h) {
        float u = h / 1080f;

        // Deep gradient backdrop with soft brand glows.
        paint.setStyle(Paint.Style.FILL);
        paint.setShader(new LinearGradient(0, 0, w, h, new int[]{0xFF071120, 0xFF0B1930, 0xFF111B36}, null, Shader.TileMode.CLAMP));
        canvas.drawRect(0, 0, w, h, paint);
        paint.setShader(null);
        drawGlow(canvas, w * 0.10f, h * 0.08f, w * 0.44f, 0x5534CDBD, 0x0020B5A5);
        drawGlow(canvas, w * 0.90f, h * 0.98f, w * 0.42f, 0x557B61F5, 0x006B4DF0);

        // Faint grid.
        paint.setStyle(Paint.Style.STROKE);
        paint.setStrokeWidth(Math.max(1f, 1.6f * u));
        paint.setColor(0x12AFC8FF);
        for (int i = 1; i < 16; i++) {
            float x = w * i / 16f;
            canvas.drawLine(x, 0, x, h, paint);
        }
        for (int j = 1; j < 8; j++) {
            float y = h * j / 8f;
            canvas.drawLine(0, y, w, y, paint);
        }

        // ------------------------------------------------ local clock block
        float left = w * 0.062f;
        paint.setStyle(Paint.Style.FILL);
        paint.setColor(Ui.MINT);
        canvas.drawCircle(left + 9 * u, h * 0.205f, 7 * u, paint);
        drawText(canvas, "LOCAL TIME", left + 32 * u, h * 0.205f + 11 * u, 30 * u, Ui.MUTED, Ui.medium(), 0.16f);

        Date now = new Date();
        String time = new SimpleDateFormat("HH:mm", Locale.getDefault()).format(now);
        String seconds = new SimpleDateFormat("ss", Locale.getDefault()).format(now);
        String date = new SimpleDateFormat("EEEE, d MMMM yyyy", Locale.getDefault()).format(now);
        int hour = Integer.parseInt(new SimpleDateFormat("H", Locale.getDefault()).format(now));

        Typeface clockFace = Typeface.create("sans-serif-black", Typeface.NORMAL);
        float clockSize = 404 * u;
        setText(clockSize, Ui.TEXT, clockFace, 0f);
        float maxClockWidth = w * 0.44f;
        while (paint.measureText(time) > maxClockWidth && clockSize > 180 * u) {
            clockSize -= 12 * u;
            paint.setTextSize(clockSize);
        }
        canvas.drawText(time, left - 8 * u, h * 0.555f, paint);
        float clockRight = left - 8 * u + paint.measureText(time);
        setText(84 * u, Ui.MINT, Ui.bold(), 0f);
        canvas.drawText(seconds, clockRight + 16 * u, h * 0.555f, paint);
        drawText(canvas, "SEC", clockRight + 18 * u, h * 0.555f + 38 * u, 25 * u, Ui.FAINT, Ui.medium(), 0.14f);

        setText(52 * u, 0xFFE7EDF8, Ui.medium(), 0f);
        canvas.drawText(fit(canvas, date, w * 0.47f), left, h * 0.69f, paint);

        String greeting = hour < 12 ? "Good morning" : (hour < 18 ? "Good afternoon" : "Good evening");
        drawText(canvas, greeting + ". Your strip is ready.", left, h * 0.755f, 37 * u, Ui.MUTED, Ui.regular(), 0f);

        // ------------------------------------------------------- status card
        float cx = w * 0.575f;
        float cy = h * 0.185f;
        float cw = w * 0.365f;
        float ch = h * 0.63f;
        rect.set(cx, cy, cx + cw, cy + ch);
        paint.setStyle(Paint.Style.FILL);
        paint.setColor(0xE0101B30);
        canvas.drawRoundRect(rect, 46 * u, 46 * u, paint);
        paint.setStyle(Paint.Style.STROKE);
        paint.setStrokeWidth(Math.max(1.5f, 2.4f * u));
        paint.setColor(0xFF2A3E63);
        canvas.drawRoundRect(rect, 46 * u, 46 * u, paint);
        paint.setStyle(Paint.Style.FILL);

        // Brand mark + gradient wordmark (WinBAR).
        float mx = cx + 48 * u;
        float my = cy + 44 * u;
        float ms = 74 * u;
        BrandMark.draw(canvas, mx, my, ms, paint, rect);

        setText(52 * u, Ui.TEXT, Ui.bold(), 0f);
        float wordX = mx + ms + 22 * u;
        float wordY = cy + 86 * u;
        float wordW = paint.measureText("WinBAR");
        paint.setShader(new LinearGradient(wordX, 0, wordX + wordW, 0,
                new int[]{0xFFF4F7FD, 0xFFF4F7FD, 0xFF2AD0FC, 0xFF5AA0FF, 0xFFA552FB},
                new float[]{0f, 0.42f, 0.46f, 0.74f, 1f}, Shader.TileMode.CLAMP));
        canvas.drawText("WinBAR", wordX, wordY, paint);
        paint.setShader(null);
        drawText(canvas, "ANDROID STRIP DISPLAY", mx + ms + 24 * u, cy + 122 * u, 25 * u, Ui.FAINT, Ui.medium(), 0.15f);

        paint.setColor(0xFF223252);
        canvas.drawRect(cx + 48 * u, cy + 162 * u, cx + cw - 48 * u, cy + 162 * u + Math.max(1.5f, 2 * u), paint);

        // Live status.
        paint.setColor(connected ? Ui.MINT : Ui.AMBER);
        canvas.drawCircle(cx + 62 * u, cy + 226 * u, 11 * u, paint);
        setText(54 * u, Ui.TEXT, Ui.bold(), 0f);
        float titleMax = cw - 124 * u;
        String title = statusTitle;
        while (paint.measureText(title) > titleMax && title.length() > 4) {
            title = title.substring(0, title.length() - 2);
        }
        if (!title.equals(statusTitle)) {
            title = title + "…";
        }
        canvas.drawText(title, cx + 92 * u, cy + 246 * u, paint);

        setText(35 * u, Ui.MUTED, Ui.regular(), 0f);
        List<String> lines = wrap(canvas, statusSub, cw - 100 * u);
        float lineY = cy + 322 * u;
        for (int i = 0; i < Math.min(4, lines.size()); i++) {
            canvas.drawText(lines.get(i), cx + 50 * u, lineY + i * 48 * u, paint);
        }

        // Footer hints inside card.
        float fy = cy + ch - 68 * u;
        paint.setColor(0xFF223252);
        canvas.drawRect(cx + 48 * u, fy, cx + cw - 48 * u, fy + Math.max(1.5f, 2 * u), paint);
        drawText(canvas, "USB  ·  WI-FI  ·  LOCAL ONLY", cx + 50 * u, fy + 42 * u, 25 * u, Ui.FAINT, Ui.medium(), 0.13f);
    }

    private void drawGlow(Canvas canvas, float cx, float cy, float radius, int inner, int outer) {
        paint.setStyle(Paint.Style.FILL);
        paint.setShader(new RadialGradient(cx, cy, radius, inner, outer, Shader.TileMode.CLAMP));
        canvas.drawCircle(cx, cy, radius, paint);
        paint.setShader(null);
    }

    private void setText(float size, int color, Typeface typeface, float letterSpacing) {
        paint.setStyle(Paint.Style.FILL);
        paint.setTextSize(size);
        paint.setColor(color);
        paint.setTypeface(typeface);
        paint.setLetterSpacing(letterSpacing);
        paint.setShader(null);
    }

    private void drawText(Canvas canvas, String text, float x, float y, float size, int color, Typeface typeface, float letterSpacing) {
        setText(size, color, typeface, letterSpacing);
        canvas.drawText(text, x, y, paint);
        paint.setLetterSpacing(0f);
    }

    private String fit(Canvas canvas, String text, float maxWidth) {
        if (paint.measureText(text) <= maxWidth) {
            return text;
        }
        String value = text;
        while (value.length() > 4 && paint.measureText(value + "…") > maxWidth) {
            value = value.substring(0, value.length() - 2);
        }
        return value + "…";
    }

    private List<String> wrap(Canvas canvas, String text, float maxWidth) {
        List<String> lines = new ArrayList<>();
        String[] words = text.split(" ");
        StringBuilder line = new StringBuilder();
        for (String word : words) {
            String candidate = line.length() == 0 ? word : line + " " + word;
            if (paint.measureText(candidate) <= maxWidth || line.length() == 0) {
                line.setLength(0);
                line.append(candidate);
            } else {
                lines.add(line.toString());
                line.setLength(0);
                line.append(word);
            }
        }
        if (line.length() > 0) {
            lines.add(line.toString());
        }
        return lines;
    }
}
