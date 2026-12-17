import csv
import io
import json
import sys
import unittest
import wave
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

import xradiotext as x
from xrt_audio import AudioProcessor
from xrt_decode import decode
from xrt_meta import Message, Profile, metadata


class RehearsalTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.wav = self.root / "out.wav"
        self.script = self.root / "timeline.json"
        self.script.write_text(
            json.dumps(
                [
                    {"step": "Song A", "duration_s": 3},
                    {"status": "offline", "duration_s": 2, "drop_audio": True},
                    {"step": "Song B", "duration_s": 3, "artist": "Band"},
                    {"status": "announcement", "duration_s": 2},
                ]
            )
        )
        self.config = self.root / "settings.json"
        self.config.write_text('{"pty":6,"rt_plus":true,"limit":true}')
        self.records = self.root / "songs.csv"
        with self.records.open("w", encoding="utf8", newline="") as f:
            csv.writer(f).writerows(
                [
                    ["playlist", "step", "title", "artist"],
                    ["Demo", "Song A", "Café", "Me, You"],
                ]
            )
        self.addCleanup(patch.stopall)
        patch.multiple(
            x, PI=x.PI, STATION=x.STATION, IDLE=x.IDLE, INSERTS=x.INSERTS, LEAD=x.LEAD
        ).start()

    def cli(self, *args):
        with (
            patch.object(sys, "argv", ["xradiotext", *map(str, args)]),
            redirect_stderr(io.StringIO()),
            redirect_stdout(io.StringIO()),
        ):
            x.main()

    def test_offline_round_trip_and_recovery(self):
        with (
            patch("subprocess.Popen", side_effect=AssertionError),
            patch("urllib.request.urlopen", side_effect=AssertionError),
            patch("socket.socket", side_effect=AssertionError),
        ):
            self.cli(
                "--rehearse",
                self.wav,
                "--script",
                self.script,
                "--config",
                self.config,
                "--metadata",
                self.records,
                "--pty",
                10,
            )
        data = json.loads(self.wav.with_suffix(".report.json").read_text())
        r = data["decoded"]
        self.assertEqual(r["errors"], 0)
        self.assertEqual(r["pty"], 10)
        self.assertEqual(r["duration"], 10)
        self.assertEqual(data["padded_blocks"], 100)
        self.assertLess(r["peak"], 32767)
        self.assertEqual(
            [(e["text"], e["title"], e["artist"]) for e in r["events"]],
            [
                ("Cafe - Me, You", "Cafe", "Me, You"),
                (x.IDLE, None, None),
                ("Song B - Band", "Song B", "Band"),
                (x.IDLE, None, None),
            ],
        )
        self.assertTrue(
            all(
                t["cue_s"] <= t["observed_s"] <= t["start_s"] <= t["complete_s"]
                for t in data["timing"]
            )
        )
        self.assertTrue(any(not e["running"] for e in r["rtplus"]))
        with self.assertRaises(SystemExit):
            self.cli("--rehearse", self.wav)
        with self.wav.open("r+b") as wav:
            wav.seek(44 + 192000 * 4)
            wav.write(bytes(192000))
        self.assertGreater(decode(self.wav)["errors"], 0)

    def test_no_implicit_live_output(self):
        with (
            patch.dict("os.environ", {}, clear=True),
            patch.object(x, "run", side_effect=AssertionError),
        ):
            for args in [
                ("--show", self.root, "--pcm", "anything"),
                ("--rehearse", self.wav, "--device", "hw:0"),
                ("--rehearse", self.wav, "--pcm", "pipe"),
                ("--rehearse", self.wav, "--pty", 31),
                ("--rehearse", self.wav, "--rds-percent", "nan"),
            ]:
                with self.assertRaises(SystemExit):
                    self.cli(*args)
        self.assertFalse(self.wav.exists())

    def test_title_limits_duplicate_and_skips(self):
        self.assertEqual(Message.song((), "x" * 60, "artist").artist, "")
        self.assertEqual(Message.song((), "x" * 64).title, "")
        self.assertEqual(Message.song((), "x", "a" * 33).artist, "")
        x.INSERTS = {"ad"}
        xml = io.BytesIO(
            b'<Schedule><PlayList Name="Demo"><PlayListStep Name="Song A"><PLIFSEQ AudioFile="ad.wav"/></PlayListStep></PlayList></Schedule>'
        )
        self.assertEqual(x.radio_titles(xml, metadata(self.records)), {})
        with self.records.open("a") as f:
            f.write("Demo,Song A,X,Y\n")
        with self.assertRaises(ValueError):
            metadata(self.records)

    def test_manual_mode_and_stale_status(self):
        display = x.Display("rehearsal", Profile())
        key = ("test", "one")
        song = Message.song(key, "One", "Two")
        display.update(
            dict(
                status="playing",
                playlist="test",
                step="one",
                lengthms=60000,
                positionms=0,
            ),
            {key: song},
            0,
        )
        self.assertEqual(display.select(0, 0), song)
        display.set_override("Welcome")
        self.assertEqual(display.select(1, 0.1), Message("Welcome"))
        display.set_override("")
        self.assertEqual(display.select(2, 0.2), song)
        self.assertEqual(display.select(24, 2), Message(x.IDLE))

    def test_stereo_impulses_keep_constant_alignment_after_audio_gap(self):
        display = x.Display("rehearsal", Profile())
        mixer = x.Mixer(display, lambda: 0, AudioProcessor())
        impulse = np.zeros((882, 2), dtype="f")
        impulse[400, 0] = 9000
        indices = []
        for block in (impulse, None, impulse, None, impulse):
            pcm = np.frombuffer(mixer.mix(block), "<i2").astype(int).reshape(-1, 2)
            diff = pcm[:, 0] - pcm[:, 1]
            self.assertEqual(len(diff), 3840)
            if block is not None:
                self.assertGreater(diff.max(), 7500)
                indices.append(int(np.argmax(diff)))
            else:
                self.assertFalse(np.any(diff))
        self.assertEqual(len(set(indices)), 1)

    def test_music_file_is_mixed_and_keeps_stereo(self):
        music = self.root / "source.wav"
        with wave.open(str(music), "wb") as wav:
            wav.setparams((2, 2, 44100, 0, "NONE", ""))
            t = np.arange(44100 * 10) / 44100
            wav.writeframes(
                (
                    np.column_stack((np.sin(2 * np.pi * 440 * t), np.zeros_like(t)))
                    * 6000
                )
                .astype("<i2")
                .tobytes()
            )
        self.cli(
            "--rehearse",
            self.wav,
            "--script",
            self.script,
            "--music",
            music,
            "--compress",
            "--level",
            "--limit",
        )
        with wave.open(str(self.wav), "rb") as wav:
            pcm = (
                np.frombuffer(wav.readframes(192000), "<i2")
                .astype(float)
                .reshape(-1, 2)
            )
            self.assertGreater(pcm[:, 0].std(), 3 * pcm[:, 1].std())
