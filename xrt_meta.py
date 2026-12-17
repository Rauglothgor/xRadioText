"""Local song metadata and RadioText Plus groups."""

import csv
import unicodedata
from dataclasses import dataclass


def ascii_text(text):
    text = text.translate(
        str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "…": "..."})
    )
    return "".join(
        c for c in unicodedata.normalize("NFKD", text) if " " <= c <= "~"
    ).strip()


@dataclass(frozen=True)
class Message:
    text: str
    title: str = ""
    artist: str = ""
    key: tuple = ()

    @classmethod
    def song(cls, key, title, artist=""):
        full = ascii_text(title)
        if not full:
            raise ValueError("A song must have a printable title")
        artist = ascii_text(artist)
        if len(full) > 63:
            return cls(full[:63], key=key)
        combined = full + " - " + artist
        if not artist or len(artist) > 32 or len(combined) > 63:
            return cls(full, full, key=key)
        return cls(combined, full, artist, key)


def metadata(path):
    records = {}
    if path is None:
        return records
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = csv.DictReader(f)
        if not {"playlist", "step", "title", "artist"}.issubset(rows.fieldnames or []):
            raise ValueError("Metadata CSV requires playlist,step,title,artist")
        for row in rows:
            key = (row["playlist"], row["step"])
            if not all(key) or key in records or row["artist"] is None:
                raise ValueError(
                    f"Invalid or duplicate song at metadata line {rows.line_num}"
                )
            records[key] = Message.song(key, row["title"] or row["step"], row["artist"])
    return records


def plus_fields(message, item):
    # The first tag starts at zero. The second length field is only five bits.
    tags = item << 36
    if message.title:
        tags |= 1 << 35 | 1 << 29 | (len(message.title) - 1) << 17
        if message.artist:
            tags |= 4 << 11 | (len(message.title) + 3) << 5 | (len(message.artist) - 1)
    return (0xC000 | (tags >> 32), (tags >> 16) & 65535, tags & 65535)


@dataclass(frozen=True)
class Profile:
    rt_plus: bool = False
    pty: int = 0
    ps_interval: int = 4
    amplitude: float = 0.04

    def __post_init__(self):
        if not (
            0 <= self.pty <= 29
            and 3 <= self.ps_interval <= 8
            and 0.01 <= self.amplitude <= 0.1
        ):
            raise ValueError(
                "Use PTY 0-29, PS interval 3-8 and an RDS level of 1-10 percent"
            )
