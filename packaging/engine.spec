# PyInstaller recipe of the packaged engine: one folder, no Python needed.
#
#   python -m PyInstaller --noconfirm --distpath dist --workpath build/engine packaging/engine.spec
#
# Result: dist/engine/llmoptimiser-engine[.exe]

import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).parent  # noqa: F821 - provided by PyInstaller


def tree(folder: str, skip: tuple[str, ...] = ()) -> list[tuple[str, str]]:
    """Every file of a shipped folder, without caches and local leftovers."""
    files = []
    for path in sorted((ROOT / folder).rglob("*")):
        inside = path.relative_to(ROOT)
        if path.is_file() and "__pycache__" not in inside.parts and path.suffix not in skip:
            files.append((str(path), str(inside.parent)))
    return files


datas = [
    *tree("lm_optimizer/ui"),
    *tree("benchmarks", skip=(".pyc", ".blend", ".blend1", ".log")),
    *tree("skills"),
    *tree("prompts"),
    (str(ROOT / "tools" / "generate_scoreboard.py"), "tools"),
    (str(ROOT / "LICENSE"), "."),
]

# Generated code is checked with the bundled interpreter. It may import any
# ordinary standard module, which the import scanner cannot know in advance.
SKIPPED = {
    "antigravity", "ensurepip", "idlelib", "lib2to3", "pip", "pydoc_data", "test", "this",
    "tkinter", "turtle", "turtledemo", "venv",
}
standard = [
    name for name in sys.stdlib_module_names if not name.startswith("_") and name not in SKIPPED
]

analysis = Analysis(  # noqa: F821
    [str(ROOT / "packaging" / "engine_main.py")],
    pathex=[str(ROOT)],
    datas=datas,
    hiddenimports=[
        *collect_submodules("lm_optimizer", filter=lambda name: ".tests" not in name),
        *collect_submodules("uvicorn"),
        *collect_submodules("websockets"),
        *standard,
    ],
    excludes=[*sorted(SKIPPED - {"this", "antigravity"}), "pytest", "setuptools", "wheel"],
    noarchive=False,
)


def version_resource():
    """Name, maker and version in the file properties; files without them look suspicious."""
    if sys.platform != "win32":
        return None
    import re

    from PyInstaller.utils.win32 import versioninfo as info

    source = (ROOT / "lm_optimizer" / "__init__.py").read_text(encoding="utf-8")
    version = re.search(r'__version__ = "(.*?)"', source).group(1)
    numbers = tuple(int(part) for part in version.split(".")[:3]) + (0,)
    texts = {
        "CompanyName": "LLMOptimiser project",
        "FileDescription": "LLMOptimiser engine",
        "FileVersion": version,
        "InternalName": "llmoptimiser-engine",
        "LegalCopyright": "MIT License",
        "OriginalFilename": "llmoptimiser-engine.exe",
        "ProductName": "LLMOptimiser",
        "ProductVersion": version,
    }
    return info.VSVersionInfo(
        ffi=info.FixedFileInfo(filevers=numbers, prodvers=numbers),
        kids=[
            info.StringFileInfo(
                [info.StringTable("040904B0", [info.StringStruct(*item) for item in texts.items()])]
            ),
            info.VarFileInfo([info.VarStruct("Translation", [1033, 1200])]),
        ],
    )


pyz = PYZ(analysis.pure)  # noqa: F821
exe = EXE(  # noqa: F821
    pyz,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="llmoptimiser-engine",
    icon=str(ROOT / "assets" / "llmoptimiser.ico") if sys.platform == "win32" else None,
    version=version_resource(),
    console=True,
    upx=False,
)
COLLECT(exe, analysis.binaries, analysis.datas, name="engine", upx=False)  # noqa: F821
