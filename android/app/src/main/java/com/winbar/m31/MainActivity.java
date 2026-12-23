package com.winbar.m31;

import android.app.Activity;
import android.content.Context;
import android.content.SharedPreferences;
import android.content.res.Configuration;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Rect;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.util.DisplayMetrics;
import android.util.Log;
import android.view.View;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.WindowManager;
import android.view.inputmethod.InputMethodManager;
import android.widget.FrameLayout;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.IOException;
import java.net.ConnectException;
import java.net.SocketTimeoutException;
import java.net.URLEncoder;
import java.net.UnknownHostException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

/**
 * WinBAR for Galaxy M31 — full-screen landscape display client.
 *
 * Connects to the WinBAR PC host over Wi-Fi (LAN WebSocket + UDP discovery)
 * or USB (adb reverse to 127.0.0.1), then paints incoming JPEG frames edge to
 * edge and optionally forwards touches back to the PC.
 */
public final class MainActivity extends Activity {
    static final String APP_VERSION = "1.0.0";
    private static final String TAG = "WinBAR";
    private static final String PREFS = "winbar";
    private static final int DEFAULT_PORT = 8765;
    private static final int IDLE = 0;
    private static final int CONNECTING = 1;
    private static final int CONNECTED = 2;

    private DisplayView display;
    private SetupOverlay setup;
    private SharedPreferences prefs;
    private DiscoveryClient discovery;
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private ExecutorService decodeExecutor;

    private final AtomicInteger generation = new AtomicInteger(0);
    private final AtomicBoolean decoding = new AtomicBoolean(false);
    private final AtomicReference<FramePacket> pendingFrame = new AtomicReference<>();
    private volatile WsClient ws;
    private volatile boolean destroying;

    private int screenW = 2340;
    private int screenH = 1080;
    // Actual laid-out content size (the view is inset by the display cutout even
    // with LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS, so the drawable area is smaller
    // than the physical panel). Kept as long side x short side, max seen.
    private int contentW;
    private int contentH;
    private boolean waitingForLayout;
    private boolean touchMode;
    private boolean connectingInProgress;
    private String connectedHost = "";
    private int connectedPort = DEFAULT_PORT;
    private String hostAutoFilled;
    private Runnable pendingHide;
    private Runnable pendingReconnect;
    private Runnable pendingIdleClock; // unused placeholder kept out of state machine

    private static final class FramePacket {
        final int generation;
        final byte[] data;

        FramePacket(int generation, byte[] data) {
            this.generation = generation;
            this.data = data;
        }
    }

    // ------------------------------------------------------------------ lifecycle
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        requestWindowFeature(Window.FEATURE_NO_TITLE);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            // Draw edge to edge behind the camera cutout (Infinity-U notch on the
            // M31's left edge in landscape). SHORT_EDGES still inset the window by
            // the notch depth, which squeezed the frame horizontally.
            WindowManager.LayoutParams lp = getWindow().getAttributes();
            lp.layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS;
            getWindow().setAttributes(lp);
        } else if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            WindowManager.LayoutParams lp = getWindow().getAttributes();
            lp.layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES;
            getWindow().setAttributes(lp);
        }
        prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        measureScreen();
        decodeExecutor = Executors.newSingleThreadExecutor(r -> {
            Thread thread = new Thread(r, "winbar-decode");
            thread.setDaemon(true);
            return thread;
        });

        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Ui.INK);
        display = new DisplayView(this);
        root.addView(display, new FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));
        setup = new SetupOverlay(this, new SetupOverlay.Actions() {
            @Override
            public void onConnect() {
                MainActivity.this.onConnectClicked();
            }

            @Override
            public void onUsb() {
                MainActivity.this.onUsbClicked();
            }

            @Override
            public void onScan() {
                MainActivity.this.onScanClicked();
            }

            @Override
            public void onDisconnect() {
                MainActivity.this.disconnectByUser();
            }

            @Override
            public void onHide() {
                if (ws != null) {
                    hideOverlay();
                }
            }

            @Override
            public void onHostPicked(DiscoveryClient.Host host) {
                MainActivity.this.onHostPicked(host);
            }
        });
        root.addView(setup, new FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));
        setContentView(root);

        display.setTouchForwarder(this::sendTouch);
        display.setTapSender(this::sendTap);
        display.setOnRequestControls(this::showOverlay);
        display.addOnLayoutChangeListener((v, left, top, right, bottom, oldLeft, oldTop, oldRight, oldBottom) -> {
            recordContentSize(right - left, bottom - top);
            if (!waitingForLayout) {
                return;
            }
            if (right - left > 0 && bottom - top > 0) {
                waitingForLayout = false;
                beginInitialFlow();
            }
        });
        display.setConnectionState(false, "Waiting for your PC", "Run WinBAR on your computer, then pair from this app.");

        discovery = new DiscoveryClient(this, hosts -> runOnUiThread(() -> onHostsDiscovered(hosts)));

        String host = prefs.getString("host", "");
        int port = prefs.getInt("port", DEFAULT_PORT);
        String pin = prefs.getString("pin", "");
        setup.setHost(host);
        setup.setPort(port);
        setup.setPin(pin);
        setup.setConnected(false, "", "", "");

        // Wait for the first layout pass so the first handshake already reports
        // the real content size (and not the physical panel guess).
        waitingForLayout = true;
        if (savedInstanceState == null) {
            setup.setStatus("Starting…", true, false);
        }
    }

    /** Runs once after the first layout: auto-connect, or show pairing state. */
    private void beginInitialFlow() {
        if (destroying) {
            return;
        }
        String host = prefs.getString("host", "");
        int port = prefs.getInt("port", DEFAULT_PORT);
        String pin = prefs.getString("pin", "");
        boolean auto = prefs.getBoolean("auto_connect", false);
        if (auto && !host.isEmpty() && pin.length() == 4) {
            connect(host, String.valueOf(port), pin, false);
        } else if (!host.isEmpty()) {
            setup.setStatus("Ready for " + host + ". Tap CONNECT to reconnect, or use USB MODE.", false, false);
            startDiscovery();
        } else {
            setup.setStatus("Scanning Wi-Fi for your PC…", true, false);
            startDiscovery();
        }
    }

    private void recordContentSize(int w, int h) {
        if (w <= 0 || h <= 0) {
            return;
        }
        int longSide = Math.max(w, h);
        int shortSide = Math.min(w, h);
        boolean grew = false;
        if (longSide > contentW) {
            contentW = longSide;
            grew = true;
        }
        if (shortSide > contentH) {
            contentH = shortSide;
            grew = true;
        }
        // Keep the reported aspect in sync if the usable area changed (for
        // example a transient inset disappearing after the first layout).
        if (grew && ws != null) {
            ws.sendText(buildHello(isUsbHost(connectedHost) ? "USB" : "Wi-Fi"));
        }
    }

    private int contentWidth() {
        return contentW > 0 ? contentW : screenW;
    }

    private int contentHeight() {
        return contentH > 0 ? contentH : screenH;
    }

    @Override
    protected void onResume() {
        super.onResume();
        hideSystemBars();
        if (!waitingForLayout && ws == null && !connectingInProgress && setup.getVisibility() == View.VISIBLE) {
            startDiscovery();
        }
    }

    @Override
    public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        if (hasFocus) {
            hideSystemBars();
        }
    }

    @Override
    public void onConfigurationChanged(Configuration newConfig) {
        super.onConfigurationChanged(newConfig);
        hideSystemBars();
    }

    @Override
    public void onBackPressed() {
        if (setup.getVisibility() == View.VISIBLE) {
            if (ws != null) {
                hideOverlay();
            } else {
                super.onBackPressed();
            }
        } else {
            showOverlay();
        }
    }

    @Override
    protected void onDestroy() {
        destroying = true;
        generation.incrementAndGet();
        cancelPendingHide();
        cancelPendingReconnect();
        WsClient current = ws;
        ws = null;
        if (current != null) {
            current.close();
        }
        pendingFrame.set(null);
        if (discovery != null) {
            discovery.stop();
        }
        if (decodeExecutor != null) {
            decodeExecutor.shutdownNow();
        }
        if (display != null) {
            display.recycleFrame();
        }
        mainHandler.removeCallbacksAndMessages(null);
        super.onDestroy();
    }

    // ------------------------------------------------------------------ window
    private void measureScreen() {
        int w, h;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            WindowManager wm = (WindowManager) getSystemService(Context.WINDOW_SERVICE);
            Rect bounds = wm.getMaximumWindowMetrics().getBounds();
            w = Math.max(bounds.width(), bounds.height());
            h = Math.min(bounds.width(), bounds.height());
        } else {
            DisplayMetrics dm = getResources().getDisplayMetrics();
            w = Math.max(dm.widthPixels, dm.heightPixels);
            h = Math.min(dm.widthPixels, dm.heightPixels);
        }
        if (w > 0 && h > 0) {
            screenW = w;
            screenH = h;
        }
    }

    private void hideSystemBars() {
        Window window = getWindow();
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            // Note: keep decorFitsSystemWindows at its default so the window
            // still resizes for the soft keyboard (adjustResize) while the
            // status and navigation bars are hidden by the insets controller.
            WindowInsetsController controller = window.getInsetsController();
            if (controller != null) {
                controller.hide(WindowInsets.Type.statusBars() | WindowInsets.Type.navigationBars());
                controller.setSystemBarsBehavior(WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
            }
        } else {
            window.getDecorView().setSystemUiVisibility(
                    View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
                            | View.SYSTEM_UI_FLAG_FULLSCREEN
                            | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                            | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                            | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                            | View.SYSTEM_UI_FLAG_LAYOUT_STABLE);
        }
    }

    // ------------------------------------------------------------------- actions
    private void onConnectClicked() {
        cancelPendingReconnect();
        setup.hideKeyboard();
        connect(setup.getHost(), setup.getPort(), setup.getPin(), false);
    }

    private void onUsbClicked() {
        cancelPendingReconnect();
        hostAutoFilled = null;
        setup.applyHost("127.0.0.1", DEFAULT_PORT);
        String pin = setup.getPin();
        if (pin.matches("\\d{4}")) {
            connect("127.0.0.1", String.valueOf(DEFAULT_PORT), pin, false);
        } else {
            setup.setStatus("USB mode selected. Enter the 4-digit pairing code from the PC app, then tap CONNECT.", false, false);
            setup.focusPin();
        }
    }

    private void onScanClicked() {
        if (ws != null) {
            return;
        }
        cancelPendingReconnect();
        connectingInProgress = false;
        setup.setFoundHosts(Collections.emptyList());
        if (discovery != null) {
            discovery.reset();
            discovery.start();
        }
        setup.setStatus("Scanning Wi-Fi for your PC…", true, false);
    }

    private void onHostPicked(DiscoveryClient.Host host) {
        cancelPendingReconnect();
        hostAutoFilled = null;
        if (setup.getPin().length() == 4) {
            connect(host.host, String.valueOf(host.port), setup.getPin(), false);
        } else {
            setup.setStatus("Selected " + host.name + ". Enter the 4-digit pairing code, then tap CONNECT.", false, false);
            setup.focusPin();
        }
    }

    private void disconnectByUser() {
        generation.incrementAndGet();
        connectingInProgress = false;
        cancelPendingHide();
        cancelPendingReconnect();
        WsClient current = ws;
        ws = null;
        if (current != null) {
            current.close();
        }
        pendingFrame.set(null);
        touchMode = false;
        display.setTouchEnabled(false);
        display.clearHotspots();
        display.clearFrame();
        display.setConnectionState(false, "Waiting for your PC", "Run WinBAR on your computer, then pair from this app.");
        prefs.edit().putBoolean("auto_connect", false).apply();
        setup.animate().cancel();
        setup.setAlpha(1f);
        setup.setVisibility(View.VISIBLE);
        setup.setConnected(false, "", "", "");
        setup.setConnecting(false);
        setup.setStatus("Disconnected. Tap CONNECT to reconnect, or use USB MODE.", false, false);
        startDiscovery();
    }

    // ---------------------------------------------------------------- connecting
    /**
     * @return true when a connection attempt was started, false for validation errors.
     */
    private boolean connect(String rawHost, String rawPort, String rawPin, boolean isReconnect) {
        cancelPendingReconnect();
        cancelPendingHide();

        String[] parsed = parseHost(rawHost);
        String host = parsed[0] == null ? "" : parsed[0].trim();
        String portStr = parsed[1] != null ? parsed[1] : (rawPort == null ? "" : rawPort.trim());
        String pin = rawPin == null ? "" : rawPin.trim();

        if (host.isEmpty() || !host.matches("[A-Za-z0-9._-]+")) {
            return validationError("Enter the PC's address, like 192.168.1.24");
        }
        int port;
        if (portStr.isEmpty()) {
            port = DEFAULT_PORT;
        } else {
            try {
                port = Integer.parseInt(portStr);
            } catch (NumberFormatException e) {
                return validationError("Port must be a number between 1 and 65535.");
            }
            if (port < 1 || port > 65535) {
                return validationError("Port must be a number between 1 and 65535.");
            }
        }
        if (!pin.matches("\\d{4}")) {
            return validationError("The pairing code is the 4-digit number shown in the PC app.");
        }
        if (host.equals("127.0.0.1") || host.equalsIgnoreCase("localhost")) {
            host = "127.0.0.1";
        }

        setup.setHost(host);
        setup.setPort(port);
        hostAutoFilled = null;

        final int gen = generation.incrementAndGet();
        WsClient old = ws;
        ws = null;
        if (old != null) {
            old.close();
        }
        pendingFrame.set(null);
        connectingInProgress = true;
        touchMode = false;
        display.setTouchEnabled(false);
        display.clearHotspots();

        setup.setConnected(false, "", "", "");
        setup.setConnecting(true);
        setup.setStatus((isReconnect ? "Reconnecting to " : "Connecting to ") + host + ":" + port + "…", true, false);
        if (isReconnect) {
            display.setConnectionState(false, "Reconnecting…", "Trying to reach " + host + ":" + port);
        }

        final String connectHost = host;
        final int connectPort = port;
        final String connectPin = pin;
        Thread thread = new Thread(() -> {
            String query = "/ws?pin=" + encode(connectPin)
                    + "&name=" + encode(friendlyDeviceName())
                    + "&w=" + contentWidth()
                    + "&h=" + contentHeight()
                    + "&app=" + encode(APP_VERSION);
            WsClient client = new WsClient(connectHost, connectPort, query, new WsListener(gen, connectHost, connectPort, connectPin));
            try {
                client.connect(4500);
            } catch (WsClient.HttpStatusException e) {
                String message = e.status == 403
                        ? "Wrong pairing code. Check the 4-digit code shown in the PC app."
                        : "The PC refused the connection (HTTP " + e.status + ").";
                mainHandler.post(() -> onConnectFailed(gen, message, isReconnect));
            } catch (Exception e) {
                String message = describeConnectError(e, connectHost, connectPort);
                mainHandler.post(() -> onConnectFailed(gen, message, isReconnect));
            }
        }, "winbar-connect");
        thread.setDaemon(true);
        thread.start();
        return true;
    }

    private boolean validationError(String message) {
        setup.hideKeyboard();
        setup.setStatus(message, false, true);
        return false;
    }

    private void onConnectFailed(int gen, String message, boolean isReconnect) {
        if (destroying || gen != generation.get() || ws != null) {
            return;
        }
        connectingInProgress = false;
        setup.hideKeyboard();
        setup.setConnecting(false);
        setup.setStatus(message, false, true);
        if (isReconnect) {
            display.setConnectionState(false, "Reconnecting…", "Waiting for your PC to come back.");
            scheduleReconnect();
        } else {
            if (discovery != null && !discovery.isRunning()) {
                startDiscovery();
            }
        }
    }

    private static String describeConnectError(Exception e, String host, int port) {
        if (e instanceof ConnectException) {
            return "Could not reach " + host + ":" + port + ". For USB, press Link over USB in the PC app first. For Wi-Fi, check the address and network.";
        }
        if (e instanceof SocketTimeoutException) {
            return "Timed out reaching " + host + ":" + port + ". Check that WinBAR is running on the PC and the phone is on the same Wi-Fi.";
        }
        if (e instanceof UnknownHostException) {
            return "Unknown host \"" + host + "\". Enter the numeric address shown in the PC app.";
        }
        if (e instanceof IOException) {
            String detail = e.getMessage();
            return "Connection failed" + (detail == null || detail.isEmpty() ? "." : ": " + detail);
        }
        return "Connection failed: " + e.getClass().getSimpleName();
    }

    private void handleOpen(int gen, WsClient client, String host, int port, String pin) {
        if (destroying || gen != generation.get()) {
            client.close();
            return;
        }
        ws = client;
        connectingInProgress = false;
        connectedHost = host;
        connectedPort = port;
        stopDiscovery();

        prefs.edit()
                .putString("host", host)
                .putInt("port", port)
                .putString("pin", pin)
                .putBoolean("auto_connect", true)
                .apply();

        boolean usb = isUsbHost(host);
        String via = usb ? "USB" : "Wi-Fi";
        String label = usb ? "your PC over USB" : host + ":" + port;
        display.clearFrame();
        display.setConnectionState(true, "Connected to " + (usb ? "your PC" : host), "Waiting for the first frame from WinBAR…");
        setup.setConnecting(false);
        setup.setConnected(
                true,
                "Connected to " + label,
                "Live over " + via + "  ·  " + contentWidth() + " × " + contentHeight() + " landscape",
                "Scene and video are controlled from the PC app, including touch passthrough. Press Back or use DISCONNECT to leave the stream.");
        client.sendText(buildHello(via));

        final int openGen = gen;
        pendingHide = () -> {
            pendingHide = null;
            if (!destroying && generation.get() == openGen && ws == client) {
                hideOverlay();
            }
        };
        mainHandler.postDelayed(pendingHide, 1100);
    }

    private String buildHello(String via) {
        try {
            JSONObject hello = new JSONObject();
            hello.put("type", "hello");
            hello.put("device", friendlyDeviceName());
            hello.put("model", Build.MODEL == null ? "" : Build.MODEL);
            hello.put("manufacturer", Build.MANUFACTURER == null ? "" : Build.MANUFACTURER);
            hello.put("android", Build.VERSION.RELEASE == null ? "" : Build.VERSION.RELEASE);
            hello.put("w", contentWidth());
            hello.put("h", contentHeight());
            hello.put("link", via.toLowerCase(Locale.US));
            hello.put("app", APP_VERSION);
            return hello.toString();
        } catch (Exception e) {
            return "{\"type\":\"hello\",\"device\":\"" + friendlyDeviceName() + "\"}";
        }
    }

    // ------------------------------------------------------------ socket events
    private final class WsListener implements WsClient.Listener {
        private final int gen;
        private final String host;
        private final int port;
        private final String pin;

        WsListener(int gen, String host, int port, String pin) {
            this.gen = gen;
            this.host = host;
            this.port = port;
            this.pin = pin;
        }

        @Override
        public void onOpen(WsClient client) {
            mainHandler.post(() -> handleOpen(gen, client, host, port, pin));
        }

        @Override
        public void onText(WsClient client, String text) {
            mainHandler.post(() -> {
                if (gen == generation.get() && (ws == null || ws == client)) {
                    handleControl(text);
                }
            });
        }

        @Override
        public void onBinary(WsClient client, byte[] data) {
            if (gen == generation.get() && (ws == null || ws == client)) {
                enqueueFrame(gen, data);
            }
        }

        @Override
        public void onClosed(WsClient client, String reason, boolean error, int httpStatus) {
            mainHandler.post(() -> handleClosed(gen, client, reason, error));
        }
    }

    private void handleControl(String text) {
        try {
            JSONObject message = new JSONObject(text);
            String type = message.optString("type");
            if ("touch_mode".equals(type)) {
                boolean enabled = message.optBoolean("enabled", false);
                boolean changed = enabled != touchMode;
                touchMode = enabled;
                display.setTouchEnabled(enabled);
                if (enabled && changed) {
                    Toast.makeText(this, "Touch passthrough is on. Two-finger tap or Back for controls.", Toast.LENGTH_SHORT).show();
                }
            } else if ("hotspots".equals(type)) {
                display.setHotspots(parseHotspots(message.optJSONArray("items")));
            }
        } catch (Exception ignored) {
            // Unknown or malformed control messages are ignored.
        }
    }

    private static List<DisplayView.Hotspot> parseHotspots(JSONArray items) {
        List<DisplayView.Hotspot> spots = new ArrayList<>();
        if (items == null) {
            return spots;
        }
        for (int i = 0; i < items.length(); i++) {
            JSONObject item = items.optJSONObject(i);
            if (item == null) {
                continue;
            }
            String id = item.optString("id", "");
            if (id.isEmpty() || id.length() > 40) {
                continue;
            }
            double x = item.optDouble("x", Double.NaN);
            double y = item.optDouble("y", Double.NaN);
            double w = item.optDouble("w", Double.NaN);
            double h = item.optDouble("h", Double.NaN);
            if (Double.isNaN(x) || Double.isNaN(y) || Double.isNaN(w) || Double.isNaN(h)) {
                continue;
            }
            if (w <= 0.0 || h <= 0.0) {
                continue;
            }
            spots.add(new DisplayView.Hotspot(
                    id,
                    clamp01((float) x),
                    clamp01((float) y),
                    (float) Math.max(0.0, Math.min(1.0 - Math.max(0.0, Math.min(1.0, x)), w)),
                    (float) Math.max(0.0, Math.min(1.0 - Math.max(0.0, Math.min(1.0, y)), h))));
        }
        return spots;
    }

    private static float clamp01(float value) {
        return Math.max(0f, Math.min(1f, value));
    }

    private void handleClosed(int gen, WsClient client, String reason, boolean error) {
        if (destroying || gen != generation.get() || client != ws) {
            return;
        }
        Log.i(TAG, "Connection closed: " + reason + " (error=" + error + ")");
        ws = null;
        connectingInProgress = false;
        pendingFrame.set(null);
        touchMode = false;
        display.setTouchEnabled(false);
        display.clearHotspots();
        display.clearFrame();
        cancelPendingHide();
        stopDiscovery();

        setup.setConnecting(false);
        setup.setConnected(false, "", "", "");
        setup.animate().cancel();
        setup.setAlpha(1f);
        setup.setVisibility(View.VISIBLE);
        setup.setStatus("Connection lost - reconnecting…", true, false);
        display.setConnectionState(false, "Reconnecting…", "Waiting for " + connectedHostLabel() + " to come back.");

        scheduleReconnect();
    }

    private void scheduleReconnect() {
        cancelPendingReconnect();
        pendingReconnect = () -> {
            pendingReconnect = null;
            if (destroying || ws != null) {
                return;
            }
            String host = prefs.getString("host", "");
            int port = prefs.getInt("port", DEFAULT_PORT);
            String pin = prefs.getString("pin", "");
            if (!host.isEmpty() && pin.length() == 4) {
                connect(host, String.valueOf(port), pin, true);
            }
        };
        mainHandler.postDelayed(pendingReconnect, 1900);
    }

    private void cancelPendingReconnect() {
        if (pendingReconnect != null) {
            mainHandler.removeCallbacks(pendingReconnect);
            pendingReconnect = null;
        }
    }

    private void cancelPendingHide() {
        if (pendingHide != null) {
            mainHandler.removeCallbacks(pendingHide);
            pendingHide = null;
        }
    }

    // ---------------------------------------------------------------- frame path
    private void enqueueFrame(int gen, byte[] data) {
        pendingFrame.set(new FramePacket(gen, data));
        scheduleDecode();
    }

    private void scheduleDecode() {
        if (destroying || decodeExecutor == null) {
            return;
        }
        if (decoding.compareAndSet(false, true)) {
            try {
                decodeExecutor.execute(this::decodeLoop);
            } catch (RejectedExecutionException e) {
                decoding.set(false);
            }
        }
    }

    private void decodeLoop() {
        try {
            while (!destroying) {
                FramePacket packet = pendingFrame.getAndSet(null);
                if (packet == null) {
                    break;
                }
                if (packet.generation != generation.get()) {
                    continue;
                }
                Bitmap decoded = null;
                try {
                    BitmapFactory.Options options = new BitmapFactory.Options();
                    options.inPreferredConfig = Bitmap.Config.ARGB_8888;
                    decoded = BitmapFactory.decodeByteArray(packet.data, 0, packet.data.length, options);
                } catch (OutOfMemoryError | RuntimeException e) {
                    Log.w(TAG, "Frame decode failed: " + e.getMessage());
                }
                if (decoded == null) {
                    continue;
                }
                final Bitmap frame = decoded;
                final int frameGen = packet.generation;
                mainHandler.post(() -> {
                    if (destroying || frameGen != generation.get() || ws == null) {
                        frame.recycle();
                        return;
                    }
                    display.setFrame(frame);
                });
            }
        } finally {
            decoding.set(false);
            if (pendingFrame.get() != null && !destroying) {
                scheduleDecode();
            }
        }
    }

    // ---------------------------------------------------------------- touch path
    private void sendTouch(String action, float nx, float ny) {
        WsClient client = ws;
        if (client == null) {
            return;
        }
        String message = String.format(Locale.US, "{\"type\":\"touch\",\"action\":\"%s\",\"x\":%.4f,\"y\":%.4f}", action, nx, ny);
        client.sendText(message);
    }

    private void sendTap(String id, float nx, float ny) {
        WsClient client = ws;
        if (client == null || id == null || id.isEmpty()) {
            return;
        }
        String message = String.format(
                Locale.US,
                "{\"type\":\"tap\",\"id\":\"%s\",\"x\":%.4f,\"y\":%.4f}",
                escapeJson(id),
                Math.max(0f, Math.min(1f, nx)),
                Math.max(0f, Math.min(1f, ny)));
        client.sendText(message);
    }

    private static String escapeJson(String value) {
        StringBuilder out = new StringBuilder(value.length() + 8);
        for (int i = 0; i < value.length(); i++) {
            char c = value.charAt(i);
            if (c == '"' || c == '\\') {
                out.append('\\').append(c);
            } else if (c >= 0x20) {
                out.append(c);
            }
        }
        return out.toString();
    }

    // ----------------------------------------------------------------- overlay UI
    private void showOverlay() {
        if (destroying) {
            return;
        }
        cancelPendingHide();
        setup.animate().cancel();
        setup.setAlpha(0f);
        setup.setVisibility(View.VISIBLE);
        setup.animate().alpha(1f).setDuration(160).start();
        WsClient client = ws;
        if (client != null) {
            boolean usb = isUsbHost(connectedHost);
            String via = usb ? "USB" : "Wi-Fi";
            String label = usb ? "your PC over USB" : connectedHost + ":" + connectedPort;
            setup.setConnected(
                    true,
                    "Connected to " + label,
                    "Live over " + via + "  ·  " + contentWidth() + " × " + contentHeight() + " landscape",
                    "Scene and video are controlled from the PC app, including touch passthrough. Press Back or use DISCONNECT to leave the stream.");
        } else {
            setup.setConnected(false, "", "", "");
            if (!connectingInProgress) {
                startDiscovery();
            }
        }
    }

    private void hideOverlay() {
        if (destroying) {
            return;
        }
        cancelPendingHide();
        setup.hideKeyboard();
        stopDiscovery();
        setup.animate().cancel();
        setup.animate().alpha(0f).setDuration(150).withEndAction(() -> {
            if (!destroying && ws != null) {
                setup.setVisibility(View.GONE);
            }
            setup.setAlpha(1f);
        }).start();
    }

    // ----------------------------------------------------------------- discovery
    private void startDiscovery() {
        if (discovery != null && ws == null && !discovery.isRunning()) {
            discovery.start();
        }
    }

    private void stopDiscovery() {
        if (discovery != null) {
            discovery.stop();
        }
    }

    private void onHostsDiscovered(List<DiscoveryClient.Host> hosts) {
        if (destroying) {
            return;
        }
        setup.setFoundHosts(hosts);
        if (hosts == null || hosts.isEmpty() || ws != null || connectingInProgress || setup.isConnectedMode()) {
            return;
        }
        String currentHost = setup.getHost();
        DiscoveryClient.Host first = hosts.get(0);
        if (currentHost.isEmpty() || currentHost.equals(hostAutoFilled)) {
            setup.applyHost(first.host, first.port);
            hostAutoFilled = first.host;
            setup.setStatus(first.name + " found. Enter the 4-digit pairing code shown in the PC app.", false, false);
        }
    }

    // -------------------------------------------------------------------- helpers
    private static boolean isUsbHost(String host) {
        return "127.0.0.1".equals(host) || "localhost".equalsIgnoreCase(host);
    }

    private String connectedHostLabel() {
        if (connectedHost == null || connectedHost.isEmpty()) {
            return "your PC";
        }
        return isUsbHost(connectedHost) ? "your PC" : connectedHost;
    }

    private static String friendlyDeviceName() {
        String model = Build.MODEL == null ? "Android phone" : Build.MODEL.trim();
        if (model.toUpperCase(Locale.US).contains("M315")) {
            return "Galaxy M31";
        }
        return model.isEmpty() ? "Android phone" : model;
    }

    private static String encode(String value) {
        try {
            return URLEncoder.encode(value == null ? "" : value, StandardCharsets.UTF_8.name());
        } catch (Exception e) {
            return value == null ? "" : value;
        }
    }

    /** Accepts "host", "host:port", "ws://host:port/ws?..." and returns {host, embeddedPortOrNull}. */
    private static String[] parseHost(String raw) {
        String value = raw == null ? "" : raw.trim();
        int scheme = value.indexOf("://");
        if (scheme >= 0) {
            value = value.substring(scheme + 3);
        }
        int slash = value.indexOf('/');
        if (slash >= 0) {
            value = value.substring(0, slash);
        }
        int query = value.indexOf('?');
        if (query >= 0) {
            value = value.substring(0, query);
        }
        String embeddedPort = null;
        int colon = value.indexOf(':');
        if (colon >= 0) {
            if (value.indexOf(':', colon + 1) >= 0) {
                return new String[]{value, null}; // IPv6 is not supported; validation will reject ':'
            }
            embeddedPort = value.substring(colon + 1).trim();
            value = value.substring(0, colon);
        }
        return new String[]{value.trim(), embeddedPort};
    }
}
