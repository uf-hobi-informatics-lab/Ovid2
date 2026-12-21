"""Contract: the voice sidecar (``ovid2.voice``) is an isolated executor-tier service.

* ``ovid2.web`` and ``ovid2.mcp`` never import ``ovid2.voice`` or a speech
  library — the web tier reaches speech only over loopback HTTP
  (``web/services/voice_svc.py`` → ``python -m ovid2.voice serve``).
* ``ovid2.voice`` never imports the web tier, the pipeline core, drivers or
  connections: it holds no credentials and touches no data stores.
* Speech libraries (``faster_whisper``, ``kokoro_onnx``, ``onnxruntime``,
  ``av``, ``soundfile``, ``ctranslate2``) are imported only under
  ``ovid2.voice``.
* ``ovid2.voice`` writes no audio to disk: no ``tempfile`` / ``open(..., "w")``
  outside the model download module.

Static and dynamic (``importlib.import_module``) imports are both checked
through :mod:`tests.contract._ast_utils`.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.contract._ast_utils import dynamic_imports, iter_imports

_SPEECH_LIBS: tuple[str, ...] = (
    "faster_whisper",
    "kokoro_onnx",
    "onnxruntime",
    "ctranslate2",
    "av",
    "soundfile",
    "phonemizer",
    "espeakng_loader",
)
_VOICE_FORBIDDEN: tuple[str, ...] = (
    "ovid2.web",
    "ovid2.mcp",
    "ovid2.core",
    "ovid2.drivers",
    "ovid2.connections",
    "ovid2.llm",
)
# The one voice module that may write files: model downloads (never audio).
_DISK_WRITERS: frozenset[str] = frozenset({"voice/models.py"})


def _matches(module: str, roots: tuple[str, ...]) -> bool:
    return any(module == r or module.startswith(r + ".") for r in roots)


def _package_of(src_root: Path, py: Path) -> str:
    rel = py.relative_to(src_root.parent).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts.pop()
    else:
        parts = parts[:-1]
    return ".".join(parts)


def _modules(src_root: Path, py: Path) -> Iterator[tuple[int, str]]:
    tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
    for ref in iter_imports(tree, package=_package_of(src_root, py)):
        yield ref.lineno, ref.module
    for dyn in dynamic_imports(tree):
        yield dyn.lineno, dyn.module if dyn.module is not None else "<dynamic>"


def _offenders(src_root: Path, files: list[Path], roots: tuple[str, ...]) -> list[str]:
    return [
        f"{py.relative_to(src_root)}:{line} imports {mod}"
        for py in files
        for line, mod in _modules(src_root, py)
        if _matches(mod, roots)
    ]


@pytest.mark.contract
@pytest.mark.parametrize("tier", ["web", "mcp"])
def test_tier_does_not_import_voice(src_root: Path, tier: str) -> None:
    """``ovid2.web`` / ``ovid2.mcp`` never import the sidecar or a speech library."""
    files = sorted((src_root / tier).rglob("*.py"))
    offenders = _offenders(src_root, files, ("ovid2.voice", *_SPEECH_LIBS))
    assert not offenders, "voice is a loopback HTTP sidecar:\n" + "\n".join(offenders)


@pytest.mark.contract
def test_voice_does_not_import_other_tiers(src_root: Path) -> None:
    """``ovid2.voice`` never imports web / mcp / core / drivers / connections / llm."""
    files = sorted((src_root / "voice").rglob("*.py"))
    assert files, "src/ovid2/voice/ is missing"
    offenders = _offenders(src_root, files, _VOICE_FORBIDDEN)
    dynamic = [
        f"{py.relative_to(src_root)}:{line} non-literal dynamic import"
        for py in files
        for line, mod in _modules(src_root, py)
        if mod == "<dynamic>"
    ]
    assert not offenders + dynamic, "\n".join(offenders + dynamic)


@pytest.mark.contract
def test_speech_libraries_only_under_voice(src_root: Path) -> None:
    """Speech libraries are imported only inside ``ovid2.voice``."""
    files = [
        py for py in sorted(src_root.rglob("*.py")) if py.relative_to(src_root).parts[0] != "voice"
    ]
    offenders = _offenders(src_root, files, _SPEECH_LIBS)
    assert not offenders, "speech libraries belong to ovid2.voice:\n" + "\n".join(offenders)


@pytest.mark.contract
def test_voice_speech_imports_are_lazy(src_root: Path) -> None:
    """Speech libraries load inside functions, so ``import ovid2.voice.*`` stays cheap."""
    offenders: list[str] = []
    for py in sorted((src_root / "voice").rglob("*.py")):
        tree = ast.parse(py.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.Import | ast.ImportFrom):
                names = (
                    [a.name for a in node.names]
                    if isinstance(node, ast.Import)
                    else [node.module or ""]
                )
                offenders.extend(
                    f"{py.relative_to(src_root)}:{node.lineno} top-level import {n}"
                    for n in names
                    if _matches(n, (*_SPEECH_LIBS, "huggingface_hub", "uvicorn", "numpy"))
                )
    assert not offenders, "\n".join(offenders)


@pytest.mark.contract
def test_voice_writes_no_audio_to_disk(src_root: Path) -> None:
    """No temp files and no file writes in ``ovid2.voice`` outside the model fetcher."""
    offenders: list[str] = []
    for py in sorted((src_root / "voice").rglob("*.py")):
        rel = str(py.relative_to(src_root))
        if rel in _DISK_WRITERS:
            continue
        tree = ast.parse(py.read_text(encoding="utf-8"))
        offenders.extend(
            f"{rel}:{line} imports {mod}"
            for line, mod in _modules(src_root, py)
            if _matches(mod, ("tempfile", "shutil"))
        )
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if name in {"write_bytes", "write_text", "NamedTemporaryFile", "mkstemp"}:
                offenders.append(f"{rel}:{node.lineno} calls {name}")
            if name == "open":
                modes = [*node.args[1:2], *(k.value for k in node.keywords if k.arg == "mode")]
                if any(
                    isinstance(m, ast.Constant) and set(str(m.value)) & set("wax+") for m in modes
                ):
                    offenders.append(f"{rel}:{node.lineno} opens a file for writing")
    assert not offenders, "audio stays in memory:\n" + "\n".join(offenders)
