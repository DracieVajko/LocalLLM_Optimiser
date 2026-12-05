"""HTML screenshot sandbox must not let model HTML reach loopback."""

from lm_optimizer.services import html_shot


def test_host_resolver_rules_do_not_allow_loopback():
    rules = html_shot.HOST_RESOLVER_RULES
    assert "127.0.0.1" not in rules
    assert "localhost" not in rules
    assert "~NOTFOUND" in rules
    assert "cdn.jsdelivr.net" in rules
