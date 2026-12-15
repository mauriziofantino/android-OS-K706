package org.roco.k706;

import java.io.IOException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

/** Pure Java service-side link. No Android, board, JNI or serial implementation dependency. */
public final class QfChannel {
    public interface Transport {
        void write(byte[] packet) throws IOException;
        int read(byte[] destination) throws IOException;
        void reset() throws IOException;
    }

    public enum Power { BOOT_COMPLETE, SLEEP, WAKE }
    private final Transport serial;
    private final Decoder input = new Decoder(false);

    public QfChannel(Transport endpoint) {
        serial = endpoint;
    }

    public void sendPower(Power state) throws IOException {
        int arg;
        switch (state) {
            case BOOT_COMPLETE: arg = 0; break;
            case SLEEP: arg = 1; break;
            case WAKE: arg = 2; break;
            default: throw new IllegalArgumentException();
        }
        serial.write(encode(new byte[]{1, 0x10, (byte) arg}));
    }

    public void sendVolume(int value) throws IOException {
        if (value < 0 || value > 255) throw new IllegalArgumentException("octet");
        serial.write(encode(new byte[]{1, (byte) 0x83, (byte) value}));
    }

    public void sendMute(boolean muted) throws IOException {
        serial.write(encode(new byte[]{1, (byte) 0x82, (byte) (muted ? 1 : 0), 0}));
    }

    public List<byte[]> poll() throws IOException {
        byte[] chunk = new byte[256];
        int count = serial.read(chunk);
        if (count < 0 || count > chunk.length) throw new IOException("bad transport read");
        return input.feed(Arrays.copyOf(chunk, count));
    }

    public void reset() throws IOException {
        input.expire();
        serial.reset();
    }

    public static byte[] encode(byte[] body) {
        if (body.length < 2 || body.length > 127) throw new IllegalArgumentException("length");
        byte[] frame = new byte[body.length + 6];
        frame[0] = (byte) 255;
        frame[1] = (byte) 253;
        frame[2] = (byte) 254;
        frame[3] = (byte) body.length;
        System.arraycopy(body, 0, frame, 4, body.length);
        for (byte b : body) frame[body.length + 4] ^= b;
        frame[body.length + 5] = (byte) 255;
        return frame;
    }

    /** Inbound data remains opaque until the matching command semantics are evidenced. */
    public static final class Decoder {
        private final byte[] prefix;
        private final byte[] pending = new byte[133];
        private int used;
        private long rejected;

        public Decoder(boolean fromAndroid) {
            prefix = fromAndroid ? new byte[]{-1, -3, -2} : new byte[]{-1, -2, -3};
        }

        public void expire() {
            if (used > 0) rejected++;
            used = 0;
        }

        public long rejected() { return rejected; }

        private void drop(int amount) {
            used -= amount;
            System.arraycopy(pending, amount, pending, 0, used);
        }

        public List<byte[]> feed(byte[] chunk) {
            List<byte[]> out = new ArrayList<>();
            for (byte b : chunk) {
                pending[used++] = b;
                while (used > 0) {
                    int matched = 0;
                    while (matched < Math.min(used, 3) && pending[matched] == prefix[matched]) {
                        matched++;
                    }
                    if (matched < Math.min(used, 3)) { rejected++; drop(1); continue; }
                    if (used < 4) break;
                    int count = pending[3] & 255;
                    if (count < 2 || count > 127) { rejected++; drop(1); continue; }
                    if (used < count + 6) break;
                    byte xor = 0;
                    for (int j = 4; j < count + 4; j++) xor ^= pending[j];
                    if (xor == pending[count + 4] && pending[count + 5] == -1) {
                        out.add(Arrays.copyOfRange(pending, 4, count + 4));
                        drop(count + 6);
                    } else { rejected++; drop(1); }
                }
            }
            return out;
        }
    }
}
