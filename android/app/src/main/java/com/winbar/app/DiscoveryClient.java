package com.winbar.app;

import android.content.Context;
import android.net.wifi.WifiManager;
import android.util.Log;

import org.json.JSONObject;

import java.io.IOException;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.InterfaceAddress;
import java.net.NetworkInterface;
import java.net.SocketTimeoutException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Finds WinBAR hosts on the local Wi-Fi network with a tiny UDP broadcast
 * handshake. The PC answers on UDP 8766; no multicast DNS or internet needed.
 */
final class DiscoveryClient {
    static final int DISCOVERY_PORT = 8766;
    private static final String TAG = "WinBARDiscovery";

    static final class Host {
        final String name;
        final String host;
        final int port;

        Host(String name, String host, int port) {
            this.name = name;
            this.host = host;
            this.port = port;
        }

        String key() {
            return host + ":" + port;
        }

        String label() {
            return name + "  ·  " + host;
        }
    }

    interface Listener {
        void onHostsChanged(List<Host> hosts);
    }

    private final Context appContext;
    private final Listener listener;
    private final Map<String, Host> hosts = new LinkedHashMap<>();
    private volatile boolean running = false;
    private Thread thread;
    private DatagramSocket socket;
    private WifiManager.MulticastLock multicastLock;

    DiscoveryClient(Context context, Listener listener) {
        this.appContext = context.getApplicationContext();
        this.listener = listener;
    }

    boolean isRunning() {
        return running;
    }

    void start() {
        if (running) {
            return;
        }
        running = true;
        try {
            WifiManager wifi = (WifiManager) appContext.getSystemService(Context.WIFI_SERVICE);
            if (wifi != null) {
                multicastLock = wifi.createMulticastLock("winbar-discovery");
                multicastLock.setReferenceCounted(false);
                multicastLock.acquire();
            }
        } catch (Exception e) {
            Log.w(TAG, "Multicast lock unavailable: " + e.getMessage());
        }
        thread = new Thread(this::loop, "winbar-discovery");
        thread.setDaemon(true);
        thread.start();
    }

    void stop() {
        running = false;
        DatagramSocket s = socket;
        if (s != null) {
            s.close();
        }
        if (thread != null) {
            thread.interrupt();
            thread = null;
        }
        if (multicastLock != null) {
            try {
                if (multicastLock.isHeld()) {
                    multicastLock.release();
                }
            } catch (Exception ignored) {
            }
            multicastLock = null;
        }
    }

    /** Forget cached hosts and ask again immediately. */
    void reset() {
        hosts.clear();
    }

    private void loop() {
        DatagramSocket s = null;
        try {
            s = new DatagramSocket();
            s.setBroadcast(true);
            s.setSoTimeout(350);
            socket = s;
            List<InetAddress> targets = broadcastTargets();
            byte[] request = "{\"service\":\"winbar\",\"type\":\"discover\",\"v\":1}".getBytes(StandardCharsets.UTF_8);
            byte[] buffer = new byte[2048];
            long lastSend = 0;
            while (running) {
                long now = System.currentTimeMillis();
                if (now - lastSend >= 1500) {
                    for (InetAddress target : targets) {
                        try {
                            s.send(new DatagramPacket(request, request.length, target, DISCOVERY_PORT));
                        } catch (IOException ignored) {
                        }
                    }
                    lastSend = now;
                }
                try {
                    DatagramPacket packet = new DatagramPacket(buffer, buffer.length);
                    s.receive(packet);
                    handlePacket(packet);
                } catch (SocketTimeoutException ignored) {
                    // send again on the next loop if it is time
                } catch (IOException e) {
                    if (!running) {
                        break;
                    }
                    try {
                        Thread.sleep(350);
                    } catch (InterruptedException ie) {
                        break;
                    }
                }
            }
        } catch (Exception e) {
            if (running) {
                Log.w(TAG, "Discovery stopped: " + e.getMessage());
            }
        } finally {
            if (s != null) {
                s.close();
            }
            if (socket == s) {
                socket = null;
            }
        }
    }

    private List<InetAddress> broadcastTargets() {
        List<InetAddress> result = new ArrayList<>();
        try {
            result.add(InetAddress.getByName("255.255.255.255"));
        } catch (IOException ignored) {
        }
        try {
            for (NetworkInterface nif : Collections.list(NetworkInterface.getNetworkInterfaces())) {
                if (!nif.isUp() || nif.isLoopback()) {
                    continue;
                }
                for (InterfaceAddress address : nif.getInterfaceAddresses()) {
                    InetAddress broadcast = address.getBroadcast();
                    if (broadcast != null && !result.contains(broadcast)) {
                        result.add(broadcast);
                    }
                }
            }
        } catch (Exception e) {
            Log.w(TAG, "Could not list broadcast addresses: " + e.getMessage());
        }
        return result;
    }

    private void handlePacket(DatagramPacket packet) {
        try {
            String text = new String(packet.getData(), packet.getOffset(), packet.getLength(), StandardCharsets.UTF_8);
            JSONObject json = new JSONObject(text);
            if (!"winbar".equals(json.optString("service")) || !"host".equals(json.optString("type"))) {
                return;
            }
            String host = json.optString("host", "").trim();
            int port = json.optInt("port", 8765);
            String name = json.optString("name", "WinBAR PC").trim();
            if (host.isEmpty() || port < 1 || port > 65535) {
                return;
            }
            if ("127.0.0.1".equals(host) || host.startsWith("0.")) {
                return;
            }
            Host found = new Host(name.isEmpty() ? "WinBAR PC" : name, host, port);
            boolean changed = false;
            synchronized (hosts) {
                Host previous = hosts.get(found.key());
                if (previous == null || !previous.name.equals(found.name)) {
                    hosts.put(found.key(), found);
                    changed = true;
                }
            }
            if (changed && listener != null) {
                List<Host> snapshot;
                synchronized (hosts) {
                    snapshot = new ArrayList<>(hosts.values());
                }
                listener.onHostsChanged(snapshot);
            }
        } catch (Exception ignored) {
            // Not a WinBAR discovery packet; ignore it.
        }
    }
}
