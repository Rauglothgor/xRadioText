"""Offline decoder for the aligned synthetic xRadioText WAV fixture."""

import argparse
import csv
import json
import math
import wave

import numpy as np

RATE = 192000
BIT_RATE = 1187.5
OFFSETS = (0x0FC, 0x198, 0x168, 0x1B4)
POLY = 0x5B9


def _check(word):
    rem = word
    for shift in range(15, -1, -1):
        rem ^= ((rem >> (shift + 10)) & 1) * (POLY << shift)
    return rem


def _groups(wav, frames):
    # Work in bounded batches so duration does not determine peak allocation.
    batch = 128
    total_groups = int(frames * BIT_RATE / RATE) // 104
    window = np.hanning(61)[1:-1]
    for first in range(0, total_groups, batch):
        groups = min(batch, total_groups - first)
        count = groups * 104 + 1
        bit_ix = np.arange(first * 104 - 1, (first + groups) * 104)
        centers = np.rint((bit_ix + 1.5) * RATE / BIT_RATE).astype(int)
        if centers[-1] + 30 >= frames:
            count -= 104
            if count <= 1:
                continue
            groups -= 1
            bit_ix = bit_ix[:count]
            centers = centers[:count]
        lo, hi = max(0, centers[0] - 29), centers[-1] + 30
        wav.setpos(lo)
        pcm = np.frombuffer(wav.readframes(hi - lo), "<i2").reshape(-1, 2)
        ix = centers[:, None] + np.arange(-29, 30) - lo
        absolute = centers[:, None] + np.arange(-29, 30)
        carrier = np.sin(2 * np.pi * 57000 * absolute / RATE) * window[None, :]
        soft = (pcm[ix].astype(np.float32) * carrier[:, :, None]).sum(axis=1) > 0
        bits = soft[1:, 0] != soft[:-1, 0]
        for n in range(0, len(bits) - 103, 104):
            # Group zero can include the encoder's initial carrier/pulse-shaper transient.
            if first == 0 and n == 0:
                continue
            if (first * 104 + n + 104) * RATE / BIT_RATE > frames:
                continue
            group = []
            for k in range(4):
                word = 0
                for bit in bits[n + k * 26 : n + (k + 1) * 26]:
                    word = word << 1 | int(bit)
                group.append(word)
            good = np.all(soft[n + 1 : n + 105, 0] == soft[n + 1 : n + 105, 1]) and all(
                _check(word) == off for word, off in zip(group, OFFSETS, strict=True)
            )
            if good:
                yield first * 104 + n, [word >> 10 for word in group], True
            else:
                yield first * 104 + n, [word >> 10 for word in group], False


def decode(path):
    """Return station, validated group statistics, and completed RadioText events."""
    with wave.open(str(path), "rb") as wav:
        if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (2, 2, RATE):
            raise ValueError("expected 192 kHz S16 stereo WAV")
        frames = wav.getnframes()
        peak = 0
        wav.rewind()
        while True:
            raw = wav.readframes(32768)
            if not raw:
                break
            peak = max(
                peak, int(np.max(np.abs(np.frombuffer(raw, "<i2").astype(np.int32))))
            )
        counts = {name: 0 for name in ("0A", "2A", "3A", "12A")}
        errors = 0
        ps, chars = {}, {}
        events, rtplus = [], []
        announced = False
        pi_seen = pty = ab = active = last_item = None
        for bit, fields, good in _groups(wav, frames):
            if not good:
                errors += 1
                continue
            pi_seen, b, c, d = fields
            typ = b >> 12
            pty = (b >> 5) & 31
            name = f"{typ}A"
            counts[name] = counts.get(name, 0) + 1
            sec = (bit + 104) / BIT_RATE
            if typ == 0:
                ps[b & 3] = d.to_bytes(2, "big")
            elif typ == 2:
                toggle = (b >> 4) & 1
                if toggle != ab:
                    chars.clear()
                    active = None
                    ab = toggle
                chars[b & 15] = (c << 16 | d).to_bytes(4, "big")
                if active is None:
                    buf = bytearray()
                    for i in range(16):
                        if i not in chars:
                            break
                        buf.extend(chars[i])
                        if b"\r" in buf:
                            active = dict(
                                seconds=sec,
                                text=buf.split(b"\r", 1)[0].decode("ascii", "replace"),
                                title=None,
                                artist=None,
                            )
                            events.append(active)
                            break
            elif typ == 3 and d == 0x4BD7:
                announced = (b & 31) == 24
            elif typ == 12 and announced:
                bits = (b & 31) << 32 | c << 16 | d
                running = bool((bits >> 35) & 1)
                tag = dict(
                    seconds=sec,
                    item_toggle=bits >> 36,
                    running=running,
                    title=None,
                    artist=None,
                )
                item = (tag["item_toggle"], running)
                if item != last_item:
                    active = None
                    chars.clear()
                    last_item = item
                if running and active is not None:
                    for kind, start, length in [
                        ((bits >> 29) & 63, (bits >> 23) & 63, ((bits >> 17) & 63) + 1),
                        ((bits >> 11) & 63, (bits >> 5) & 63, (bits & 31) + 1),
                    ]:
                        label = {1: "title", 4: "artist"}.get(kind)
                        if label and start + length <= len(active["text"]):
                            tag[label] = active[label] = active["text"][
                                start : start + length
                            ]
                rtplus.append(tag)
        station = (
            b"".join(ps[i] for i in range(4)).decode("ascii", "replace").rstrip()
            if len(ps) == 4
            else None
        )
        return dict(
            events=events,
            station=station,
            groups=counts,
            errors=errors,
            peak=peak,
            checkwords=4 * sum(counts.values()),
            pi=pi_seen,
            pty=pty,
            duration=frames / RATE,
            rtplus=rtplus,
        )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("wav")
    parser.add_argument(
        "--observed",
        help="Receiver CSV with event (1-based),seconds since the WAV started",
    )
    args = parser.parse_args()
    report = decode(args.wav)
    if args.observed:
        with open(args.observed, encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                number = int(row["event"])
                observed = float(row["seconds"])
                if (
                    not 1 <= number <= len(report["events"])
                    or not math.isfinite(observed)
                    or observed < 0
                ):
                    parser.error("Invalid receiver observation")
                event = report["events"][number - 1]
                event["display_s"] = observed
                event["after_complete_s"] = round(observed - event["seconds"], 5)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
