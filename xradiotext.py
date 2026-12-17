"""xRadioText: an independent xSchedule companion for Linux.
RDS group, checkword and pulse math adapted from JMPX (see
the included JMPX-LICENSE.txt). Reads playback status without controlling the show.
"""

import argparse
import errno
import hashlib
import itertools
import json
import os
import subprocess
import threading
import time
import wave
from contextlib import ExitStack
from pathlib import Path
from urllib import parse, request
from xml.etree import ElementTree as ET

import numpy as np

from xrt_audio import AudioProcessor
from xrt_meta import Message, Profile, ascii_text, metadata, plus_fields

RATE = 192000
STATION = "SHOW FM".ljust(8)
IDLE = "Welcome to the show"
LEAD = 18
PI = 0x1234
INSERTS = set()
DEFAULT_PROFILE = Profile()


def radio_titles(schedule, records=None):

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
            key = (playlist.get("Name"), name)
            clean = ascii_text(name)
            if clean:
                titles[key] = (
                    records.get(key) or Message.song(key, name)
                    if records is not None
                    else clean[:63]
                )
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


def groups(get_title, profile=DEFAULT_PROFILE):
    """Encode one complete RDS group at a time; never splice two messages."""
    old = None
    toggle = item = ps = 0
    for g in itertools.count():
        current = get_title(g)
        if isinstance(current, str):
            current = Message(current)
        if current != old:
            if current.title and (
                old is None or current.key != old.key or current.title != old.title
            ):
                item ^= 1
            toggle ^= 16
            index = slot = 0
            next_tag = None
            if not profile.rt_plus:
                ps = 0
            old = current
        if profile.rt_plus and index % 20 == 1:
            header, c, d = 0x3018, 0, 0x4BD7
        elif profile.rt_plus and index == 2:
            # Announce a changed item before its text; some receivers reset their buffer here.
            header, c, d = plus_fields(current, item)
        elif profile.rt_plus and next_tag is not None and index >= next_tag:
            next_tag = index + 10
            header, c, d = plus_fields(current, item)
        elif index % profile.ps_interval == 0:
            header, c, d = 8 | ps | (4 if ps == 3 else 0), 0xE0E0, msg(STATION, ps * 2)
            ps = (ps + 1) % 4
        else:
            header, c, d = (
                0x2000 | toggle | slot,
                msg(current.text, slot * 4),
                msg(current.text, slot * 4 + 2),
            )
            slot = (slot + 1) % (len(current.text) // 4 + 1)
            if slot == 0 and next_tag is None:
                next_tag = index + 1
        yield (PI, header | (profile.pty << 5), c, d)
        index += 1


def group_bits(fields):
    encoded = 0
    for x, o in zip(fields, [0x0FC, 0x198, 0x168, 0x1B4], strict=True):
        encoded = (encoded << 26) | block(x, o)
    return np.unpackbits(
        np.frombuffer(encoded.to_bytes(13, "big"), dtype=np.uint8)
    ).astype(np.int8)


def stream(get_title, profile=DEFAULT_PROFILE):
    p = np.arange(1536 * 6) / 1536 - 3
    pulse = (
        4
        * np.cos(2 * np.pi * p)
        / (np.pi * np.where(abs(p) == 0.25, 1, 1 - 16 * p * p))
    )
    pulse[abs(p) == 0.25] = 1
    pulse /= np.max(np.sum(abs(pulse.reshape(6, 1536)), 0))
    carrier = np.sin(2 * np.pi * 19 * np.arange(64) / 64)
    previous = 1
    history = np.zeros(6)
    for g, fields in enumerate(groups(get_title, profile)):
        polarity = previous * (1 - 2 * (np.cumsum(group_bits(fields)) % 2))
        previous = polarity[-1]
        symbols = np.r_[history, np.stack([polarity, -polarity], axis=1).reshape(-1)]
        history = symbols[-6:]
        ix = np.arange((g * 208 * 1536 + 18) // 19, ((g + 1) * 208 * 1536 + 18) // 19)
        q, r = np.divmod(ix * 19 - g * 208 * 1536, 1536)
        env = sum(symbols[6 + q - j] * pulse[r + j * 1536] for j in range(6))
        pcm = (env * carrier[ix % 64] * (32767 * profile.amplitude)).astype("<i2")
        yield np.repeat(pcm, 2).tobytes()


class Display:
    def __init__(self, mode, profile):
        self.mode = mode
        self.profile = profile
        self.auto = self.sent = Message(IDLE)
        self.state = "idle"
        self.updated = float("-inf")
        self.override = ""
        self.padding = self.peak = self.count = 0
        self.changes = []
        self.poll_s = None

    def update(self, state, titles, now):
        self.state = str(state.get("status", "offline"))
        value = title(state, titles)
        self.auto = value if isinstance(value, Message) else Message(value)
        self.updated = now
        self.poll_s = now

    def select(self, group, now):
        manual = self.override
        current = (
            Message(manual)
            if manual
            else self.auto
            if now - self.updated < 1.5
            else Message(IDLE)
        )
        if self.sent != current or group == 0:
            event = {
                "text": current.text,
                "group": group,
                "start_s": group * 104 / 1187.5,
                "observed_s": self.poll_s,
            }
            if self.mode == "rehearsal":
                self.changes.append(event)
            else:
                print(json.dumps(event), flush=True)
        self.count = group + 1
        self.sent = current
        return current

    def status(self):
        current = self.sent
        return dict(
            station=STATION.rstrip(),
            text=current.text,
            title=current.title,
            artist=current.artist,
            mode=self.mode,
            state=self.state,
            groups=self.count,
            padding=self.padding,
            peak=self.peak,
            override=self.override,
        )

    def set_override(self, text):
        self.override = text


class Mixer:
    """Shared 20 ms resampler, optional music processing and RDS insertion."""

    def __init__(self, display, clock, processor):
        self.display = display
        self.processor = processor
        self.air = stream(lambda g: display.select(g, clock()), display.profile)
        self.sub = bytearray()
        sample = np.arange(3840) * 147 / 640
        base_index = np.floor(sample).astype(int)
        tap = np.arange(-31, 33)
        self.at = base_index[:, None] + tap[None, :] + 31
        kernel = np.sinc(sample[:, None] - base_index[:, None] - tap) * np.kaiser(
            64, 10
        )
        self.kernel = (kernel / kernel.sum(axis=1)[:, None]).astype("f")
        self.carry = np.zeros((64, 2), dtype="f")

    def mix(self, audio):
        if audio is None:
            self.display.padding += 1
            audio = np.zeros((882, 2), dtype="f")
        x = np.vstack([self.carry, self.processor.process(audio)])
        self.carry = x[-64:]
        music = np.stack(
            [np.einsum("ij,ij->i", x[:, c][self.at], self.kernel) for c in (0, 1)],
            axis=1,
        )
        if len(self.sub) < 15360:
            self.sub.extend(next(self.air))
        if self.processor.limit:
            peak = float(np.max(np.abs(music)))
            ceiling = 32767 * (1 - self.processor.headroom)
            if peak > ceiling:
                music *= ceiling / peak
        mix = music + np.frombuffer(bytes(self.sub[:15360]), "<i2").reshape(-1, 2)
        del self.sub[:15360]
        peak = float(np.max(np.abs(mix)))
        if not np.isfinite(peak) or peak > 32767:
            raise RuntimeError("Mix overload")
        self.display.peak = round(peak / 32767, 4)
        return mix.astype("<i2").tobytes()


def run(folder, device, pcm, display, processor, records, capture=None):
    titles = radio_titles(folder / "xlights.xschedule", records)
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

    stop = threading.Event()
    origin = time.monotonic()

    def elapsed():
        return time.monotonic() - origin

    def poll():
        while not stop.is_set():
            try:
                j = req("xScheduleQuery", {"Query": "GetPlayingStatus"})
                if j.get("result") == "not logged in":
                    h = hashlib.md5(
                        (
                            (j.get("ip") or "127.0.0.1") + opt.get("Password", "")
                        ).encode()
                    ).hexdigest()
                    req("xScheduleLogin", {"Credential": h})
                display.update(j, titles, elapsed())
            except Exception:
                display.update({}, titles, elapsed())
            stop.wait(0.35)

    worker = threading.Thread(target=poll, daemon=True)
    import stat

    fifo = Path(pcm)
    if not stat.S_ISFIFO(fifo.stat().st_mode):
        raise RuntimeError("Expected a private PCM pipe")
    with ExitStack() as resources:
        fd = os.open(fifo, os.O_RDWR | os.O_NONBLOCK)
        resources.callback(os.close, fd)
        _play(fd, device, capture, worker, stop, display, elapsed, processor)


def _play(fd, device, capture, worker, stop, display, elapsed, processor):
    import fcntl
    import select

    try:
        fcntl.fcntl(fd, fcntl.F_SETPIPE_SZ, 4096)
    except OSError as error:
        # A player that started first can already have more than one page queued.
        if error.errno != errno.EBUSY:
            raise
        print("Audio already queued. Keeping the current pipe size.", flush=True)
    mixer = Mixer(display, elapsed, processor)
    block = 882 * 4
    pending = bytearray()
    packets = 0
    monitor = capture or os.environ.get("SHOW_MONITOR")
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
        worker.start()
        t = time.monotonic()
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
                display.padding += 1
                pending.extend(bytes(block - len(pending)))
            audio = np.frombuffer(bytes(pending), "<i2").reshape(-1, 2)
            pending.clear()
            view = memoryview(mixer.mix(audio))
            while view:
                view = view[output.write(view) :]
            packets += 1
            if packets % 250 == 0:
                print(
                    "frames",
                    packets,
                    "padded",
                    display.padding,
                    "text",
                    display.sent.text,
                    flush=True,
                )
    finally:
        stop.set()
        if worker.ident is not None:
            worker.join(timeout=2)
        output.close()
        if not monitor:
            player.wait()


def write_test(path, profile=DEFAULT_PROFILE):
    """Send the same encoded signal to a file, without a scheduler or audio hardware."""

    def current(g):
        return "TEST ONE" if g * 104 < 30 * 1187.5 else "TEST TWO"

    remaining = 60 * RATE
    samples = 0
    with path.open("xb") as fp, wave.open(fp, "wb") as wav:
        wav.setparams((2, 2, RATE, 0, "NONE", "not compressed"))
        for chunk in stream(current, profile):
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
    parser = argparse.ArgumentParser(
        prog="xRadioText", description=__doc__, allow_abbrev=False
    )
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
    parser.add_argument("--device", default=None, help="Direct ALSA playback device")
    parser.add_argument(
        "--pcm", type=Path, help="Private FIFO receiving 44.1 kHz S16_LE stereo"
    )
    mode.add_argument(
        "--rehearse",
        type=Path,
        metavar="FILE.wav",
        help="File-only simulated playback with automatic decoding",
    )
    parser.add_argument(
        "--script", type=Path, help="Private JSON list of rehearsal steps"
    )
    parser.add_argument(
        "--music", type=Path, help="Rehearse with a 44.1 kHz S16 stereo WAV"
    )
    parser.add_argument(
        "--capture", type=Path, help="Capture --show to a new raw file instead of aplay"
    )
    parser.add_argument("--metadata", type=Path, help="CSV: playlist,step,title,artist")
    parser.add_argument(
        "--rt-plus", action="store_true", help="Add title/artist tags to RadioText"
    )
    parser.add_argument("--pty", type=int, default=0, help="Program type code, 0-29")
    parser.add_argument(
        "--ps-interval",
        type=int,
        default=4,
        help="Station name interval in groups (3-8)",
    )
    parser.add_argument(
        "--rds-percent",
        type=float,
        default=4,
        help="Digital RDS amplitude, 1-10 percent",
    )
    parser.add_argument(
        "--dashboard",
        type=int,
        metavar="PORT",
        help="Local control panel (0 picks a free port)",
    )
    parser.add_argument("--level", action="store_true")
    parser.add_argument("--bass-db", type=float, default=0)
    parser.add_argument("--treble-db", type=float, default=0)
    parser.add_argument("--compress", action="store_true")
    parser.add_argument("--limit", action="store_true")
    parser.add_argument(
        "--config", type=Path, help="JSON settings file; command line takes precedence"
    )
    try:
        initial = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
        initial.add_argument("--config", type=Path)
        config = initial.parse_known_args()[0].config
        if config:
            settings = json.loads(config.read_text(encoding="utf-8-sig"))
            if not isinstance(settings, dict):
                parser.error("Expected a JSON object")
            for key, value in settings.items():
                if (
                    key in {"level", "compress", "limit", "rt_plus"}
                    and type(value) is bool
                ):
                    continue
                if key in {"station", "pi", "idle"} and isinstance(value, str):
                    continue
                if key in {
                    "lead",
                    "bass_db",
                    "treble_db",
                    "rds_percent",
                    "pty",
                    "ps_interval",
                } and type(value) in {int, float}:
                    if key not in {"pty", "ps_interval"} or type(value) is int:
                        continue
                parser.error(f"Invalid setting: {key}")
            parser.set_defaults(**settings)
        args = parser.parse_args()
        profile = Profile(
            args.rt_plus, args.pty, args.ps_interval, args.rds_percent / 100
        )
        processor = AudioProcessor(
            level=args.level,
            bass_db=args.bass_db,
            treble_db=args.treble_db,
            compress=args.compress,
            limit=args.limit,
            headroom=profile.amplitude + 0.01,
        )
        records = metadata(args.metadata)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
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
    if not args.show and (args.pcm or args.device or args.capture):
        parser.error("Hardware, pipes and raw capture are only available with --show")
    if not args.rehearse and (args.script or args.music):
        parser.error("--script and --music require --rehearse")
    if args.test_wav:
        if (
            args.dashboard is not None
            or args.metadata
            or args.rt_plus
            or args.level
            or args.compress
            or args.limit
            or args.bass_db
            or args.treble_db
        ):
            parser.error(
                "Use --rehearse for song metadata, dashboard or audio processing"
            )
        write_test(args.test_wav, profile)
        return
    if args.show:
        capture = args.capture or os.environ.get("SHOW_MONITOR")
        if (
            not args.pcm
            or not (capture or args.device)
            or (args.device and not args.device.startswith("hw:"))
        ):
            parser.error(
                "--show needs --pcm and either --capture or an explicit --device hw:..."
            )
    display = Display(
        "rehearsal"
        if args.rehearse
        else "capture"
        if args.capture or os.environ.get("SHOW_MONITOR")
        else "broadcast",
        profile,
    )
    try:
        with ExitStack() as stack:
            if args.dashboard is not None:
                from xrt_dashboard import serve

                if not 0 <= args.dashboard <= 65535:
                    parser.error("Invalid dashboard port")
                url = stack.enter_context(
                    serve(args.dashboard, display.status, display.set_override)
                )
                print("Dashboard:", url, flush=True)
            if args.rehearse:
                from xrt_decode import decode
                from xrt_rehearse import rehearse

                report = rehearse(args, display, Mixer, processor, records, title)
                result = decode(args.rehearse)
                report["decoded"] = result
                report["changes"] = display.changes
                from xrt_rehearse import compare

                report["timing"] = compare(display.changes, result["events"])
                path = args.rehearse.with_suffix(".report.json")
                with path.open("x", encoding="utf8") as out:
                    json.dump(report, out, indent=2)
                print(
                    f"{path}: {len(result['events'])} messages, {result['errors']} group errors, peak {result['peak']}/32767"
                )
                missed = any(c["observed_s"] is None for c in report["cues"])
                if (
                    missed
                    or result["errors"]
                    or not result["events"]
                    or any(t["complete_s"] is None for t in report["timing"])
                ):
                    raise SystemExit("Incomplete or corrupt rehearsal. See report.")
                return
            run(
                args.show,
                args.device,
                args.pcm,
                display,
                processor,
                records,
                args.capture,
            )
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, RuntimeError, wave.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
