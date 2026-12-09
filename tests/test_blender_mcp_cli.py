
def test_custom_prompt_keeps_the_mcp_protocol_header():
    """A one-off brief must not drop the MCP protocol the task runs under."""
    from lm_optimizer.cli.lab import _apply_custom_prompt
    from lm_optimizer.services.sandbox_lab import SANDBOX_TASKS, mcp_variant

    task = mcp_variant(SANDBOX_TASKS["blender_product"], "mcp")
    out = _apply_custom_prompt(task, "Build a windmill on a small hill.")

    assert out.prompt.startswith("BLENDER MCP SESSION")
    assert out.prompt.endswith("Build a windmill on a small hill.")
    assert "wireless speaker" not in out.prompt.lower()
