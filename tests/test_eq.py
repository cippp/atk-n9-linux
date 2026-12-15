import importlib.machinery
import importlib.util
import os
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("eqmod", str(ROOT / "eq"))
spec = importlib.util.spec_from_loader("eqmod", loader)
eq = importlib.util.module_from_spec(spec)
loader.exec_module(eq)


def packet(cls, payload):
    return bytes([len(payload), cls]) + payload


class FrameTests(unittest.TestCase):
    def test_frame_layout(self):
        values = [-3, -3, -1, 0, 2, 2, 4, 3, 1, 1, 0]
        data = eq.frame(values)
        self.assertEqual(len(data), 64)
        self.assertEqual(data[:5], bytes([0x0D, 0x03, 0x20, 0x05, 0xFD]))
        self.assertEqual(data[4:15], bytes(v & 0xFF for v in values))
        self.assertEqual(data[15:], bytes(64 - 15))

    def test_parse_bands_ten_and_eleven(self):
        ten = eq.parse_bands("2,1,1,0,-1,0,1,1,1,-1")
        self.assertEqual(len(ten), 11)
        self.assertEqual(ten[-1], 0)
        eleven = eq.parse_bands("2 1 1 0 -1 0 1 1 1 -1 1")
        self.assertEqual(eleven[-1], 1)

    def test_parse_bands_rejects_bad_input(self):
        with self.assertRaises(ValueError):
            eq.parse_bands("1,2,3")
        with self.assertRaises(ValueError):
            eq.parse_bands("x,1,1,0,-1,0,1,1,1,-1")
        with self.assertRaises(ValueError):
            eq.parse_bands(", ".join(["99"] * 10))


class ExtractTests(unittest.TestCase):
    def test_coalesced_packets(self):
        a = packet(0, bytes([0x03, 0x00, 0x3C, 0x00]))
        b = packet(3, bytes([0x20, 0x00, 0x00]))
        data = a + b + bytes(10)
        found, rest = eq.extract_packets(data)
        self.assertEqual(found, [(0, bytes([0x03, 0x00, 0x3C, 0x00])),
                                 (3, bytes([0x20, 0x00, 0x00]))])
        self.assertEqual(rest, bytes(10))

    def test_incomplete_packet_is_kept(self):
        data = packet(3, bytes([0x20, 0x00, 0x00]))
        found, rest = eq.extract_packets(data[:4])
        self.assertEqual(found, [])
        self.assertEqual(rest, data[:4])
        found, rest = eq.extract_packets(rest + data[4:])
        self.assertEqual(found, [(3, bytes([0x20, 0x00, 0x00]))])
        self.assertEqual(rest, b"")

    def test_leading_zero_padding_skipped(self):
        data = bytes(6) + packet(2, bytes([0x00, 0x01]))
        found, rest = eq.extract_packets(data)
        self.assertEqual(found, [(2, bytes([0x00, 0x01]))])
        self.assertEqual(rest, b"")


class PresetTests(unittest.TestCase):
    def test_ten_and_eleven_value_saved_presets(self):
        store = {"presets": {"ten": [1] * 10, "eleven": [2] * 11, "bad": [0] * 5}}
        presets = eq.known_presets(store)
        self.assertEqual(presets["ten"], [1] * 10 + [0])
        self.assertEqual(presets["eleven"], [2] * 11)
        self.assertNotIn("bad", presets)

    def test_lookup_exact_and_ambiguous(self):
        store = {}
        name, values = eq.lookup(store, "VALORANT")
        self.assertEqual(name, "valorant")
        self.assertEqual(len(values), 11)
        self.assertEqual(eq.lookup(store, "valorant-2")[0], "valorant 2")
        with self.assertRaises(ValueError):
            eq.lookup(store, "val")
        with self.assertRaises(ValueError):
            eq.lookup(store, "nope")


class BatteryTests(unittest.TestCase):
    def test_decode_battery_percent_and_charging(self):
        self.assertEqual(eq.decode_battery(0x3C), (60, False))
        self.assertEqual(eq.decode_battery(0xE4), (100, True))
        self.assertEqual(eq.decode_battery(0x80), (0, True))
        self.assertEqual(eq.decode_battery(0x00), (0, False))


class WakeRetryTests(unittest.TestCase):
    def test_write_curve_retries_after_no_reply(self):
        values = [0] * eq.FRAME_VALUES
        reader = mock.Mock()
        reader.wait_for.side_effect = [None, bytes([0x20, 0x00, 0x00])]
        with mock.patch.object(eq, "write_all") as write_all,              mock.patch.object(eq.time, "sleep") as sleep:
            reply = eq.write_curve(reader, values)
        self.assertEqual(reply, bytes([0x20, 0x00, 0x00]))
        self.assertEqual(write_all.call_count, 2)
        sleep.assert_called_once_with(eq.WAKE_RETRY_DELAY)

    def test_read_battery_retries_after_empty_poll(self):
        reader = mock.Mock()
        reader.drain.side_effect = [
            [],
            [(0, bytes([0x03, 0x00, 0x46, 0x00]))],
        ]
        with mock.patch.object(eq, "write_all") as write_all,              mock.patch.object(eq.time, "sleep") as sleep:
            battery = eq.read_battery(reader)
        self.assertEqual(battery, (70, False))
        self.assertEqual(write_all.call_count, 2)
        sleep.assert_called_once_with(eq.WAKE_RETRY_DELAY)

    def test_no_retry_when_reply_arrives(self):
        reader = mock.Mock()
        reader.wait_for.return_value = bytes([0x20, 0x00, 0x00])
        with mock.patch.object(eq, "write_all") as write_all,              mock.patch.object(eq.time, "sleep") as sleep:
            reply = eq.write_curve(reader, [0] * eq.FRAME_VALUES)
        self.assertEqual(reply, bytes([0x20, 0x00, 0x00]))
        self.assertEqual(write_all.call_count, 1)
        sleep.assert_not_called()


class PacketReaderTests(unittest.TestCase):
    def test_split_and_preserved_packets(self):
        r, w = os.pipe()
        try:
            reader = eq.PacketReader(r)
            battery = packet(0, bytes([0x03, 0x00, 0x3C, 0x00]))
            ack = packet(3, bytes([0x20, 0x00, 0x00]))
            os.write(w, battery + ack[:3])
            pick_ack = lambda cls, payload: payload if cls == 3 and payload[:1] == b"\x20" else None
            self.assertIsNone(reader.wait_for(pick_ack, 0.05))
            os.write(w, ack[3:])
            self.assertEqual(reader.wait_for(pick_ack, 0.1), bytes([0x20, 0x00, 0x00]))
            leftover = reader.drain(0)
            self.assertEqual(leftover, [(0, bytes([0x03, 0x00, 0x3C, 0x00]))])
        finally:
            os.close(r)
            os.close(w)


if __name__ == "__main__":
    unittest.main()
