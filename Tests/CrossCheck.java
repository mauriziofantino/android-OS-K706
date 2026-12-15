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

    public static void main(String[] args) throws Exception {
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
