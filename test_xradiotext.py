"""Offline checks: no transmitter, running xSchedule or show files required."""

import io
import unittest
import wave
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import xradiotext as radio


def read_groups(wav, first, count):
    """Decode an aligned digital test signal, independently of the encoder's data blocks."""
    # Sample the first biphase half of each bit after the pulse shaper's delay.
    bits = np.arange(first * 104 - 1, (first + count) * 104)
    centers = np.rint((bits + 1.5) * 192000 / 1187.5).astype(int)
    start = centers[0] - 29
    wav.setpos(int(start))
    audio = np.frombuffer(wav.readframes(int(centers[-1] - start + 30)), "<i2").reshape(
        -1, 2
    )
    n = centers[:, None] + np.arange(-29, 30)
    carrier = np.sin(2 * np.pi * 57000 * n / 192000) * np.hanning(61)[1:-1]
    signs = np.sum(audio[n - start] * carrier[:, :, None], axis=1) > 0
    data = (signs[1:] != signs[:-1]).reshape(count, 4, 26, 2)
    words = np.sum(data * (1 << np.arange(25, -1, -1))[:, None], axis=2)
    remainder = words.copy()
    for shift in range(15, -1, -1):
        remainder ^= ((remainder >> (shift + 10)) & 1) * (0x5B9 << shift)
    expected = np.array([0xFC, 0x198, 0x168, 0x1B4])[:, None]
    np.testing.assert_equal(remainder, np.broadcast_to(expected, words.shape))
    np.testing.assert_equal(words[:, :, 0], words[:, :, 1])
    return (words[:, :, 0] >> 10).tolist()


class PrototypeTest(unittest.TestCase):
    def test_receiver_file(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "test.wav"
            radio.write_test(path)
            with wave.open(str(path)) as wav:
                self.assertEqual(wav.getparams()[:4], (2, 2, 192000, 60 * 192000))
                for first, expected in [(16, b"TEST ONE"), (400, b"TEST TWO")]:
                    station, text = {}, {}
                    for pi, header, c, d in read_groups(wav, first, 16):
                        self.assertEqual(pi, radio.PI)
                        if header >> 12 == 0:
                            station[header & 3] = d.to_bytes(2, "big")
                        else:
                            self.assertEqual(header >> 12, 2)
                            text[header & 15] = (c << 16 | d).to_bytes(4, "big")
                    self.assertEqual(
                        b"".join(station[i] for i in range(4)), radio.STATION.encode()
                    )
                    self.assertEqual(
                        b"".join(text[i] for i in sorted(text)).split(b"\r")[0],
                        expected,
                    )

    def test_title_transitions(self):
        schedule = io.BytesIO(b"""<Schedule><PlayList Name="Show">
          <PlayListStep Name="Caf&#233;"><PLIFSEQ AudioFile="music.wav"/></PlayListStep>
          <PlayListStep Name="Dark"><PLIFSEQ/></PlayListStep>
        </PlayList></Schedule>""")
        titles = radio.radio_titles(schedule)
        state = dict(
            status="playing", playlist="Show", step="Café", lengthms=60000, positionms=0
        )
        self.assertEqual(radio.title(state, titles), "Cafe")
        for patch in [
            dict(status="paused"),
            dict(positionms=42000),
            dict(step="Dark"),
            dict(step="Other"),
        ]:
            self.assertEqual(radio.title({**state, **patch}, titles), radio.IDLE)


if __name__ == "__main__":
    unittest.main()
