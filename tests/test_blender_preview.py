"""A Blender preview must be judged on pixels, not on file size."""

import struct
import zlib

from lm_optimizer.services.sandbox_runner import judge_preview


def _png(path, rows):
    """Write a minimal 8-bit RGB PNG (no Pillow needed)."""
    height = len(rows)
    width = len(rows[0]) // 3
    raw = b"".join(b"\x00" + bytes(row) for row in rows)

    def chunk(kind, data):
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        )

    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )
    return path


def test_flat_grey_frame_is_rejected(tmp_path):
    # The real E4B render: one grey colour, sd ~0.
    rows = [[90, 90, 90] * 64 for _ in range(48)]
    path = _png(tmp_path / "grey.png", rows)
    ok, detail = judge_preview(path)
    assert ok is False
    assert "verdict=flat" in detail


def test_varied_scene_is_accepted(tmp_path):
    rows = []
    for y in range(48):
        row = []
        for x in range(64):
            row += [(x * 4) % 256, (y * 5) % 256, ((x + y) * 3) % 256]
        rows.append(row)
    path = _png(tmp_path / "scene.png", rows)
    ok, detail = judge_preview(path)
    assert ok is True
    assert "verdict=ok" in detail


def test_unreadable_file_is_a_clear_failure(tmp_path):
    path = tmp_path / "broken.png"
    path.write_bytes(b"not a png")
    ok, detail = judge_preview(path)
    assert ok is False
    assert "unreadable" in detail
