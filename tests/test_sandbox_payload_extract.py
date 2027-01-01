"""Tests for sandbox artifact payload extraction (reasoning preamble removal)."""

from __future__ import annotations

from lm_optimizer.services.sandbox_runner import extract_payload


def test_js_strips_reasoning_preamble():
    text = (
        "We need answer user's request. Need produce final output ONLY single "
        "JavaScript module.\n\n"
        "export function createScene({ THREE, random }) {\n"
        "  return new THREE.Group();\n"
        "}\n"
    )
    out = extract_payload(text, "scene.js")
    assert out.startswith("export function createScene")


def test_js_strips_markdown_fences():
    text = "```js\nexport function createScene({ THREE }) {\n  return new THREE.Group();\n}\n```\n"
    out = extract_payload(text, "scene.js")
    assert "```" not in out
    assert out.startswith("export function createScene")


def test_html_starts_at_doctype():
    text = "Requirements:\n- self contained\n\n<!DOCTYPE html>\n<html><body></body></html>"
    out = extract_payload(text, "index.html")
    assert out.startswith("<!DOCTYPE html>")


def test_python_starts_at_import():
    text = "Let me plan the scene.\n\nimport bpy\n\nbpy.ops.mesh.primitive_cube_add()"
    out = extract_payload(text, "build_scene.py")
    assert out.startswith("import bpy")


def test_json_extracts_object():
    text = 'Here is the JSON:\n{"a": 1, "b": [2, 3]}\nDone.'
    out = extract_payload(text, "data.json")
    assert out.startswith("{") and out.endswith("}")


def test_text_artifact_unchanged():
    text = "Dear team,\n\nHere is the summary.\n"
    assert extract_payload(text, "email.txt") == text


def test_email_may_start_with_first_person_prose():
    """The prose trimmer is task-named and must not touch a real email."""
    text = "I need to follow up on the launch. Let me know if Friday works.\n"
    assert extract_payload(text, "email.txt") == text


def test_reasoning_only_text_becomes_empty():
    """A planning trace with no answer is not a scorable artifact."""
    text = (
        "We need answer the question. The user wants three sections. "
        "Let me think about the format. I need to be careful.\n\n"
        "The prompt asks for headings. We should use Markdown. "
        "Let me go through the sources. I need to answer each question.\n"
    )
    assert extract_payload(text, "output.txt") == ""


def test_text_reasoning_preamble_is_removed_but_answer_kept():
    text = (
        "We need answer. The user wants a review. Let me analyze the code. "
        "I need to find every issue.\n\n"
        "## Command Injection\n\nUse subprocess with an argument list.\n"
    )
    out = extract_payload(text, "review.txt")
    assert out.startswith("## Command Injection")


def test_vision_reasoning_preamble_is_removed():
    text = (
        "We need answer image counting. The user wants a description. "
        "Let me think about the coins. I need to count carefully.\n\n"
        "The image shows twelve coins arranged in a 3x4 grid.\n"
    )
    out = extract_payload(text, "description.txt")
    assert out.startswith("The image shows twelve coins")


def test_code_already_clean_is_unchanged():
    text = "export function createScene({ THREE }) {\n  return new THREE.Group();\n}\n"
    assert extract_payload(text, "scene.js") == text


def test_web_search_accepts_real_python_without_fence():
    """The artifact has no markdown fence (the runner strips them), so the
    is_python_code check must accept real code rather than '```python'."""
    from lm_optimizer.services.sandbox_lab import WEB_SEARCH_TASK, score_attempt

    # Scoring helper still covered after web_search was removed from the
    # active registry during task consolidation.
    task = WEB_SEARCH_TASK
    code = (
        "import requests\n"
        "from bs4 import BeautifulSoup\n"
        "QUERIES = ['a']\n"
        "def search():\n"
        "    try:\n"
        "        r = requests.get('https://example.com', timeout=10,\n"
        "                         headers={'User-Agent': 'bp'})\n"
        "        soup = BeautifulSoup(r.text, 'html.parser')\n"
        "        print(soup.get_text())\n"
        "    except Exception:\n"
        "        print('findings: none')\n"
    )
    score, failing, critical = score_attempt(task, {"web_search.py": code})
    assert "is_python_code" not in [check.name for check in failing]
    assert "is_python_code" not in [check.name for check in critical]
    assert score > 0.9


def test_web_search_rejects_prose_without_fence():
    from lm_optimizer.services.sandbox_lab import WEB_SEARCH_TASK, score_attempt

    task = WEB_SEARCH_TASK
    score, failing, critical = score_attempt(
        task, {"web_search.py": "Here is the plan: search, fetch, parse."}
    )
    assert "is_python_code" in [check.name for check in critical]
    assert score < 0.9


def test_words_around_the_code_never_reach_the_file():
    page = "<!DOCTYPE html>\n<html><body>x</body></html>"
    answer = "Here it is:\n```html\n" + page + "\n```\n\n### Features\n1. **Pretty**\n"
    assert extract_payload(answer, "index.html").strip() == page
    for name, lang, code in (
        ("model.py", "python", "import math\npart = 1"),
        ("part.sculta", "", 'units("mm")\npart = box(1, 2, 3)'),
    ):
        answer = f"Install it:\n```bash\npip\n```\nThen:\n```{lang}\n{code}\n```\nIt makes a box.\n"
        assert extract_payload(answer, name).strip() == code
