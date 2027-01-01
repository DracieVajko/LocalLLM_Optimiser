"""A game is started and played before it is judged."""
import pytest

from lm_optimizer.services import html_shot, render_check
from lm_optimizer.services.sandbox_lab import SANDBOX_TASKS, build_repair_feedback

GAME = """<!DOCTYPE html><html><body style="margin:0"><canvas width="16" height="16"></canvas><canvas id="c" width="1280" height="900"></canvas>
<div id="menu" style="position:fixed;inset:0;background:#123"><h1>Isle</h1><button id="go">Click to play</button></div>
<script>
const start = document.getElementById('menu'); let on = false, n = 0; const g = c.getContext('2d');
go.onclick = () => { on = true; start.remove(); alert('Welcome');
  for (let i = 0; i < 400; i++) { g.fillStyle = `hsl(${i * 7},70%,50%)`; g.fillRect(i * 53 % 1280, i * 97 % 900, 90, 90); } };
addEventListener('mousedown', e => { if (on && !start.isConnected) { n++; BREAK } });
</script></body></html>"""


def _measure(tmp_path, body: str, play: bool = True):
    if html_shot.find_browser() is None:
        pytest.skip("no browser")
    page = tmp_path / "index.html"
    page.write_text(GAME.replace("BREAK", body), encoding="utf-8")
    return render_check.measure_html(page, wait_s=0.5, require="canvas", play=play)


def test_an_error_while_playing_is_seen(tmp_path):
    verdict = _measure(tmp_path, "world.remove(n);")
    assert verdict.ok  # the picture is taken in the game, behind the start screen
    assert "EXCEPTION" in verdict.detail and "world is not defined" in verdict.detail


def test_a_game_that_works_reports_nothing(tmp_path):
    verdict = _measure(tmp_path, "document.title = n;")
    assert verdict.ok and "console:" not in verdict.detail


def test_the_model_is_told_what_broke():
    task = SANDBOX_TASKS["minecraft_world"]
    check = next(c for c in task.checks if c.name == "plays_without_errors")
    from dataclasses import replace

    failed = replace(check, detail="sd=40 | console: EXCEPTION Uncaught TypeError: morphTargets")
    text = build_repair_feedback(task, 1, failing_checks=[failed])
    assert "started and played" in text and "morphTargets" in text
    assert "ATLAS" not in text
