package com.winbar.app;

import java.io.BufferedInputStream;
import java.io.BufferedOutputStream;
import java.io.ByteArrayOutputStream;
import java.io.EOFException;
import java.io.IOException;
import java.io.InputStream;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.net.SocketException;
import java.net.SocketTimeoutException;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import java.util.Random;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * Minimal RFC 6455 WebSocket client over a plain TCP socket.
 *
 * WinBAR streams JPEG frames as binary messages and control JSON as text
 * messages over ws:// on the local network or through `adb reverse`. Plain
 * ws:// is intentional: traffic stays on the LAN or the USB-tethered loopback
 * link, protected by the pairing code. Avoiding third-party libraries keeps the
 * APK tiny and the build offline-friendly.
 *
 * Reading happens on the thread that calls {@link #connect(int)}; writing
 * happens on a dedicated writer thread so callers on the UI thread (touch
 * events, hello, close) never touch the network directly.
 */
final class WsClient {
    interface Listener {
        void onOpen(WsClient client);

        void onText(WsClient client, String text);

        void onBinary(WsClient client, byte[] data);

        void onClosed(WsClient client, String reason, boolean error, int httpStatus);
    }

    static final class HttpStatusException extends IOException {
        final int status;

        HttpStatusException(int status, String statusLine) {
            super("HTTP " + status + ": " + statusLine);
            this.status = status;
        }
    }

    private static final class Outgoing {
        final int opcode;
        final byte[] payload;

        Outgoing(int opcode, byte[] payload) {
            this.opcode = opcode;
            this.payload = payload;
        }
    }

    private static final int MAX_MESSAGE = 16 * 1024 * 1024;
    private static final int OP_CONT = 0x0;
    private static final int OP_TEXT = 0x1;
    private static final int OP_BINARY = 0x2;
    private static final int OP_CLOSE = 0x8;
    private static final int OP_PING = 0x9;
    private static final int OP_PONG = 0xA;

    private final String host;
    private final int port;
    private final String pathAndQuery;
    private final Listener listener;
    private final Object writeLock = new Object();
    private final AtomicBoolean closed = new AtomicBoolean(false);
    private final AtomicBoolean closeNotified = new AtomicBoolean(false);
    private final Random maskRandom = new Random();
    private final LinkedBlockingQueue<Outgoing> outgoing = new LinkedBlockingQueue<>();
    private volatile Socket socket;
    private volatile BufferedInputStream in;
    private volatile BufferedOutputStream out;
    private volatile int httpStatus = 0;
    private Thread writerThread;
    private Thread readerThread;

    WsClient(String host, int port, String pathAndQuery, Listener listener) {
        this.host = host;
        this.port = port;
        this.pathAndQuery = pathAndQuery;
        this.listener = listener;
    }

    /**
     * Connects, performs the WebSocket upgrade and then keeps reading frames on
     * the calling thread until the connection closes. Blocking; call it from a
     * worker thread. {@link Listener#onOpen(WsClient)} fires once the handshake
     * succeeds, before this method starts delivering messages.
     */
    void connect(int timeoutMs) throws IOException {
        Socket s = new Socket();
        try {
            s.connect(new InetSocketAddress(host, port), timeoutMs);
            s.setSoTimeout(45000);
            s.setTcpNoDelay(true);
            socket = s;
            in = new BufferedInputStream(s.getInputStream(), 64 * 1024);
            out = new BufferedOutputStream(s.getOutputStream(), 16 * 1024);

            String key = generateKey();
            String request = "GET " + pathAndQuery + " HTTP/1.1\r\n"
                    + "Host: " + host + ":" + port + "\r\n"
                    + "Upgrade: websocket\r\n"
                    + "Connection: Upgrade\r\n"
                    + "Sec-WebSocket-Key: " + key + "\r\n"
                    + "Sec-WebSocket-Version: 13\r\n"
                    + "User-Agent: WinBAR-Android/" + MainActivity.APP_VERSION + "\r\n"
                    + "\r\n";
            out.write(request.getBytes(StandardCharsets.US_ASCII));
            out.flush();

            String statusLine = readHttpLine();
            if (statusLine == null || statusLine.isEmpty()) {
                throw new IOException("Empty handshake response");
            }
            String[] parts = statusLine.split(" ", 3);
            if (parts.length >= 2) {
                try {
                    httpStatus = Integer.parseInt(parts[1].trim());
                } catch (NumberFormatException ignored) {
                    httpStatus = 0;
                }
            }
            // Drain response headers; the BufferedInputStream keeps any frame bytes that follow.
            for (int i = 0; i < 128; i++) {
                String line = readHttpLine();
                if (line == null || line.isEmpty()) {
                    break;
                }
            }
            if (httpStatus != 101) {
                s.close();
                socket = null;
                throw new HttpStatusException(httpStatus, statusLine);
            }
        } catch (IOException e) {
            try {
                s.close();
            } catch (IOException ignored) {
            }
            if (socket == s) {
                socket = null;
            }
            throw e;
        }

        writerThread = new Thread(this::writeLoop, "winbar-ws-writer");
        writerThread.setDaemon(true);
        writerThread.start();

        if (listener != null) {
            listener.onOpen(this);
        }
        readLoop();
        // The read loop ended for any reason; make sure the writer stops too.
        wakeWriter();
    }

    boolean isOpen() {
        return !closed.get() && socket != null && !socket.isClosed();
    }

    /**
     * Queues a text frame for the writer thread. Safe to call from any thread,
     * including the UI thread. Returns false if the link is already closed.
     */
    boolean sendText(String text) {
        if (closed.get() || socket == null) {
            return false;
        }
        outgoing.offer(new Outgoing(OP_TEXT, text.getBytes(StandardCharsets.UTF_8)));
        return true;
    }

    /** Closes the connection; safe to call from any thread. Never blocks on I/O. */
    void close() {
        if (!closed.compareAndSet(false, true)) {
            return;
        }
        // Best effort: if the writer gets to it first, a polite close frame goes out.
        outgoing.offer(new Outgoing(OP_CLOSE, new byte[]{(byte) 0x03, (byte) 0xE8}));
        closeSocketQuietly();
        wakeWriter();
        notifyClosed("Closed", false);
    }

    private void wakeWriter() {
        Thread writer = writerThread;
        if (writer != null) {
            // Unblock outgoing.take() without interrupting a write in progress.
            try {
                outgoing.offer(new Outgoing(-1, null));
            } catch (Exception ignored) {
            }
        }
    }

    private void closeSocketQuietly() {
        Socket s = socket;
        if (s != null) {
            try {
                s.close();
            } catch (IOException ignored) {
            }
        }
    }

    private void finishClose(String reason, boolean error) {
        boolean first = closed.compareAndSet(false, true);
        closeSocketQuietly();
        wakeWriter();
        notifyClosed(reason, error && first);
    }

    private void notifyClosed(String reason, boolean error) {
        if (closeNotified.compareAndSet(false, true) && listener != null) {
            listener.onClosed(this, reason, error, httpStatus);
        }
    }

    // ------------------------------------------------------------------ writing
    private void writeLoop() {
        try {
            while (!closed.get()) {
                Outgoing frame = outgoing.take();
                if (frame.opcode == -1) {
                    break;
                }
                if (socket == null || socket.isClosed()) {
                    break;
                }
                writeFrameDirect(frame.opcode, frame.payload);
                if (frame.opcode == OP_CLOSE) {
                    break;
                }
            }
        } catch (InterruptedException e) {
            // Closing.
        } catch (IOException e) {
            finishClose("Send failed", true);
        }
    }

    private void writeFrameDirect(int opcode, byte[] payload) throws IOException {
        BufferedOutputStream output = out;
        if (output == null || socket == null || socket.isClosed()) {
            throw new SocketException("WebSocket is not connected");
        }
        synchronized (writeLock) {
            if (closed.get() && opcode != OP_CLOSE && opcode != OP_PONG) {
                throw new SocketException("WebSocket is closed");
            }
            int length = payload.length;
            int headerLength = 2 + (length < 126 ? 0 : (length <= 0xFFFF ? 2 : 8)) + 4;
            byte[] header = new byte[headerLength];
            header[0] = (byte) (0x80 | opcode);
            int pos = 2;
            if (length < 126) {
                header[1] = (byte) (0x80 | length);
            } else if (length <= 0xFFFF) {
                header[1] = (byte) (0x80 | 126);
                header[pos++] = (byte) (length >> 8);
                header[pos++] = (byte) length;
            } else {
                header[1] = (byte) (0x80 | 127);
                long longLength = length;
                for (int i = 7; i >= 0; i--) {
                    header[pos++] = (byte) (longLength >>> (8 * i));
                }
            }
            int mask = maskRandom.nextInt();
            if (mask == 0) {
                mask = 0x5A17C3E1;
            }
            header[pos] = (byte) (mask >>> 24);
            header[pos + 1] = (byte) (mask >>> 16);
            header[pos + 2] = (byte) (mask >>> 8);
            header[pos + 3] = (byte) mask;
            output.write(header);
            // Mask in chunks to avoid allocating a second full copy of large frames.
            byte[] chunk = new byte[Math.min(payload.length, 8192)];
            int offset = 0;
            while (offset < payload.length) {
                int count = Math.min(chunk.length, payload.length - offset);
                for (int i = 0; i < count; i++) {
                    chunk[i] = (byte) (payload[offset + i] ^ header[pos + ((offset + i) & 3)]);
                }
                output.write(chunk, 0, count);
                offset += count;
            }
            output.flush();
        }
    }

    // ------------------------------------------------------------------ reading
    private void readLoop() {
        int fragmentOpcode = 0;
        ByteArrayOutputStream fragments = new ByteArrayOutputStream();
        try {
            while (!closed.get()) {
                int b0 = in.read();
                if (b0 < 0) {
                    break;
                }
                int b1 = readByte();
                boolean fin = (b0 & 0x80) != 0;
                int opcode = b0 & 0x0F;
                boolean masked = (b1 & 0x80) != 0;
                long length = b1 & 0x7F;
                if (length == 126) {
                    length = ((long) readByte() << 8) | readByte();
                } else if (length == 127) {
                    length = 0;
                    for (int i = 0; i < 8; i++) {
                        length = (length << 8) | readByte();
                    }
                }
                if (length < 0 || length > MAX_MESSAGE) {
                    throw new IOException("WebSocket frame too large");
                }
                byte[] mask = null;
                if (masked) {
                    mask = new byte[4];
                    readFully(mask, 0, 4);
                }
                byte[] payload = new byte[(int) length];
                readFully(payload, 0, payload.length);
                if (mask != null) {
                    for (int i = 0; i < payload.length; i++) {
                        payload[i] ^= mask[i & 3];
                    }
                }

                if (opcode == OP_CLOSE) {
                    int code = payload.length >= 2 ? ((payload[0] & 0xFF) << 8) | (payload[1] & 0xFF) : 1000;
                    String reason = payload.length > 2 ? new String(payload, 2, payload.length - 2, StandardCharsets.UTF_8) : "";
                    if (!closed.get()) {
                        try {
                            writeFrameDirect(OP_CLOSE, new byte[]{(byte) (code >> 8), (byte) code});
                        } catch (IOException ignored) {
                        }
                    }
                    finishClose("PC closed the stream (" + code + ")" + (reason.isEmpty() ? "" : ": " + reason), false);
                    return;
                } else if (opcode == OP_PING) {
                    try {
                        writeFrameDirect(OP_PONG, payload);
                    } catch (IOException ignored) {
                    }
                } else if (opcode == OP_PONG) {
                    // keep-alive reply; nothing to do
                } else if (opcode == OP_TEXT || opcode == OP_BINARY) {
                    if (fin) {
                        deliver(opcode, payload);
                    } else {
                        fragmentOpcode = opcode;
                        fragments.reset();
                        fragments.write(payload);
                    }
                } else if (opcode == OP_CONT) {
                    if (fragmentOpcode == 0) {
                        continue;
                    }
                    if (fragments.size() + payload.length > MAX_MESSAGE) {
                        throw new IOException("WebSocket message too large");
                    }
                    fragments.write(payload);
                    if (fin) {
                        byte[] whole = fragments.toByteArray();
                        int type = fragmentOpcode;
                        fragmentOpcode = 0;
                        fragments.reset();
                        deliver(type, whole);
                    }
                }
            }
            finishClose("PC closed the connection", false);
        } catch (SocketTimeoutException e) {
            finishClose("Connection timed out", !closed.get());
        } catch (IOException e) {
            if (!closed.get()) {
                String detail = e.getMessage();
                finishClose(detail == null || detail.isEmpty() ? "Connection lost" : detail, true);
            }
        }
    }

    private void deliver(int opcode, byte[] payload) {
        if (closed.get() || listener == null) {
            return;
        }
        if (opcode == OP_TEXT) {
            listener.onText(this, new String(payload, StandardCharsets.UTF_8));
        } else if (opcode == OP_BINARY) {
            listener.onBinary(this, payload);
        }
    }

    private int readByte() throws IOException {
        int value = in.read();
        if (value < 0) {
            throw new EOFException("Connection closed");
        }
        return value;
    }

    private void readFully(byte[] buffer, int offset, int length) throws IOException {
        int read = 0;
        while (read < length) {
            int count = in.read(buffer, offset + read, length - read);
            if (count < 0) {
                throw new EOFException("Connection closed");
            }
            read += count;
        }
    }

    private String readHttpLine() throws IOException {
        ByteArrayOutputStream buffer = new ByteArrayOutputStream();
        while (true) {
            int b = in.read();
            if (b < 0) {
                return buffer.size() == 0 ? null : new String(buffer.toByteArray(), StandardCharsets.US_ASCII);
            }
            if (b == '\n') {
                break;
            }
            if (b != '\r') {
                buffer.write(b);
            }
            if (buffer.size() > 8192) {
                throw new IOException("Handshake response too large");
            }
        }
        return new String(buffer.toByteArray(), StandardCharsets.US_ASCII);
    }

    private static String generateKey() {
        byte[] nonce = new byte[16];
        new SecureRandom().nextBytes(nonce);
        return android.util.Base64.encodeToString(nonce, android.util.Base64.NO_WRAP);
    }
}
