"""Entry point of the packaged engine (no Python installation needed).

The bundle contains one interpreter. Parts of the program start a second Python
process with ``sys.executable``; in the bundle that is this file, so it accepts
the same few forms the real interpreter would:

* ``llmoptimiser-engine web``              start the engine for the window or a browser
* ``llmoptimiser-engine -m lm_optimizer …``  what the scheduler and lab tools call
* ``llmoptimiser-engine [-I] script.py …``   isolated check of generated code
* ``llmoptimiser-engine [-I] -c "code" …``   small helper scripts
* anything else                            the command line of the program
"""

from __future__ import annotations

import multiprocessing
import runpy
import sys


def _run_code(arguments: list[str]) -> None:
    sys.argv = ["-c", *arguments[1:]]
    exec(compile(arguments[0], "<string>", "exec"), {"__name__": "__main__"})  # noqa: S102


def _run_script(arguments: list[str]) -> None:
    sys.argv = arguments
    runpy.run_path(arguments[0], run_name="__main__")


def main() -> None:
    multiprocessing.freeze_support()
    arguments = sys.argv[1:]
    while arguments and arguments[0] in {"-I", "-u", "-B", "-E", "-s"}:
        arguments = arguments[1:]
    if arguments and arguments[0] == "-c" and len(arguments) > 1:
        _run_code(arguments[1:])
        return
    if arguments and arguments[0].endswith(".py"):
        _run_script(arguments)
        return
    if arguments and arguments[0] == "-m" and len(arguments) > 1:
        module, arguments = arguments[1], arguments[2:]
        if module == "lm_optimizer.web_main":
            arguments = ["web"]
        elif module not in {"lm_optimizer", "lm_optimizer.cli.main"}:
            raise SystemExit(f"The packaged engine has no module {module!r}.")
    if arguments and arguments[0] == "web":
        from lm_optimizer.web_main import main as web_main

        web_main()
        return
    from lm_optimizer.cli.main import app

    sys.argv = ["llmoptimiser-engine", *arguments]
    app()


if __name__ == "__main__":
    main()
