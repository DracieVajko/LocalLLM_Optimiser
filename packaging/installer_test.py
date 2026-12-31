"""Install LLMOptimiser with its Windows installer, start it and uninstall it.

    python packaging/installer_test.py <setup.exe> <version>

It uses the real place and Start menu entry of the current user, so it refuses
to run where LLMOptimiser is already installed that way.
"""

import os
import subprocess
import sys
import time
from pathlib import Path

SILENT = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]


def wait_until_gone(path: Path) -> bool:
    for _ in range(60):
        if not path.exists():
            return True
        time.sleep(0.5)
    return False


def main(setup: str, version: str) -> None:
    app = Path(os.environ["LOCALAPPDATA"]) / "Programs" / "LLMOptimiser"
    entry = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/LLMOptimiser.lnk"
    if app.exists() or entry.exists():
        raise SystemExit("LLMOptimiser is already installed for this user")
    subprocess.run([str(Path(setup).resolve()), *SILENT], check=True, timeout=300)
    assert (app / "RELEASE_VERSION").read_text().strip() == version
    assert entry.is_file(), "no Start menu entry"
    smoke_test = Path(__file__).with_name("smoke_test.py")
    engine = app / "engine" / "llmoptimiser-engine.exe"
    subprocess.run([sys.executable, str(smoke_test), str(engine), version], check=True)

    # What an update leaves behind must go too, files of the user must stay.
    (app / "engine" / "added-by-an-update.txt").write_text("new")
    (app / "LLMOptimiser.exe.old").write_text("old")
    mine = app / "mine.txt"
    mine.write_text("mine")
    subprocess.run([str(app / "unins000.exe"), *SILENT], check=True, timeout=300)
    assert wait_until_gone(app / "unins000.exe"), "the uninstaller stayed"
    assert [path.name for path in app.iterdir()] == ["mine.txt"]
    assert not entry.exists(), "the Start menu entry stayed"
    mine.unlink()
    app.rmdir()
    print(f"OK: the installer of {version} installs, starts and uninstalls")


if __name__ == "__main__":
    main(*sys.argv[1:])
