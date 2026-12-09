"""Start a private Blender MCP server for the benchmark run.

The add-on is off by default at startup, so the harness owns its own Blender
process instead of borrowing the user's: this script enables the add-on and
starts the socket server through its operator. It must run in a GUI Blender -
the add-on refuses background mode because commands are drained by a main
thread timer that only runs with a window loop.
"""

from pathlib import Path

import addon_utils
import bpy

LOG = Path(r"C:\Users\DracieVajko\Downloads\PC_Commands\AI\LM_Studio_Optimiser\results\blender_mcp_owner.log")


def log(message: str) -> None:
    with LOG.open("a", encoding="utf-8") as handle:
        handle.write(message + "\n")


LOG.write_text("", encoding="utf-8")
addon_utils.enable("blender_mcp", default_set=True)
bpy.ops.blendermcp.start_server()
server = getattr(bpy.types, "blendermcp_server", None)
log(
    f"running={getattr(server, 'running', None)} "
    f"port={getattr(server, 'port', None)} "
    f"background={bpy.app.background}"
)
