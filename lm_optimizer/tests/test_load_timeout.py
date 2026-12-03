"""Load-response budget guard.

LM Studio cancels a load when its HTTP client disconnects; the cancelled load
is then retried with a default config and can fail with ``Engine protocol
startup was aborted``. On 2026-12-03 a 163 s Flint load was cut at 30 s, which
produced exactly that failure. The response budget must therefore exceed the
load budget.
"""

from lm_optimizer.services.host import lm_studio


def test_load_response_timeout_covers_the_load_budget():
    assert lm_studio.LOAD_RESPONSE_TIMEOUT_S > lm_studio.LOAD_TIMEOUT_S
