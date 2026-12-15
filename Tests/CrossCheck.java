package org.roco.k706;

import java.util.Arrays;
import java.util.List;

public final class CrossCheck implements QfChannel.Transport {
    private byte[] last;
    public void write(byte[] packet) { last = packet.clone(); }
    public int read(byte[] out) { return 0; }
    public void reset() { last = null; }

    private static String hex(byte[] packet) {
        StringBuilder text = new StringBuilder();
        for (byte value : packet) text.append(String.format("%02x", value & 255));
        return text.toString();
    }

    private void check(byte[] wire) {
        for (int split = 0; split < wire.length; split++) {
            QfChannel.Decoder decoder = new QfChannel.Decoder(true);
            if (!decoder.feed(Arrays.copyOf(wire, split)).isEmpty()) throw new AssertionError("partial");
            List<byte[]> frames = decoder.feed(Arrays.copyOfRange(wire, split, wire.length));
            if (frames.size() != 1 || !Arrays.equals(QfChannel.encode(frames.get(0)), wire)) {
                throw new AssertionError("framing");
            }
        }
        byte[] fault = wire.clone();
        fault[fault.length - 2] ^= 1;
        QfChannel.Decoder decoder = new QfChannel.Decoder(true);
        if (!decoder.feed(fault).isEmpty() || decoder.rejected() == 0 || decoder.feed(wire).size() != 1) {
            throw new AssertionError("fault recovery");
        }
        System.out.println(hex(wire));
    }

    /** Test-only AP adapter: one request per transaction, no real serial endpoint. */
    private static final class FirmwarePipe implements QfChannel.Transport {
        private byte[] incoming = new byte[0];
        private int cursor;

        @Override public void write(byte[] packet) throws java.io.IOException {
            if (cursor != incoming.length) throw new AssertionError("unconsumed data");
            System.out.write(packet);
            System.out.flush();
            int high = System.in.read();
            int low = System.in.read();
            if (high < 0 || low < 0) throw new java.io.EOFException();
            int count = high * 256 + low;
            if (count == 0 || count > 4096) throw new AssertionError("empty or overlong reply");
            incoming = System.in.readNBytes(count);
            if (incoming.length != count) throw new java.io.EOFException();
            cursor = 0;
        }

        @Override public int read(byte[] out) {
            int count = Math.min(5, Math.min(out.length, incoming.length - cursor));
            System.arraycopy(incoming, cursor, out, 0, count);
            cursor += count;
            return count;
        }

        @Override public void reset() {
            incoming = new byte[0];
            cursor = 0;
        }

        List<byte[]> collect(QfChannel channel) throws java.io.IOException {
            List<byte[]> frames = new java.util.ArrayList<>();
            while (cursor < incoming.length) frames.addAll(channel.poll());
            return frames;
        }
    }

    private static void live() throws Exception {
        FirmwarePipe pipe = new FirmwarePipe();
        QfChannel channel = new QfChannel(pipe);
        channel.sendPower(QfChannel.Power.BOOT_COMPLETE);
        List<byte[]> boot = pipe.collect(channel);
        if (boot.size() != 4 || !hex(boot.get(0)).equals("021000")) {
            throw new AssertionError("unexpected boot response");
        }
        String version = new String(boot.get(1), 2, boot.get(1).length - 2,
                                    java.nio.charset.StandardCharsets.US_ASCII);
        if (boot.get(1)[0] != 1 || boot.get(1)[1] != 0x25 ||
                !version.equals("QF05.V02.13.20251124.004121")) {
            throw new AssertionError("unexpected firmware version");
        }
        System.err.println("QF05 boot and firmware version verified");
        channel.sendVolume(12);
        List<byte[]> volume = pipe.collect(channel);
        if (volume.size() != 1 || !hex(volume.get(0)).equals("02830c")) {
            throw new AssertionError("unexpected volume response");
        }
        channel.sendMute(true);
        List<byte[]> mute = pipe.collect(channel);
        if (mute.size() != 1 || !hex(mute.get(0)).equals("028201")) {
            throw new AssertionError("unexpected mute response");
        }
        System.err.println("QF05 volume and mute replies verified");
    }

    public static void main(String[] args) throws Exception {
        if (args.length == 1 && "firmware".equals(args[0])) {
            live();
            return;
        }
        CrossCheck test = new CrossCheck();
        QfChannel channel = new QfChannel(test);
        for (QfChannel.Power state : QfChannel.Power.values()) {
            channel.sendPower(state);
            test.check(test.last);
        }
        channel.sendVolume(12);
        test.check(test.last);
        channel.sendMute(true);
        test.check(test.last);
        channel.reset();
        if (test.last != null) throw new AssertionError("reset");
    }
}
