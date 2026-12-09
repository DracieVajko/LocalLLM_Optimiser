"""Measure whether a rendered screenshot actually contains a scene.

The web/minecraft tasks used to be scored from the HTML text only, so a page
that renders a black canvas - or a single flat colour - still scored 1.00.
These helpers read a PNG with the standard library (no Pillow) and classify it.

Three independent signals are measured, because no single one is robust:

    dark_pct       share of near-black pixels (blank frame)
    sd             luminance standard deviation in 0-255 (real contrast)
    dominant_pct   share of the most common quantised colour (empty background)
    colors         distinct colours after 5-bit quantisation (scene variety)

Verdicts, calibrated on real Blender renders:

    blank    dark pixels >= 97 %                  nothing rendered
    flat     sd < 2 and colors < 4                one colour, no geometry
    covered  dominant colour >= 95 % of the frame almost the whole frame is background
    weak     sd < 6                               barely any content
    ok       otherwise

Calibration (deterministic 1280x960, 32-sample Eevee renders of stored
``.blend`` files, measured 2026-12-08): a dense city from Gemma measured
sd 35.3-36.8, dominant 77-78 %, 86-91 colours; both flat E4B scenes measured
sd 0.5, dominant 100 %, 1 colour. The 95 % gate therefore sits clearly above
every real scene sample and only rejects frames that are almost entirely
background (the synthetic boundary case is 96 %).

``renders_content`` in the sandbox uses this through ``render_check``.
"""

from __future__ import annotations

import struct
import zlib
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"

#: Pixels darker than this (0-255 luminance) count as "dark".
DARK_LEVEL = 12
#: Sampling target: measure at most this many pixels.
SAMPLE_PIXELS = 20_000
#: Bits per RGB channel used for the colour count / dominant-colour share.
QUANT_BITS = 5

BLANK_DARK_PCT = 97.0
FLAT_SD = 2.0
FLAT_COLORS = 4
#: A scene whose single most common colour covers this share is effectively
#: an empty frame, even when a little noise or a tiny object is present.
DOMINANT_MAX_PCT = 95.0
WEAK_SD = 6.0


@dataclass
class ImageStats:
    width: int
    height: int
    mean: float
    sd: float
    dark_pct: float
    tones: int
    #: Share of sampled pixels that fall in the single most common quantised
    #: RGB bucket (usually the background).
    dominant_pct: float = 0.0
    #: Number of distinct quantised RGB buckets.
    colors: int = 0

    @property
    def verdict(self) -> str:
        if self.dark_pct >= BLANK_DARK_PCT:
            return "blank"
        if self.sd < FLAT_SD and self.colors < FLAT_COLORS:
            return "flat"
        if self.dominant_pct >= DOMINANT_MAX_PCT:
            return "covered"
        if self.sd < WEAK_SD:
            return "weak"
        return "ok"

    @property
    def has_content(self) -> bool:
        """True only for frames that show geometry, not a flat background."""
        return self.verdict == "ok"

    def detail(self) -> str:
        return (
            f"{self.width}x{self.height} mean={self.mean:.1f} sd={self.sd:.1f} "
            f"dark={self.dark_pct:.0f}% tones={self.tones} "
            f"dominant={self.dominant_pct:.0f}% colors={self.colors} "
            f"verdict={self.verdict}"
        )


def read_png(path: Path) -> tuple[int, int, int, bytes]:
    """Decode an 8-bit PNG to (width, height, channels, pixels)."""
    data = path.read_bytes()
    if data[:8] != PNG_MAGIC:
        raise ValueError("not a PNG file")

    index = 8
    idat = b""
    width = height = None
    bit_depth = color_type = None
    while index < len(data):
        length = struct.unpack(">I", data[index : index + 4])[0]
        chunk_type = data[index + 4 : index + 8]
        chunk = data[index + 8 : index + 8 + length]
        if chunk_type == b"IHDR":
            width, height, bit_depth, color_type = struct.unpack(">IIBB", chunk[:10])
        elif chunk_type == b"IDAT":
            idat += chunk
        elif chunk_type == b"IEND":
            break
        index += 12 + length

    if width is None or height is None or bit_depth != 8 or color_type not in (2, 6):
        raise ValueError(
            f"unsupported PNG (bit_depth={bit_depth}, color_type={color_type}); "
            "expected 8-bit RGB/RGBA"
        )

    raw = zlib.decompress(idat)
    channels = 3 if color_type == 2 else 4
    stride = width * channels
    out = bytearray(height * stride)
    prev = bytearray(stride)
    pos = 0
    for y in range(height):
        filter_type = raw[pos]
        pos += 1
        line = bytearray(raw[pos : pos + stride])
        pos += stride
        if filter_type == 1:
            for x in range(channels, stride):
                line[x] = (line[x] + line[x - channels]) & 255
        elif filter_type == 2:
            for x in range(stride):
                line[x] = (line[x] + prev[x]) & 255
        elif filter_type == 3:
            for x in range(stride):
                left = line[x - channels] if x >= channels else 0
                line[x] = (line[x] + ((left + prev[x]) >> 1)) & 255
        elif filter_type == 4:
            for x in range(stride):
                left = line[x - channels] if x >= channels else 0
                up = prev[x]
                corner = prev[x - channels] if x >= channels else 0
                estimate = left + up - corner
                pa, pb, pc = abs(estimate - left), abs(estimate - up), abs(estimate - corner)
                predictor = left if (pa <= pb and pa <= pc) else (up if pb <= pc else corner)
                line[x] = (line[x] + predictor) & 255
        out[y * stride : (y + 1) * stride] = line
        prev = line
    return width, height, channels, bytes(out)


def measure_png(path: Path) -> ImageStats:
    """Compute luminance and colour-distribution statistics for a PNG file.

    RGBA pixels are composited over white first: a transparent pixel is
    background, and its hidden RGB values must not make an empty render look
    like a picture.
    """
    width, height, channels, pixels = read_png(path)
    total = width * height
    step = max(1, total // SAMPLE_PIXELS)
    shift = 8 - QUANT_BITS
    luminance: list[int] = []
    buckets: Counter[int] = Counter()
    for index in range(0, total, step):
        offset = index * channels
        red, green, blue = pixels[offset], pixels[offset + 1], pixels[offset + 2]
        if channels == 4:
            alpha = pixels[offset + 3]
            if alpha != 255:
                red = (red * alpha + 255 * (255 - alpha)) // 255
                green = (green * alpha + 255 * (255 - alpha)) // 255
                blue = (blue * alpha + 255 * (255 - alpha)) // 255
        luminance.append((red * 299 + green * 587 + blue * 114) // 1000)
        buckets[
            ((red >> shift) << (2 * QUANT_BITS))
            | ((green >> shift) << QUANT_BITS)
            | (blue >> shift)
        ] += 1
    count = len(luminance)
    mean = sum(luminance) / count
    variance = sum((value - mean) ** 2 for value in luminance) / count
    dark = sum(1 for value in luminance if value < DARK_LEVEL) / count
    tones = len({luminance[i] for i in range(0, count, max(1, count // 3000))})
    dominant = buckets.most_common(1)[0][1] / count if buckets else 0.0
    return ImageStats(
        width=width,
        height=height,
        mean=mean,
        sd=variance**0.5,
        dark_pct=dark * 100,
        tones=tones,
        dominant_pct=dominant * 100,
        colors=len(buckets),
    )
