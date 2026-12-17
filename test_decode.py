"""Independent offline decoder checks against the public synthetic WAV fixture."""

import unittest
import wave
from pathlib import Path
from tempfile import TemporaryDirectory

import xradiotext
import xrt_decode as decode


class DecoderTest(unittest.TestCase):
    def test_generated_wav(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.wav"
            xradiotext.write_test(path)
            result = decode.decode(path)
        self.assertEqual(result["station"], "SHOW FM")
        self.assertEqual(result["pi"], xradiotext.PI)
        self.assertGreater(result["groups"]["0A"], 0)
        self.assertGreater(result["groups"]["2A"], 0)
        self.assertEqual(result["errors"], 0)
        self.assertEqual(result["checkwords"], 4 * sum(result["groups"].values()))
        self.assertEqual(
            [event["text"] for event in result["events"]], ["TEST ONE", "TEST TWO"]
        )
        self.assertGreater(result["events"][1]["seconds"], 29)
        self.assertLess(result["events"][1]["seconds"], 32)
        self.assertGreater(result["peak"], 0)

    def test_rejects_wrong_wav_shape(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "bad.wav"
            with wave.open(str(path), "wb") as wav:
                wav.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
                wav.writeframes(b"\0\0" * 100)
            with self.assertRaisesRegex(ValueError, "192 kHz S16 stereo"):
                decode.decode(path)


if __name__ == "__main__":
    unittest.main()
