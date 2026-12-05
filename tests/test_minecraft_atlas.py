"""The embedded Minecraft atlas must be the expected, intact PNG."""

import base64
import hashlib

from lm_optimizer.services.sandbox_lab import MINECRAFT_ATLAS_BASE64


def test_atlas_is_the_expected_png():
    data = base64.b64decode(MINECRAFT_ATLAS_BASE64)
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(data) == 3714
    assert (
        hashlib.sha256(data).hexdigest()
        == "908b28675eef7263acd751824111e28d9f84e384b7eecee56097e129bbe9735f"
    )
