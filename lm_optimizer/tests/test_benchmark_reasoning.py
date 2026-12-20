"""Regression: reasoning models must not be reported as empty generations."""

from lm_optimizer.services.benchmark import BenchmarkService


def test_extract_response_falls_back_to_reasoning_content():
    response = {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "reasoning_content": "Thinking Process: the answer is 42.",
                }
            }
        ],
        "usage": {"prompt_tokens": 5, "completion_tokens": 9},
        "_stats": {"completion_tokens": 9},
    }
    usage, text, stats = BenchmarkService._extract_response(response)
    assert usage["completion_tokens"] == 9
    assert text.startswith("Thinking Process")
    assert stats["completion_tokens"] == 9


def test_extract_response_prefers_content():
    response = {
        "choices": [{"message": {"role": "assistant", "content": "answer", "reasoning_content": "trace"}}],
        "usage": {},
    }
    _usage, text, _stats = BenchmarkService._extract_response(response)
    assert text == "answer"
