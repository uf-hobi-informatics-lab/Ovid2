"""The installer's questions, as data.

A question is asked only when the chosen deployment carries every flag in its
``needs`` — relevance comes from the deployment catalogue, never from a
deployment name — and, when it has one, its ``when`` condition holds for the
answers given so far (a follow-up to an earlier answer).
"""

from __future__ import annotations

import functools
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ovid2.installer import deployments

Answers = Mapping[str, Any]

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


@dataclass(frozen=True)
class Choice:
    """One option of a ``choice`` question.

    Attributes:
        value: The stored answer.
        label: Text shown.
        detail: Lines shown under the label.
        disabled: Why the option cannot be picked (empty = it can).
    """

    value: str
    label: str
    detail: tuple[str, ...] = ()
    disabled: str = ""


@dataclass(frozen=True)
class Question:
    """One question of the flow.

    Attributes:
        id: Key of the answer.
        step: Step heading the question belongs to.
        prompt: The question.
        kind: ``choice``, ``text`` or ``confirm``.
        help: Explanation shown on ``?``.
        help_key: Manual page with the long explanation.
        needs: Deployment flags that make the question relevant.
        when: Further condition on the answers so far (``None`` = always).
        choices: Options of a ``choice`` question.
        default: Default answer, computed from the answers so far.
        validate: Returns an error message, or ``None`` when the answer is fine.
        profile_path: Dotted profile path the answer is recorded under.
    """

    id: str
    step: str
    prompt: str
    kind: str
    help: str = ""
    help_key: str = "01-getting-started/install"
    needs: frozenset[str] = frozenset()
    when: Callable[[Answers], bool] | None = None
    choices: Callable[[Answers], tuple[Choice, ...]] | None = None
    default: Callable[[Answers], Any] | None = None
    validate: Callable[[Any, Answers], str | None] | None = None
    profile_path: str | None = None


def _deployment_choices(_answers: Answers) -> tuple[Choice, ...]:
    return tuple(
        Choice(
            value=spec.id,
            label=spec.label,
            detail=(spec.summary, "Needs: " + ", ".join(spec.needs)),
            disabled="" if spec.ready else "not available in this version yet",
        )
        for spec in deployments.DEPLOYMENTS
    )


def _check_deployment(value: Any, _answers: Answers) -> str | None:
    try:
        spec = deployments.get(str(value))
    except KeyError:
        return "Pick one of the listed deployment types."
    return None if spec.ready else f"'{spec.label}' is not available in this version yet."


def _default_name(answers: Answers) -> str:
    try:
        flags = deployments.get(str(answers.get("deployment"))).flags
    except KeyError:
        flags = frozenset()
    if "handoff_dev" in flags:
        return "dev"
    return "trial" if "samples" in flags else "main"


def _flags(answers: Answers) -> frozenset[str]:
    try:
        return deployments.get(str(answers.get("deployment"))).flags
    except KeyError:
        return frozenset()


def _check_name(value: Any, answers: Answers) -> str | None:
    if not _NAME_RE.match(str(value)):
        return (
            "Use lower-case letters, digits, '-' or '_' (at most 32, starting with a letter "
            "or digit)."
        )
    if "handoff_dev" in _flags(answers):
        from ovid2.cli import dev

        root = dev.instance_root(str(value))
        meta = dev.read_meta(root)
        # An instance whose guided set-up stopped half-way may be resumed.
        if meta and meta.get("setup") != "incomplete":
            return (
                f"A dev instance '{value}' already exists ({root}). Start it with "
                f"`ovid2 dev up {value}`, remove it with `ovid2 dev down {value} --purge`, "
                "or pick another name."
            )
    return None


# -- developer instance ------------------------------------------------------


def source_checkout() -> Path | None:
    """Return the Ovid2 source checkout the installer was started from, if any.

    ``install.sh`` exports ``OVID2_INSTALL_CHECKOUT``; otherwise an editable
    install is recognised by the ``pyproject.toml`` two levels above the
    package.
    """
    candidates: list[Path] = []
    exported = os.environ.get("OVID2_INSTALL_CHECKOUT", "").strip()
    if exported:
        candidates.append(Path(exported).expanduser())
    import ovid2

    candidates.append(Path(ovid2.__file__).resolve().parents[2])
    for candidate in candidates:
        if (candidate / "pyproject.toml").is_file() and (candidate / "src" / "ovid2").is_dir():
            return candidate
    return None


def checkout_python(checkout: Path) -> Path:
    """Return the interpreter of the checkout's own virtual environment."""
    return checkout / ".venv" / "bin" / "python"


def git_branch(checkout: Path) -> str:
    """Return the checked-out branch of ``checkout`` (empty when unknown)."""
    try:
        done = subprocess.run(
            ["git", "-C", str(checkout), "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def _code_choices(_answers: Answers) -> tuple[Choice, ...]:
    checkout = source_checkout()
    if checkout is None:
        mine = Choice(
            "checkout",
            "Your source checkout, editable",
            ("Run ./install.sh from inside an Ovid2 checkout to use this.",),
            disabled="no Ovid2 source checkout was found",
        )
    else:
        branch = git_branch(checkout)
        venv = checkout_python(checkout)
        mine = Choice(
            "checkout",
            "Your source checkout, editable",
            (
                f"{checkout}" + (f"  (branch {branch})" if branch else ""),
                f"Uses {venv}" if venv.exists() else f"Creates {venv.parent.parent} (pip -e)",
                "Edits to the code show up after `ovid2 dev restart`.",
            ),
        )
    return (
        mine,
        Choice(
            "installer",
            "The installer's own Python",
            (sys.executable, "A fixed copy of Ovid2: code changes need a reinstall."),
        ),
        Choice("other", "Another Python", ("Any interpreter that can import ovid2.",)),
    )


def _check_code(value: Any, _answers: Answers) -> str | None:
    if value == "checkout":
        return None if source_checkout() else "No Ovid2 source checkout was found."
    return None if value in {"installer", "other"} else "Pick one."


def _default_code(_answers: Answers) -> str:
    return "checkout" if source_checkout() else "installer"


def check_python(value: Any, _answers: Answers) -> str | None:
    """Return why ``value`` cannot run a dev instance, or ``None`` when it can."""
    path = Path(str(value)).expanduser()
    if not path.is_file() or not os.access(path, os.X_OK):
        return f"{path} is not an executable file."
    try:
        done = subprocess.run(
            [str(path), "-c", "import sys, ovid2; assert sys.version_info >= (3, 11)"],
            capture_output=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return f"Could not run {path}: {exc}"
    if done.returncode != 0:
        return f"{path} cannot import ovid2 (or is older than Python 3.11)."
    return None


def _material_choices(_answers: Answers) -> tuple[Choice, ...]:
    shared = os.environ.get("OVID2_MATERIAL_DIR", "")
    return (
        Choice(
            "own",
            "Its own, empty material folder",
            ("Inside the instance; add reference files there yourself.",),
        ),
        Choice(
            "shared",
            "A shared material folder",
            (
                "Read-only reference data (vocabularies, CDM files) shared with other "
                "instances" + (f"; now {shared}" if shared else "") + ".",
            ),
        ),
    )


def _check_dir(value: Any, _answers: Answers) -> str | None:
    path = Path(str(value)).expanduser()
    if not path.is_absolute():
        return "Give a full path."
    return None if path.is_dir() else f"The folder {path} does not exist."


@functools.lru_cache(maxsize=4)
def docker_image_exists(image: str) -> bool:
    """Tell whether ``image`` is present in the local Docker daemon (cached)."""
    docker = shutil.which("docker")
    if docker is None:
        return False
    try:
        done = subprocess.run(
            [docker, "image", "inspect", image], capture_output=True, timeout=20, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def _base_image() -> str:
    return os.environ.get("OVID2_DEV_BASE_IMAGE", "ovid2:latest")


def _dev_image_choices(_answers: Answers) -> tuple[Choice, ...]:
    base = _base_image()
    no_docker = "" if docker_available() else "Docker was not found on this machine"
    return (
        Choice(
            "tag",
            f"Copy {base}",
            ("A new tag of the existing image: instant, no rebuild.",),
            disabled=no_docker
            or ("" if docker_image_exists(base) else f"{base} is not on this machine"),
        ),
        Choice(
            "build",
            "Build it from the source now",
            ("Takes several minutes.",),
            disabled=no_docker or ("" if source_checkout() else "no source checkout to build from"),
        ),
        Choice(
            "later",
            "Later",
            ("Container runs need it; build it with the instance's command + `image build`.",),
        ),
    )


def _check_dev_image(value: Any, _answers: Answers) -> str | None:
    if value == "later":
        return None
    if value not in {"tag", "build"}:
        return "Pick one."
    if not docker_available():
        return "Docker was not found on this machine."
    if value == "build" and source_checkout() is None:
        return "No source checkout to build the image from; choose Later."
    if value == "tag" and not docker_image_exists(_base_image()):
        return f"{_base_image()} is not on this machine; build it or choose Later."
    return None


def _default_dev_image(_answers: Answers) -> str:
    return "tag" if docker_available() and docker_image_exists(_base_image()) else "later"


def _check_alias(value: Any, answers: Answers) -> str | None:
    from ovid2.cli import dev

    return dev.check_alias(str(value), str(answers.get("name", "")))


def docker_available() -> bool:
    """Tell whether a ``docker`` command is on the PATH."""
    return shutil.which("docker") is not None


def _location_choices(_answers: Answers) -> tuple[Choice, ...]:
    return (
        Choice(
            "account",
            "Your account",
            ("The standard place: ~/.config/ovid2 and ~/.local/state/ovid2.",),
        ),
        Choice(
            "folder",
            "A folder of its own",
            ("Everything under one directory; several installations can live side by side.",),
        ),
    )


def _check_root(value: Any, _answers: Answers) -> str | None:
    path = Path(str(value)).expanduser()
    if not path.is_absolute():
        return "Give a full path, for example ~/ovid2-main."
    if not path.parent.is_dir():
        return f"The folder {path.parent} does not exist."
    if path.exists() and not path.is_dir():
        return f"{path} is a file."
    return None


def _check_port(value: Any, _answers: Answers) -> str | None:
    text = str(value).strip()
    if not text.isdigit() or not 1024 <= int(text) <= 65535:
        return "Give a port number between 1024 and 65535."
    return None


def _exposure_choices(_answers: Answers) -> tuple[Choice, ...]:
    return (
        Choice(
            "local",
            "This machine only",
            ("Bound to 127.0.0.1. From another computer, use an SSH tunnel.",),
        ),
        Choice(
            "network",
            "Other computers on the network",
            ("Bound to every interface. Sign-in stays on; put TLS in front for real use.",),
        ),
    )


def _execution_choices(_answers: Answers) -> tuple[Choice, ...]:
    return (
        Choice(
            "inprocess",
            "In the worker's own process",
            ("Pipelines run on DuckDB with no Docker. Other run kinds are not available.",),
        ),
        Choice(
            "container",
            "In Docker containers",
            ("Every run kind and every engine. Needs the Ovid2 image.",),
            disabled="" if docker_available() else "Docker was not found on this machine",
        ),
    )


def _check_execution(value: Any, _answers: Answers) -> str | None:
    if value == "inprocess":
        return None
    if value != "container":
        return "Pick one of the listed ways to run jobs."
    return None if docker_available() else "Docker was not found on this machine."


def _image_choices(_answers: Answers) -> tuple[Choice, ...]:
    return (
        Choice("existing", "Use the image that is already here", ("ovid2:latest",)),
        Choice("build", "Build it now", ("Takes several minutes; needs the source checkout.",)),
        Choice("later", "Later", ("Run `ovid2 image build` before the first container run.",)),
    )


def _pack_ids() -> list[str]:
    try:
        from ovid2.packs import discovery
    except ImportError:
        return []
    return sorted(pack.id for pack in discovery.all_packs())


def _check_packs(value: Any, _answers: Answers) -> str | None:
    wanted = [item.strip() for item in str(value or "").split(",") if item.strip()]
    unknown = sorted(set(wanted) - set(_pack_ids()))
    if unknown:
        return f"Unknown pack(s): {', '.join(unknown)}. Available: {', '.join(_pack_ids()) or '—'}."
    return None


def _in_process(answers: Answers) -> bool:
    return bool(answers.get("execution", "inprocess") == "inprocess")


QUESTIONS: tuple[Question, ...] = (
    Question(
        id="deployment",
        step="Deployment",
        prompt="How do you want to set Ovid2 up?",
        kind="choice",
        help=(
            "A quick test is a complete Ovid2 in one folder that you can delete afterwards. "
            "The other types set Ovid2 up for real work."
        ),
        choices=_deployment_choices,
        default=lambda _a: "trial",
        validate=_check_deployment,
        profile_path="install.deployment",
    ),
    Question(
        id="name",
        step="Deployment",
        prompt="Name for this installation",
        kind="text",
        help="Names its folder and its settings profile. Several can exist side by side.",
        needs=frozenset({"named"}),
        default=_default_name,
        validate=_check_name,
    ),
    Question(
        id="code",
        step="Code",
        prompt="Which Ovid2 code should this instance run?",
        kind="choice",
        help=(
            "A dev instance runs the Python you pick here. Your checkout's own .venv with an "
            "editable install means your edits are what runs — restart the instance to load "
            "them. Several instances can each run a different checkout or branch."
        ),
        help_key="01-getting-started/dev-instances",
        needs=frozenset({"dev_setup"}),
        choices=_code_choices,
        default=_default_code,
        validate=_check_code,
    ),
    Question(
        id="python",
        step="Code",
        prompt="Path of the Python to use",
        kind="text",
        help="Any Python 3.11+ that can `import ovid2`, for example another clone's .venv.",
        help_key="01-getting-started/dev-instances",
        needs=frozenset({"dev_setup"}),
        when=lambda answers: answers.get("code") == "other",
        default=lambda _a: sys.executable,
        validate=check_python,
    ),
    Question(
        id="material",
        step="Data",
        prompt="Reference material (vocabularies, CDM files) for this instance",
        kind="choice",
        help=(
            "Material is read-only reference data. Sharing one folder between instances saves "
            "space; an own folder keeps the instance completely apart."
        ),
        help_key="01-getting-started/dev-instances",
        needs=frozenset({"dev_setup"}),
        choices=_material_choices,
        default=lambda _a: "shared" if os.environ.get("OVID2_MATERIAL_DIR") else "own",
        validate=lambda value, _a: None if value in {"own", "shared"} else "Pick one.",
    ),
    Question(
        id="material_dir",
        step="Data",
        prompt="Shared material folder",
        kind="text",
        help="An existing folder; the instance only reads it.",
        help_key="01-getting-started/dev-instances",
        needs=frozenset({"dev_setup"}),
        when=lambda answers: answers.get("material") == "shared",
        default=lambda _a: os.environ.get("OVID2_MATERIAL_DIR", ""),
        validate=_check_dir,
    ),
    Question(
        id="dev_image",
        step="Docker",
        prompt="Docker image for this instance's container runs",
        kind="choice",
        help=(
            "Each dev instance gets an image tag of its own (ovid2:dev-<you>-<name>), so "
            "rebuilding the image in one instance never changes another or production."
        ),
        help_key="01-getting-started/dev-instances",
        needs=frozenset({"dev_setup"}),
        choices=_dev_image_choices,
        default=_default_dev_image,
        validate=_check_dev_image,
    ),
    Question(
        id="mcp",
        step="Services",
        prompt="Also start the MCP server (for AI agents)?",
        kind="confirm",
        help=(
            "Runs Agent Ovid's MCP server on the port right after the web panel's. Leave it "
            "off unless you work on the agent tier; `ovid2 dev up NAME --mcp` adds it later."
        ),
        help_key="01-getting-started/dev-instances",
        needs=frozenset({"dev_setup"}),
        default=lambda _a: False,
    ),
    Question(
        id="alias",
        step="Command",
        prompt="Command to call Ovid2 for this instance",
        kind="text",
        help=(
            "A small script in ~/.local/bin that runs ovid2 already pointed at this instance: "
            "`ovid2-feat doctor`, `ovid2-feat etl …`. The plain `ovid2` command keeps working "
            "on your main installation, and each instance has a command of its own."
        ),
        help_key="01-getting-started/dev-instances",
        needs=frozenset({"alias"}),
        default=lambda answers: f"ovid2-{answers.get('name', 'dev')}",
        validate=_check_alias,
    ),
    Question(
        id="start_now",
        step="Start",
        prompt="Start the instance when the set-up is done?",
        kind="confirm",
        help="Starts the web panel and the job worker. You can start it later with `ovid2 dev up`.",
        help_key="01-getting-started/dev-instances",
        needs=frozenset({"dev_setup"}),
        default=lambda _a: True,
    ),
    Question(
        id="location",
        step="Where",
        prompt="Where should this installation live?",
        kind="choice",
        help=(
            "Your account is the standard place and what the manual assumes. A folder of its "
            "own keeps every file under one directory, which is easy to move or delete."
        ),
        help_key="08-operations/configuration",
        needs=frozenset({"paths"}),
        choices=_location_choices,
        default=lambda _a: "account",
        validate=lambda value, _a: None if value in {"account", "folder"} else "Pick one.",
    ),
    Question(
        id="root",
        step="Where",
        prompt="Folder for this installation",
        kind="text",
        help="Created when it does not exist. Its parent folder must exist.",
        help_key="08-operations/configuration",
        needs=frozenset({"paths"}),
        when=lambda answers: answers.get("location") == "folder",
        default=lambda answers: f"~/ovid2-{answers.get('name', 'main')}",
        validate=_check_root,
        profile_path="install.prefix",
    ),
    Question(
        id="service_user",
        step="Service",
        prompt="Account the services run as",
        kind="text",
        help=(
            "A system account with no login and no password, created when it does not exist. "
            "Add it to the docker group if jobs run in containers."
        ),
        help_key="08-operations/deployment",
        needs=frozenset({"services"}),
        default=lambda _a: "ovid2",
        validate=lambda value, _a: (
            None
            if _NAME_RE.match(str(value)) and str(value) != "root"
            else "Use a lower-case account name other than root."
        ),
        profile_path="install.service_user",
    ),
    Question(
        id="exposure",
        step="Network",
        prompt="Who should reach the web panel?",
        kind="choice",
        help=(
            "The installer always leaves sign-in on. Opening the panel to the network without "
            "sign-in is refused by Ovid2 itself."
        ),
        help_key="08-operations/auth",
        needs=frozenset({"network"}),
        choices=_exposure_choices,
        default=lambda _a: "local",
        validate=lambda value, _a: None if value in {"local", "network"} else "Pick one.",
    ),
    Question(
        id="port",
        step="Network",
        prompt="Port for the web panel",
        kind="text",
        help="Any free port between 1024 and 65535. The panel answers at http://<host>:<port>.",
        help_key="08-operations/deployment",
        needs=frozenset({"network"}),
        default=lambda _a: "8088",
        validate=_check_port,
    ),
    Question(
        id="execution",
        step="Running jobs",
        prompt="How should jobs run?",
        kind="choice",
        help=(
            "In-process needs nothing but Python and runs ETL pipelines on DuckDB. Containers "
            "run everything — health checks, analysis, copy and move, Spark — and need Docker."
        ),
        help_key="02-concepts/engines",
        needs=frozenset({"engines"}),
        choices=_execution_choices,
        default=lambda _a: "container" if docker_available() else "inprocess",
        validate=_check_execution,
    ),
    Question(
        id="image",
        step="Running jobs",
        prompt="The Ovid2 image for container runs",
        kind="choice",
        help="Container runs use the image ovid2:latest unless the settings name another.",
        help_key="01-getting-started/first-run-docker",
        needs=frozenset({"image"}),
        when=lambda answers: not _in_process(answers),
        choices=_image_choices,
        default=lambda _a: "existing",
        validate=lambda value, _a: None if value in {"existing", "build", "later"} else "Pick one.",
    ),
    Question(
        id="packs",
        step="Content",
        prompt="Domain packs to enable (comma-separated; empty for none)",
        kind="text",
        help="A pack bundles a data model, its checks, vocabularies and report templates.",
        help_key="08-operations/configuration",
        needs=frozenset({"packs"}),
        default=lambda _a: ", ".join(_pack_ids()),
        validate=_check_packs,
    ),
    Question(
        id="samples",
        step="Content",
        prompt="Add the sample data and its pipeline?",
        kind="confirm",
        help=(
            "A small synthetic data set, one storage account and a two-table pipeline. The "
            "true test uses them. Your own storage accounts are added later, in the panel."
        ),
        help_key="01-getting-started/quick-test",
        needs=frozenset({"storage"}),
        when=_in_process,
        default=lambda _a: True,
    ),
    Question(
        id="run_selftest",
        step="Verify",
        prompt="Run a real test at the end?",
        kind="confirm",
        help=(
            "Runs the sample pipeline through the installed system and checks its output. "
            "You can skip it and run `ovid2 selftest` later."
        ),
        help_key="08-operations/system-check",
        needs=frozenset({"selftest"}),
        when=lambda answers: _in_process(answers) and answers.get("samples", True) is not False,
        default=lambda _a: True,
        profile_path="install.run_selftest",
    ),
)
