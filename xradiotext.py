"""xRadioText: an independent xSchedule companion for Linux.
RDS group, checkword and pulse math adapted from JMPX (see
the included JMPX-LICENSE.txt). Reads playback status without controlling the show.
"""

import argparse
import errno
import hashlib
import json
import os
import subprocess
import threading
import time
import wave
from pathlib import Path
from urllib import parse, request
from xml.etree import ElementTree as ET

import numpy as np

RATE = 192000
STATION = "SHOW FM".ljust(8)
IDLE = "Welcome to the show"
LEAD = 18
PI = 0x1234
INSERTS = set()


def radio_titles(schedule):
    import unicodedata

    titles = {}
    for playlist in ET.parse(schedule).iter("PlayList"):
        for step in playlist.findall("PlayListStep"):
            item = step.find("PLIFSEQ")
            if item is None or not item.get("AudioFile"):
                continue
            stem = Path(item.get("AudioFile")).stem
            if stem in INSERTS:
                continue
            name = step.get("Name", "").strip()
            clean = name.translate(
                str.maketrans(
                    {"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "…": "..."}
                )
            )
            clean = (
                unicodedata.normalize("NFKD", clean)
                .encode("ascii", "ignore")
                .decode()
                .strip()
            )
            if clean:
                titles[(playlist.get("Name"), name)] = clean[:63]
    return titles


def title(state, titles):
    try:
        if state.get("status") != "playing":
            return IDLE
        if int(state["lengthms"]) - int(state["positionms"]) <= LEAD * 1000:
            return IDLE
        return titles.get((state["playlist"], state["step"]), IDLE)
    except (KeyError, TypeError, ValueError):
        return IDLE


def block(m, off):
    crc = 0
    for i in range(15, -1, -1):
        fb = (crc >> 9 ^ m >> i) & 1
        crc = (crc << 1) ^ (0x1B9 if fb else 0)
    return m << 10 | ((crc & 1023) ^ off)


def msg(text, start):
    return int.from_bytes(
        (text.encode("ascii") + b"\r   ")[start : start + 2].ljust(2, b" "), "big"
    )


def prepare(text, toggle):
    # Keep the four station segments and the text cycle aligned.
    import math

    length = len(text) // 4 + 1
    count = math.lcm(12, length)
    groupcount = 4 * count // 3
    result = []
    slot = 0
    for g in range(groupcount):
        if g % 4 == 0:
            j = (g // 4) % 4
            fields = (PI, 8 | j | (4 if j == 3 else 0), 0xE0E0, msg(STATION, j * 2))
        else:
            fields = (
                PI,
                0x2000 | toggle | slot,
                msg(text, slot * 4),
                msg(text, slot * 4 + 2),
            )
            slot = (slot + 1) % length
        for x, o in zip(fields, [0x0FC, 0x198, 0x168, 0x1B4]):
            val = block(x, o)
            result.extend((val >> i) & 1 for i in range(25, -1, -1))
    return np.array(result, np.int8).reshape(-1, 104)


def stream(get_title):
    p = np.arange(1536 * 6) / 1536 - 3
    pulse = (
        4
        * np.cos(2 * np.pi * p)
        / (np.pi * np.where(abs(p) == 0.25, 1, 1 - 16 * p * p))
    )
    pulse[abs(p) == 0.25] = 1
    pulse /= np.max(np.sum(abs(pulse.reshape(6, 1536)), 0))
    carrier = np.sin(2 * np.pi * 19 * np.arange(64) / 64)
    old = None
    toggle = 0
    previous = 1
    history = np.zeros(6)
    g = 0
    while True:
        text = get_title(g)
        if text != old:
            toggle ^= 16
            data = prepare(text, toggle)
            index = 0
            old = text
        polarity = previous * (1 - 2 * (np.cumsum(data[index]) % 2))
        previous = polarity[-1]
        symbols = np.r_[history, np.stack([polarity, -polarity], axis=1).reshape(-1)]
        history = symbols[-6:]
        ix = np.arange((g * 208 * 1536 + 18) // 19, ((g + 1) * 208 * 1536 + 18) // 19)
        q, r = np.divmod(ix * 19 - g * 208 * 1536, 1536)
        env = sum(symbols[6 + q - j] * pulse[r + j * 1536] for j in range(6))
        pcm = (env * carrier[ix % 64] * (32767 * 0.04)).astype("<i2")
        yield np.repeat(pcm, 2).tobytes()
        g += 1
        index = (index + 1) % len(data)


def run(folder, device, pcm):
    titles = radio_titles(folder / "xlights.xschedule")
    opt = ET.parse(folder / "xlights.xschedule").find("Options")
    if opt is None:
        raise ValueError("Missing xSchedule Options element")
    port = int(opt.get("WebServerPort", "8080"))
    base = f"http://127.0.0.1:{port}/"

    def req(path, args):
        with request.urlopen(
            base + path + "?" + parse.urlencode(args, quote_via=parse.quote),
            timeout=0.7,
        ) as fp:
            return json.load(fp)

    status = [IDLE, 0]

    def poll():
        while True:
            try:
                j = req("xScheduleQuery", {"Query": "GetPlayingStatus"})
                if j.get("result") == "not logged in":
                    h = hashlib.md5(
                        (
                            (j.get("ip") or "127.0.0.1") + opt.get("Password", "")
                        ).encode()
                    ).hexdigest()
                    req("xScheduleLogin", {"Credential": h})
                status[:] = [title(j, titles), time.monotonic()]
            except Exception:
                status[:] = [IDLE, 0]
            time.sleep(0.35)

    threading.Thread(target=poll, daemon=True).start()
    import fcntl
    import select
    import stat

    fifo = Path(pcm)
    if not stat.S_ISFIFO(fifo.stat().st_mode):
        raise RuntimeError("Expected a private PCM pipe")
    fd = os.open(fifo, os.O_RDWR | os.O_NONBLOCK)
    try:
        fcntl.fcntl(fd, fcntl.F_SETPIPE_SZ, 4096)
    except OSError as error:
        # A player that started first can already have more than one page queued.
        if error.errno != errno.EBUSY:
            raise
        print("Audio already queued. Keeping the current pipe size.", flush=True)
    # At 44.1 kHz each 20 ms is 882 stereo samples, exactly 3840 at 192 kHz.
    # A polyphase low-pass interpolator preserves the stereo image before RDS is added.
    sample = np.arange(3840) * 147 / 640
    base_index = np.floor(sample).astype(int)
    tap = np.arange(-31, 33)
    at = base_index[:, None] + tap[None, :] + 31
    kernel = np.sinc(sample[:, None] - base_index[:, None] - tap) * np.kaiser(64, 10)
    kernel = (kernel / kernel.sum(axis=1)[:, None]).astype("f")
    carry = np.zeros((64, 2), dtype="f")
    block = 882 * 4
    pending = bytearray()
    air = stream(lambda g: status[0] if time.monotonic() - status[1] < 1.5 else IDLE)
    sub = bytearray()
    t = time.monotonic()
    packets = 0
    silence = 0
    monitor = os.environ.get("SHOW_MONITOR")
    if monitor:
        output = open(monitor, "xb", buffering=0)
    else:
        player = subprocess.Popen(
            [
                "aplay",
                "-q",
                "-t",
                "raw",
                "-f",
                "S16_LE",
                "-c",
                "2",
                "-r",
                "192000",
                "-B",
                "60000",
                "-F",
                "10000",
                "-D",
                device,
                "-",
            ],
            stdin=subprocess.PIPE,
            bufsize=0,
        )
        output = player.stdin
    try:
        while True:
            # Only the test sink needs pacing. In production the physical DAC owns the clock.
            if monitor:
                time.sleep(max(0, t + packets * 0.02 - time.monotonic()))
            deadline = time.monotonic() + 0.020
            while len(pending) < block:
                if not select.select([fd], [], [], max(0, deadline - time.monotonic()))[
                    0
                ]:
                    break
                pending.extend(os.read(fd, block - len(pending)))
            if len(pending) < block:
                silence += 1
                pending.extend(bytes(block - len(pending)))
            audio = np.frombuffer(bytes(pending), "<i2").reshape(-1, 2)
            pending.clear()
            x = np.vstack([carry, audio])
            carry = x[-64:]
            music = np.stack(
                [np.einsum("ij,ij->i", x[:, c][at], kernel) for c in (0, 1)], axis=1
            )
            if len(sub) < 15360:
                sub.extend(next(air))
            mix = music + np.frombuffer(bytes(sub[:15360]), "<i2").reshape(-1, 2)
            del sub[:15360]
            if np.max(np.abs(mix)) > 32767:
                raise RuntimeError("Mix overload")
            view = memoryview(mix.astype("<i2").tobytes())
            while view:
                view = view[output.write(view) :]
            packets += 1
            if packets % 250 == 0:
                print(
                    "frames", packets, "padded", silence, "text", status[0], flush=True
                )
    finally:
        os.close(fd)
        output.close()
        if not monitor:
            player.wait()


def write_test(path):
    """Send the same encoded signal to a file, without a scheduler or audio hardware."""

    def current(g):
        return "TEST ONE" if g * 104 < 30 * 1187.5 else "TEST TWO"

    remaining = 60 * RATE
    samples = 0
    with path.open("xb") as fp, wave.open(fp, "wb") as wav:
        wav.setparams((2, 2, RATE, 0, "NONE", "not compressed"))
        for chunk in stream(current):
            rds = np.frombuffer(chunk, "<i2").reshape(-1, 2)[:remaining]
            index = np.arange(len(rds)) + samples
            seconds = index / RATE
            # Audible tone changes with the intended RadioText transition.
            hz = np.where(seconds < 30, 440, 660)
            tone = (
                2500 * np.sin(2 * np.pi * hz * seconds) * np.sin(np.pi * seconds) ** 8
            )
            wav.writeframesraw((rds + tone[:, None]).astype("<i2").tobytes())
            remaining -= len(rds)
            samples += len(rds)
            if remaining == 0:
                break


def main():
    global STATION, IDLE, PI, LEAD, INSERTS
    parser = argparse.ArgumentParser(prog="xRadioText", description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--show", type=Path, help="Folder containing xlights.xschedule")
    mode.add_argument(
        "--test-wav", type=Path, help="Create a 60-second stereo test WAV and exit"
    )
    parser.add_argument(
        "--station",
        default=STATION.strip(),
        help="Station name (1-8 printable ASCII characters)",
    )
    parser.add_argument(
        "--idle", default=IDLE, help="Fallback text (1-63 printable ASCII characters)"
    )
    parser.add_argument("--pi", default="1234", help="Four hexadecimal digits, nonzero")
    parser.add_argument(
        "--lead",
        type=float,
        default=LEAD,
        help="Seconds of idle text before a step ends",
    )
    parser.add_argument(
        "--skip",
        action="append",
        default=[],
        help="Audio file stem to hide, repeat as needed",
    )
    parser.add_argument(
        "--device", default="hw:CARD=PCH,DEV=0", help="Direct ALSA playback device"
    )
    parser.add_argument(
        "--pcm", type=Path, help="Private FIFO receiving 44.1 kHz S16_LE stereo"
    )
    args = parser.parse_args()
    for text, limit in [(args.station, 8), (args.idle, 63)]:
        if (
            not text.strip()
            or len(text) > limit
            or not text.isascii()
            or not text.isprintable()
        ):
            parser.error(f"Use 1-{limit} printable ASCII characters")
    if (
        len(args.pi) != 4
        or any(ch not in "0123456789abcdefABCDEF" for ch in args.pi)
        or int(args.pi, 16) == 0
    ):
        parser.error("PI must be four nonzero-range hexadecimal digits (0001-FFFF)")
    if not 0 <= args.lead < 86400:
        parser.error("Invalid lead time")
    STATION = args.station.ljust(8)
    IDLE = args.idle
    PI = int(args.pi, 16)
    LEAD = args.lead
    INSERTS = set(args.skip)
    if args.test_wav:
        write_test(args.test_wav)
        return
    if not args.pcm or not args.device.startswith("hw:"):
        parser.error("--show needs --pcm and a direct hw: device")
    try:
        run(args.show, args.device, args.pcm)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
