"""A repair corrects the model's own file, and a worse repair does not count."""

from dataclasses import replace

import pytest

from lm_optimizer.services.run_detail import split_attempts
from lm_optimizer.services.sandbox_lab import (
    MINECRAFT_ATLAS_BASE64,
    SANDBOX_TASKS,
    SELF_CHECKS,
    SandboxCheck,
    SandboxPolicy,
    SandboxTask,
    SandboxTaskKind,
    SelfCheck,
    postprocess_sandbox_output,
    previous_answer,
    score_attempt,
    what_the_page_shows,
    what_the_part_shows,
    with_retakes,
)
from lm_optimizer.services.sandbox_runner import SandboxRunner

TASK = SandboxTask(
    id="two_words",
    kind=SandboxTaskKind.RESEARCH,
    title="Two words",
    prompt="Write one and two.",
    checks=[SandboxCheck("one", "regex", "ONE"), SandboxCheck("two", "regex", "TWO")],
    max_repair_attempts=2,
    artifacts=("answer.txt",),
)


def _run(tmp_path, answers, **options):
    asked = []

    def generate(feedback):
        asked.append(feedback)
        answer = answers[len(asked) - 1]
        if isinstance(answer, Exception):
            raise answer
        return answer

    runner = SandboxRunner(
        task=TASK, policy=SandboxPolicy(workdir=tmp_path), workdir=tmp_path, **options
    )
    return runner.run(generate), asked


def test_a_repair_sees_its_previous_file(tmp_path):
    result, asked = _run(tmp_path, ["ONE only", "ONE TWO"])
    assert result.final_success and result.repair_count == 1
    assert asked[0] == ""
    assert "<previous_file>\nONE only\n</previous_file>" in asked[1]


def test_a_worse_repair_does_not_replace_the_better_file(tmp_path):
    result, _ = _run(tmp_path, ["ONE only", "nothing", "nothing"])
    assert result.final_score == 0.5 and result.penalized_score == 0.5
    assert result.repair_count == 2 and not result.final_success
    assert (tmp_path / "answer.txt").read_text(encoding="utf-8") == "ONE only"


def test_a_file_that_does_not_fit_is_left_out(tmp_path):
    _, asked = _run(tmp_path, ["ONE only", "ONE TWO"], context_length=1000)
    assert "previous_file" not in asked[1]
    _, asked = _run(tmp_path, ["ONE only", RuntimeError("context exceeded"), "ONE TWO"])
    assert "previous_file" in asked[1] and "previous_file" not in asked[2]


def test_the_model_never_gets_the_picture_data_back():
    shown = previous_answer(
        SANDBOX_TASKS["minecraft_world"],
        f'<html>const ATLAS_URI = "data:image/png;base64,{MINECRAFT_ATLAS_BASE64}"</html>',
    )
    assert "__MINECRAFT_ATLAS_URI__" in shown and "base64" not in shown


def _failing(task, text):
    task = SANDBOX_TASKS[task]
    return [check.name for check in score_attempt(task, {task.artifacts[0]: text})[1]]


def test_every_right_way_to_cut_out_a_tile_counts():
    for code in (
        "uvAttr.setXY(i, u, v);",
        "t.repeat.set(1/5, 1/4); t.offset.set(col/5, 1 - (row+1)/4);",
        "geometry.setAttribute('uv', x);",
        "ctx.drawImage(img, col * 16, row * 16, 16, 16, 0, 0, 16, 16); new THREE.CanvasTexture(c)",
    ):
        assert "applies_face_uvs" not in _failing("minecraft_world", code)
    whole = "new THREE.MeshLambertMaterial({map: atlasTexture, uv2: new THREE.Vector2(u, v)})"
    assert "applies_face_uvs" in _failing("minecraft_world", whole)
    whole = "ctx.drawImage(img, 0, 0); new THREE.CanvasTexture(c)"
    assert "applies_face_uvs" in _failing("minecraft_world", whole)


def test_textures_drawn_by_the_page_itself_count():
    own = "const g = c.getContext('2d'); g.fillRect(0, 0, 4, 4); new THREE.CanvasTexture(c)"
    for name in ("applies_face_uvs", "uses_texture_atlas"):
        assert name not in _failing("minecraft_world", own)


def test_every_start_sends_what_a_chat_sends():
    """Same room, same sampling, no skills: the app must not handicap a model."""
    from lm_optimizer.services.sandbox_lab import (
        THINKING_ROOM, mcp_task, sampling_temperature, with_thinking_room,
    )

    world = SANDBOX_TASKS["minecraft_world"]
    assert with_thinking_room(world, "off") is world
    assert with_thinking_room(world, "default").max_output_tokens == world.max_output_tokens + THINKING_ROOM
    assert world.max_output_tokens >= 20149  # the best world measured in the chat
    assert sampling_temperature("minecraft_world", "off") is None
    for task in SANDBOX_TASKS.values():
        if task.kind.value not in ("blender", "cad"):
            assert "skill" not in mcp_task(task).prompt.lower(), task.id


def test_a_cut_off_answer_is_finished_by_every_start():
    import asyncio

    from lm_optimizer.services.sandbox_runner import GeneratedText, finish_answer

    asked = []

    async def ask(prompt):
        asked.append(prompt)
        return GeneratedText("```html\n<p>b</p></html>", thinking="t2", stats={"total_output_tokens": 2})

    first = GeneratedText("<html><p>a</p>", thinking="t1", stats={"total_output_tokens": 3})
    whole = asyncio.run(finish_answer(first, ask, SANDBOX_TASKS["minecraft_world"]))
    assert whole == "<html><p>a</p><p>b</p></html>" and whole.thinking == "t1t2"
    assert len(asked) == 1 and "<html><p>a</p>" in asked[0]


def test_an_unset_temperature_is_left_to_the_server():
    import asyncio

    from lm_optimizer.services.host.unsloth import UnslothClient

    client, seen = UnslothClient.__new__(UnslothClient), []
    client.timeout, client._stream_unsupported = 60, False

    async def stream(model, body, timeout_s):
        seen.append(body)
        return {}

    client._stream_completion = stream
    for value in (None, 0.0):
        asyncio.run(client.chat_completion("m", "hi", temperature=value))
    assert "temperature" not in seen[0] and seen[1]["temperature"] == 0.0


def test_right_answers_in_other_words_count():
    assert "answer_andare" not in _failing("language_puzzle", "8. io sono andato")
    assert "sees_dislike_icon" not in _failing("vision_ui_confluence_page", "a thumbs-down hand")
    assert "sees_dislike_icon" in _failing("vision_ui_confluence_page", "a thumbs-up hand")
    assert "mentions_car" not in _failing("vision_dense_market_street", "a dark vehicle")
    for right in ("about 15 people", "15-18 visible people", "People: roughly 15", "fifteen people"):
        assert "many_people" not in _failing("vision_dense_market_street", right)
    for wrong in ("about 50 people", "150 people", "5 people", "dozens of people"):
        assert "many_people" in _failing("vision_dense_market_street", wrong)
    assert "not_a_corner_sofa" in _failing("vision_objects_living_room", "a sectional sofa")
    assert "not_a_corner_sofa" not in _failing("vision_objects_living_room", "a beige three-seat sofa")
    assert "reads_spending" not in _failing("vision_data_budget_chart", "Spending: -$3,100")
    assert "reads_spending" in _failing("vision_data_budget_chart", "Spending: -$3,500")
    apart = "Taxis: ~10-12\nPrivate Cars/Sedans: ~8-10"
    assert "counts_many_cars" not in _failing("vision_dense_city_traffic", apart)


def test_a_safe_command_in_a_variable_counts_and_a_shell_does_not():
    review = "security_code_review"
    command = 'cmd = ["tar", "-czf", target, name]\n'
    assert "fix_uses_subprocess" not in _failing(review, command + "subprocess.run(cmd, check=True)")
    for unsafe in ('os.system(" ".join(cmd))', "subprocess.run(cmd, shell=True)"):
        assert "fix_uses_subprocess" in _failing(review, command + unsafe)
    assert "fix_uses_parameterized" not in _failing(review, "DB.execute(query, (user_id,))")
    assert "fix_uses_parameterized" in _failing(review, "DB.execute(query)")


def _run_checked(tmp_path, retakes, answers):
    asked = []

    def generate(feedback):
        asked.append(feedback)
        return answers[len(asked) - 1]

    runner = SandboxRunner(
        task=with_retakes(TASK, retakes), policy=SandboxPolicy(workdir=tmp_path), workdir=tmp_path
    )
    return runner.run(generate), asked


def test_the_models_own_correction_is_not_a_retake(tmp_path):
    result, asked = _run_checked(tmp_path, "none", ["ONE only", "ONE TWO", "DONE"])
    assert result.final_success and result.first_pass_success and result.repair_count == 0
    assert result.attempts[0].self_corrections == 1 and len(result.attempts) == 1
    assert isinstance(asked[1], SelfCheck) and "ONE only" in asked[1]
    for hint in ("criteria", "score", "two", "regex"):  # nothing about how it is judged
        assert hint not in asked[1]
    saved = split_attempts((tmp_path / "model_output.txt").read_text(encoding="utf-8"))
    assert [(s["attempt"], s["check"], s["done"]) for s in saved] == [
        (0, 0, False), (0, 1, False), (0, 2, True),
    ]  # fmt: skip


def test_one_take_ends_when_the_model_says_done(tmp_path):
    result, asked = _run_checked(tmp_path, "none", ["ONE only", "DONE"])
    assert len(asked) == 2 and result.final_score == 0.5 and not result.final_success
    assert (tmp_path / "answer.txt").read_text(encoding="utf-8") == "ONE only"


def test_an_error_after_done_costs_a_retake(tmp_path):
    result, asked = _run_checked(tmp_path, "1", ["ONE only", "DONE", "ONE TWO", "DONE"])
    assert result.final_success and result.repair_count == 1 and not result.first_pass_success
    assert not isinstance(asked[2], SelfCheck) and "Failing acceptance" in asked[2]


def test_retakes_end_when_nothing_gets_better(tmp_path):
    result, _ = _run_checked(tmp_path, "improve", ["ONE", "DONE"] * 9)
    assert result.repair_count == 2 and result.final_score == 0.5


def test_a_self_check_never_goes_on_for_ever(tmp_path):
    result, asked = _run_checked(tmp_path, "none", [f"ONE {n}" for n in range(9)])
    assert len(asked) == 1 + SELF_CHECKS and result.attempts[0].self_corrections == SELF_CHECKS


def test_a_failed_self_check_keeps_the_work(tmp_path):
    def generate(feedback):
        if feedback:
            raise RuntimeError("context exceeded")
        return "ONE TWO"

    runner = SandboxRunner(
        task=with_retakes(TASK, "none"), policy=SandboxPolicy(workdir=tmp_path), workdir=tmp_path
    )
    assert runner.run(generate).final_success


def test_a_wrong_number_of_retakes_is_refused():
    for wrong in ("-1", "11", "many", "1.5"):
        with pytest.raises(ValueError):
            with_retakes(TASK, wrong)
    question = replace(TASK, max_repair_attempts=0)
    assert with_retakes(question, "5").max_repair_attempts == 0  # no guessing until it hits


def test_the_model_sees_what_a_person_sees():
    seen = what_the_page_shows(
        "sd=19 dominant=96% verdict=covered | console: EXCEPTION x is not defined at index.html:2",
        "<html>\n  x.go();\n</html>",
    )
    assert "nothing can be seen" in seen and "Line 2 is: x.go();" in seen
    assert "verdict" not in seen and "no errors" in what_the_page_shows("dominant=40%")


def test_a_page_that_asks_whether_the_atlas_arrived_starts():
    page = postprocess_sandbox_output(
        "minecraft_world",
        'const A = "__MINECRAFT_ATLAS_URI__"; if (A !== "__MINECRAFT_ATLAS_URI__") start();',
    )
    assert page.startswith('const A = "data:image/png') and 'A !== "__MINECRAFT' in page


@pytest.mark.parametrize("empty", ["", "```\n\n```"])
def test_an_empty_repair_does_not_erase_the_first_attempt(tmp_path, empty):
    result, asked = _run(tmp_path, ["ONE only", empty])
    assert len(asked) == 2
    assert result.status == "measured" and result.error == ""
    assert result.final_score == 0.5 and not result.final_success
    assert (tmp_path / "answer.txt").read_text(encoding="utf-8") == "ONE only"


def _box_stl(*boxes):
    """ASCII STL of closed boxes, each given as (low corner, high corner)."""
    faces = [(0, 2, 1), (1, 2, 3), (4, 5, 6), (5, 7, 6), (0, 1, 4), (1, 5, 4),
             (2, 6, 3), (3, 6, 7), (0, 4, 2), (2, 4, 6), (1, 3, 5), (3, 7, 5)]
    lines = ["solid t"]
    for box in boxes:
        corner = [[box[i >> axis & 1][axis] for axis in range(3)] for i in range(8)]
        for face in faces:
            lines += ["facet normal 0 0 0", "outer loop"]
            lines += ["vertex {} {} {}".format(*corner[i]) for i in face]
            lines += ["endloop", "endfacet"]
    return "\n".join([*lines, "endsolid t"])


def test_a_model_sees_its_part_like_a_person(tmp_path):
    plate, letter = ((0, 0, 0), (160, 40, 3)), ((0, 0, 4), (2, 2, 6))
    part = tmp_path / "part.stl"
    assert what_the_part_shows(part) == ""
    part.write_text(_box_stl(plate), encoding="utf-8")
    assert "one solid body: x 0.00..160.00 y 0.00..40.00 z 0.00..3.00" in what_the_part_shows(part)
    part.write_text(_box_stl(letter, plate), encoding="utf-8")
    seen = what_the_part_shows(part)
    assert "2 separate bodies" in seen and "z 0.00..3.00; x 0.00..2.00 y 0.00..2.00 z 4.00..6.00" in seen
