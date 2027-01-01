"""Stored answers are judged again after a scoring change."""

import json

from lm_optimizer.scoring.version import SCORING_VERSION
from lm_optimizer.services.rescore import rescore_history
from lm_optimizer.services.sandbox_lab import SANDBOX_TASKS, score_attempt

GOOD = (
    "1. dieťaťa\n2. mestami\n3. ran\n4. goes\n5. des Kindes\n6. je suis allé\n7. he hablado\n"
    "8. sono andato\n9. книги\n10. 本\n11. 食べた\n12. كتب"
)


def _run(tmp_path, name, task, text, **extra):
    folder = tmp_path / name
    folder.mkdir()
    (folder / "model_output.txt").write_text(f"===== attempt 0 =====\n{text}\n", encoding="utf-8")
    (folder / "debug.json").write_text(
        json.dumps(
            {"attempts": [{"score": 0.0, "failing": ["x"], "stderr_tail": extra.pop("stderr", "")}]}
        ),
        encoding="utf-8",
    )
    return {
        "ts": name,
        "model": "m",
        "task": task,
        "status": "measured",
        "final_score": 0.0,
        "final_success": False,
        "scoring_version": 9,
        "workdir": str(folder),
        **extra,
    }


def test_one_wrong_word_costs_its_share_not_everything():
    score, failing, critical = score_attempt(
        SANDBOX_TASKS["language_puzzle"], {"language.txt": GOOD.replace("he hablado", "hablé")}
    )
    assert [check.name for check in failing] == ["answer_hablar"]
    assert not critical
    assert 0.9 < score < 1.0


def test_bold_text_is_read_like_plain_text():
    task = SANDBOX_TASKS["vision_objects_living_room"]
    _, failing, _ = score_attempt(
        task, {task.artifacts[0]: "There are **three** dogs in the living room."}
    )
    assert "counts_three_dogs" not in [check.name for check in failing]


def test_a_right_answer_in_other_words_counts():
    penrose = SANDBOX_TASKS["vision_logic_penrose_triangle"]
    _, failing, critical = score_attempt(
        penrose, {penrose.artifacts[0]: "**No.** The object is a geometric impossibility, a Penrose triangle."}
    )
    assert not critical
    # The paper itself says CETRIZINE.
    recipe = SANDBOX_TASKS["vision_ocr_prescription"]
    _, failing, _ = score_attempt(recipe, {recipe.artifacts[0]: "TAB CETRIZINE 10mg once a day"})
    assert "reads_cetirizine" not in [check.name for check in failing]


def test_history_is_judged_again_and_kept(tmp_path):
    rows = [
        _run(tmp_path, "a", "language_puzzle", GOOD),
        _run(
            tmp_path, "b", "cad_text_plate", "x", stderr="'sculta' is not recognized as an internal"
        ),
        _run(tmp_path, "c", "minecraft_world", "<html></html>"),
        _run(tmp_path, "d", "language_puzzle", GOOD, scoring_version=8),
    ]
    path = tmp_path / "sandbox_runs.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    before = path.read_text(encoding="utf-8")

    assert len(rescore_history(path, write=False)) == 2
    assert path.read_text(encoding="utf-8") == before

    rescore_history(path)
    a, b, c, d = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert (a["final_score"], a["final_success"], a["before_rescore"]["final_score"]) == (
        1.0,
        True,
        0.0,
    )
    assert (b["status"], b["final_score"]) == ("not_measured", None)
    assert (c["final_score"], c["scoring_version"]) == (0.0, SCORING_VERSION)
    assert d["scoring_version"] == 8
    assert [
        p.read_text(encoding="utf-8") for p in tmp_path.glob("sandbox_runs.before-*.jsonl")
    ] == [before]
    assert rescore_history(path) == []


def test_the_best_attempt_of_a_stored_world_counts(tmp_path):
    world = (
        "<!DOCTYPE html><html><script src='three.min.js'></script><script>"
        "const ATLAS_URI = '__MINECRAFT_ATLAS_URI__'; {} </script></html>"
    )
    row = _run(tmp_path, "w", "minecraft_world", world.format("let first = 1;"), scoring_version=10)
    folder = tmp_path / "w"
    with (folder / "model_output.txt").open("a", encoding="utf-8") as file:
        file.write(f"===== attempt 1 =====\n{world.format('let second = 1;')}\n")
    attempts = [{"score": 0.3, "failing": []}, {"score": 0.0, "failing": ["renders_content"]}]
    (folder / "debug.json").write_text(json.dumps({"attempts": attempts}), encoding="utf-8")
    (folder / "index.html").write_text("second", encoding="utf-8")
    path = tmp_path / "sandbox_runs.jsonl"
    path.write_text(json.dumps(row) + "\n", encoding="utf-8")

    rescore_history(path)
    new = json.loads(path.read_text(encoding="utf-8"))
    assert new["final_score"] == new["best_score"] == new["first_pass_score"]
    assert new["repair_count"] == 1 and "renders_content" not in new["critical_failures"]
    assert "let first" in (folder / "index.html").read_text(encoding="utf-8")
