"""Blender MCP CLI must handle the no-apply status result."""

from lm_optimizer.cli import blender_mcp as cli


def test_status_without_apply_does_not_crash(monkeypatch, capsys) -> None:
    result = {
        "status": {"steps": [{"step": "blender", "status": "ok", "detail": "blender.exe"}]},
        "ready": True,
        "instructions": [],
        "config": {"mcpServers": {"blender": {"command": "uvx"}}},
        "apply": None,
    }
    monkeypatch.setattr(cli, "seamless_setup", lambda apply=False: result)

    cli.blender_mcp(apply=False)

    out = capsys.readouterr().out
    assert "Blender MCP status" in out
    assert "MCP config" in out
