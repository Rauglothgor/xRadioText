"""Offline checks for optional audio processing."""

import unittest

import numpy as np

from xrt_audio import AudioProcessor


class AudioProcessorTests(unittest.TestCase):
    def test_default_is_exact_bypass(self):
        samples = np.array([[1.25, -2.5], [3.0, 4.0]], dtype=np.float32)
        result = AudioProcessor().process(samples)
        np.testing.assert_array_equal(result, samples)
        self.assertEqual(result.dtype, np.float32)

    def test_bass_boost_changes_low_frequency_response(self):
        t = np.arange(44100, dtype=np.float32) / 44100
        low = np.sin(2 * np.pi * 60 * t) * 1000
        stereo = np.column_stack((low, low))
        out = AudioProcessor(bass_db=6).process(stereo)
        ratio = np.sqrt(np.mean(out[5000:, 0] ** 2)) / np.sqrt(np.mean(low[5000:] ** 2))
        self.assertGreater(ratio, 1.3)
        self.assertLess(ratio, 2.2)

    def test_shelves_have_independent_bass_mid_and_treble_response(self):
        rate = 44100
        t = np.arange(rate * 2, dtype=np.float32) / rate

        def amplitude(hz, bass=0.0, treble=0.0):
            tone = np.sin(2 * np.pi * hz * t).astype(np.float32) * 1000
            stereo = np.column_stack((tone, tone))
            result = AudioProcessor(rate, bass_db=bass, treble_db=treble).process(
                stereo
            )
            return np.sqrt(np.mean(result[rate:, 0] ** 2))

        bass_only = amplitude(60, bass=6)
        high_bass_only = amplitude(10000, bass=6)
        treble_only = amplitude(10000, treble=6)
        low_treble_only = amplitude(60, treble=6)
        mixed_low = amplitude(60, bass=6, treble=6)
        mixed_high = amplitude(10000, bass=6, treble=6)
        self.assertGreater(bass_only / amplitude(60), 1.35)
        self.assertLess(abs(high_bass_only / amplitude(10000) - 1), 0.03)
        self.assertGreater(treble_only / amplitude(10000), 1.35)
        self.assertLess(abs(low_treble_only / amplitude(60) - 1), 0.05)
        self.assertAlmostEqual(mixed_low / bass_only, 1.0, delta=0.03)
        self.assertAlmostEqual(mixed_high / treble_only, 1.0, delta=0.03)

    def test_linked_limiter_respects_headroom_and_stereo_ratio(self):
        samples = np.full((4410, 2), 32000, dtype=np.float32)
        samples[:, 1] *= 0.5
        out = AudioProcessor(limit=True, headroom=0.1).process(samples)
        self.assertLessEqual(float(np.max(np.abs(out))), 32767 * 0.9 + 0.01)
        np.testing.assert_allclose(out[:, 1], out[:, 0] * 0.5, rtol=1e-6)

    def test_continuity_across_calls(self):
        t = np.arange(3000, dtype=np.float32) / 44100
        signal = np.column_stack((np.sin(2 * np.pi * 60 * t),) * 2) * 1000
        whole = AudioProcessor(bass_db=6).process(signal)
        split_processor = AudioProcessor(bass_db=6)
        split = np.vstack(
            (
                split_processor.process(signal[:1300]),
                split_processor.process(signal[1300:]),
            )
        )
        np.testing.assert_allclose(split, whole, atol=1e-4)

    def test_limiter_catches_leveler_gain(self):
        samples = np.full((44100, 2), 10000, dtype=np.float32)
        out = AudioProcessor(level=True, limit=True, headroom=0.08).process(samples)
        self.assertLessEqual(float(np.max(np.abs(out))), 32767 * 0.92 + 0.01)

    def test_low_sample_rate_eq_is_finite_and_does_not_mutate_input(self):
        samples = np.full((1000, 2), 1000, dtype=np.float32)
        original = samples.copy()
        result = AudioProcessor(8000, bass_db=18, treble_db=18).process(samples)
        np.testing.assert_array_equal(samples, original)
        self.assertTrue(np.isfinite(result).all())

    def test_invalid_inputs_and_options(self):
        for kwargs in (
            {"rate": 0},
            {"bass_db": float("nan")},
            {"headroom": 1},
            {"compress": 1},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                AudioProcessor(**kwargs)
        with self.assertRaises(ValueError):
            AudioProcessor().process(np.zeros((4, 1), dtype=np.float32))


if __name__ == "__main__":
    unittest.main()
