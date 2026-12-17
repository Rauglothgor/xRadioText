"""Deterministic xSchedule simulation: no network player, audio device or lighting sender."""

import json
import math
import time
import wave
from contextlib import ExitStack
from dataclasses import asdict

import numpy as np

from xrt_meta import Message

DEMO = [
    dict(step="Winter Overture", artist="The Lanterns", duration_s=7),
    dict(status="announcement", duration_s=4),
    dict(step="After Dark", artist="Night Train", duration_s=7),
    dict(status="paused", duration_s=4),
    dict(step="After Dark", artist="Night Train", duration_s=5),
    dict(status="offline", drop_audio=True, duration_s=4),
    dict(playlist="Encore", step="First Snow", artist="The Lanterns", duration_s=7),
    dict(status="stopped", duration_s=4),
]


def compare(changes, events):
    timings = []
    for i, change in enumerate(changes):
        end = changes[i + 1]["start_s"] if i + 1 < len(changes) else float("inf")
        complete = next(
            (
                e["seconds"]
                for e in events
                if change["start_s"] <= e["seconds"] <= end
                and e["text"] == change["text"]
            ),
            None,
        )
        timings.append(
            {
                **change,
                "complete_s": complete,
                "delay_s": None
                if complete is None
                else round(complete - change["cue_s"], 5),
            }
        )
    return timings


def prepare(rows, records, rt_plus):
    if not isinstance(rows, list) or not rows:
        raise ValueError("Expected a nonempty list of rehearsal steps")
    cues = []
    tick = 0
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Expected an object per step")
        seconds = row.get("duration_s", 5)
        if (
            type(seconds) not in (int, float)
            or not math.isfinite(seconds)
            or not 0.02 <= seconds <= 600
        ):
            raise ValueError("Each duration_s must be between 0.02 and 600")
        key = (row.get("playlist", "Demo"), row.get("step", ""))
        if any(not isinstance(x, str) for x in (*key, row.get("artist", ""))):
            raise ValueError("Invalid rehearsal metadata")
        status = row.get("status", "playing")
        if status not in ("playing", "paused", "stopped", "announcement", "offline"):
            raise ValueError("Unknown playback state")
        if status == "playing" and not key[1]:
            raise ValueError("Playing steps need a name")
        message = None
        if status == "playing":
            message = records.get(key) or Message.song(
                key, key[1], row.get("artist", "") if rt_plus else ""
            )
        count = round(seconds * 50)
        cues.append((tick, count, row, key, status, message))
        tick += count
    if tick > 50 * 1800:
        raise ValueError("Rehearsals are limited to 30 minutes; split longer fixtures")
    return cues


def rehearse(args, display, mixer_type, processor, records, resolve):
    path = args.rehearse
    if path.suffix.lower() != ".wav" or path.with_suffix(".report.json").exists():
        raise ValueError("Choose a new .wav path and report name")
    rows = (
        json.loads(args.script.read_text(encoding="utf-8-sig")) if args.script else DEMO
    )
    cues = prepare(rows, records, args.rt_plus)
    clock = 0.0
    mixer = mixer_type(display, lambda: clock, processor)
    poll_ms = 0
    report = {"profile": asdict(display.profile), "cues": [], "poll_ms": 350}
    with ExitStack() as stack:
        music = None
        if args.music:
            music = stack.enter_context(wave.open(str(args.music), "rb"))
            if music.getparams()[:3] != (2, 2, 44100):
                raise ValueError("Use 44.1 kHz S16 stereo PCM WAV for --music")
        fp = stack.enter_context(path.open("xb"))
        wav = stack.enter_context(wave.open(fp, "wb"))
        wav.setparams((2, 2, 192000, 0, "NONE", "not compressed"))
        origin = time.monotonic()
        for n, (start, count, row, key, status, message) in enumerate(cues):
            titles = {key: message} if message else {}
            state = dict(
                status=status,
                playlist=key[0],
                step=key[1],
                lengthms=row.get("lengthms", 86400000),
            )
            cue = {
                "cue_s": start / 50,
                "status": status,
                "step": key[1],
                "playlist": key[0],
                "observed_s": None,
            }
            report["cues"].append(cue)
            for i in range(count):
                tick = start + i
                clock = tick / 50
                if args.dashboard is not None:
                    time.sleep(max(0, origin + clock - time.monotonic()))
                if tick * 20 >= poll_ms:
                    poll_ms += 350
                    state["positionms"] = row.get("positionms", 0) + i * 20
                    if cue["observed_s"] is None:
                        cue["observed_s"] = clock
                        cue["expected"] = resolve(state, titles)
                        if isinstance(cue["expected"], Message):
                            cue["expected"] = cue["expected"].text
                    display.update(state, titles, clock)
                if music:
                    raw = music.readframes(882)
                    if len(raw) != 3528:
                        raise ValueError("Music is shorter than the rehearsal")
                    audio = np.frombuffer(raw, "<i2").reshape(-1, 2)
                else:
                    t = (np.arange(882) + i * 882) / 44100
                    tone = 2 * np.pi * (330 + 55 * (n % 5)) * t
                    audio = np.column_stack((np.sin(tone), np.sin(tone * 2))) * 3000
                    if status in ("paused", "stopped", "offline"):
                        audio.fill(0)
                if row.get("drop_audio"):
                    audio = None
                before = len(display.changes)
                wav.writeframesraw(mixer.mix(audio))
                if len(display.changes) > before:
                    event = display.changes[-1]
                    # A group may be requested just before the next status poll.
                    event["cue_s"] = next(
                        (
                            c["cue_s"]
                            for c in reversed(report["cues"])
                            if c["observed_s"] is not None
                        ),
                        0,
                    )
        report["padded_blocks"] = display.padding
    return report
