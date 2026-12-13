"""``ovid2 selftest`` — run the sample pipeline for real and check the result.

The *true test* of an installation: the shipped ``trial_demo`` pipeline runs on
the configured engine against a scratch output, and the output tables are
counted. With the web panel up it goes through the same surface an operator
uses — ``POST /api/v1/runs``, picked up by the worker — signed in with a
short-lived operator token that is deleted afterwards. Otherwise (or with
``--via cli``) it runs ``ovid2 etl`` directly, and says so: that path does not
exercise the web panel or the worker.

Optional everywhere: the installer offers it, ``ovid2 doctor --full
--self-test`` includes it, and it is a command of its own.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ovid2.config import paths
from ovid2.installer import samples

API_TIMEOUT_INPROCESS = 120
API_TIMEOUT_CONTAINER = 600
_ACTOR = "ovid2 selftest"


@dataclass
class SelfTestResult:
    """Outcome of one self-test.

    Attributes:
        ok: Whether the run finished and every table holds the expected rows.
        via: ``api`` (web panel + worker) or ``cli`` (direct ``ovid2 etl``).
        engine: Engine the run used.
        seconds: Wall time of the run.
        tables: Data rows found per output table (``None`` = table missing).
        message: One-line verdict.
        notes: Extra lines (why a path was chosen, what was not exercised).
        log_tail: Last lines of the run log when it failed.
        finished_at: UTC timestamp.
        job_id: Web job id (API path).
    """

    ok: bool
    via: str
    engine: str
    seconds: float = 0.0
    tables: dict[str, int | None] = field(default_factory=dict)
    message: str = ""
    notes: list[str] = field(default_factory=list)
    log_tail: str = ""
    finished_at: str = ""
    job_id: str | None = None


def result_path() -> Path:
    """Return where the latest result is recorded."""
    return paths.state_dir() / "selftest" / "last.json"


def last_result() -> dict[str, Any] | None:
    """Return the latest recorded result, or ``None`` when the test never ran."""
    try:
        loaded = json.loads(result_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return loaded if isinstance(loaded, dict) else None


def _runtime_env() -> dict[str, str]:
    """Environment for child processes: ours, plus the profile's runtime settings."""
    from ovid2.profiles import envfile
    from ovid2.profiles.runtime_catalogue import to_env

    env = dict(os.environ)
    for key, value in to_env(envfile.read_runtime()).items():
        env.setdefault(key, value)
    return env


def _default_engine() -> str:
    from ovid2.profiles.capture import capture_settings

    defaults = capture_settings().get("defaults") or {}
    return str(defaults.get("engine") or "pyspark")


def _ensure_resources(layout: samples.SampleLayout) -> None:
    """Create or refresh the sample connection and addresses (owning services)."""
    from ovid2.profiles.capture import capture_resources
    from ovid2.web.services.profiles_svc import SvcWriters

    live = capture_resources()
    writers = SvcWriters()
    for kind, items in samples.sample_resources(layout).items():
        for name, body in items.items():
            if (live.get(kind) or {}).get(name) != body:
                writers.write_resource(kind, name, body, actor=_ACTOR)


def _api_base(env: dict[str, str]) -> str | None:
    url = env.get("OVID2_WEB_URL", "").strip().rstrip("/")
    if not url and env.get("OVID2_WEB_BIND"):
        url = "http://" + env["OVID2_WEB_BIND"].strip()
    return url if url.startswith(("http://", "https://")) else None


def _http(
    method: str, url: str, *, token: str | None = None, body: dict[str, Any] | None = None
) -> tuple[int, str]:
    """Send one request; return ``(status, text)`` (status 0 = unreachable)."""
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)  # noqa: S310 — scheme checked in _api_base
    try:
        with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310 — scheme checked in _api_base
            return int(response.status), response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, OSError, TimeoutError):
        return 0, ""


def api_reachable(base: str | None) -> bool:
    """Return whether the web panel answers at ``base``."""
    return bool(base) and _http("GET", f"{base}/login")[0] in {200, 302, 303, 307}


def _tail(text: str, lines: int = 25) -> str:
    return "\n".join(text.splitlines()[-lines:])


def _run_api(base: str, engine: str, timeout: int, result: SelfTestResult) -> bool | None:
    """Submit through the API. ``None`` = the panel cannot run the sample (use the CLI)."""
    from ovid2.web.auth import service_token
    from ovid2.web.auth.roles import Role

    token, digest = service_token.add_token(
        Role.PIPELINE_OPERATOR, actor=_ACTOR, ttl_seconds=timeout + 120
    )
    try:
        status, text = _http(
            "POST",
            f"{base}/api/v1/runs",
            token=token,
            body={
                "kind": "etl",
                "cdm": samples.CDM,
                "pipeline": samples.PIPELINE,
                "input_address": samples.INPUT_ADDRESS,
                "output_address": samples.OUTPUT_ADDRESS,
                "tables": list(samples.TABLES),
                "transformations": list(samples.TRANSFORMATIONS),
                "engine": engine,
            },
        )
        if status != 201:
            result.notes.append(
                f"The panel refused the sample run (HTTP {status}): {_tail(text, 3)}"
            )
            return None
        job_id = str(json.loads(text).get("job_id"))
        result.job_id = job_id
        deadline = time.monotonic() + timeout
        state = "queued"
        while time.monotonic() < deadline:
            status, text = _http("GET", f"{base}/api/v1/jobs/{job_id}", token=token)
            if status == 200:
                state = str(json.loads(text).get("status"))
                if state in {"done", "failed", "cancelled"}:
                    break
            time.sleep(2)
        if state != "done":
            result.message = (
                f"The run did not finish within {timeout} s (is the worker running?)."
                if state in {"queued", "running"}
                else f"The run ended as '{state}'."
            )
            result.log_tail = _tail(
                _http("GET", f"{base}/api/v1/jobs/{job_id}/log", token=token)[1]
            )
            return False
        return True
    finally:
        service_token.remove_token(digest, actor=_ACTOR)


def _run_cli(
    layout: samples.SampleLayout,
    engine: str,
    timeout: int,
    env: dict[str, str],
    result: SelfTestResult,
) -> bool:
    env = dict(env)
    env["PYTHONPATH"] = os.pathsep.join(
        p for p in (str(layout.packages), env.get("PYTHONPATH", "")) if p
    )
    argv = [
        sys.executable, "-m", "ovid2.cli", "etl",
        "--pipeline", samples.PIPELINE,
        "--batch_id", f"{samples.CONNECTION}/in",
        "--tables", *samples.TABLES,
        "--transformations", *samples.TRANSFORMATIONS,
        "--input_address", samples.INPUT_ADDRESS,
        "--output_address", samples.OUTPUT_ADDRESS,
        "--engine", engine,
        "--cdm", samples.CDM,
    ]  # fmt: skip
    try:
        done = subprocess.run(
            argv, env=env, capture_output=True, text=True, timeout=timeout, check=False
        )
    except subprocess.TimeoutExpired:
        result.message = f"The run did not finish within {timeout} s."
        return False
    if done.returncode != 0:
        result.message = f"ovid2 etl exited with code {done.returncode}."
        result.log_tail = _tail(done.stdout + done.stderr)
        return False
    return True


def run_selftest(
    *, via: str = "auto", engine: str | None = None, keep: bool = False, timeout: int | None = None
) -> SelfTestResult:
    """Run the sample pipeline and check its output.

    Args:
        via: ``auto`` (API when the panel answers, else CLI), ``api`` or ``cli``.
        engine: Engine name; defaults to the installation's default engine.
        keep: Keep the output tables instead of removing them.
        timeout: Seconds to wait for the run.

    Returns:
        The result, also recorded at :func:`result_path`.
    """
    env = _runtime_env()
    engine = engine or _default_engine()
    inprocess = env.get("OVID2_EXECUTION_MODE", "").strip().lower() == "inprocess"
    wait = timeout or (API_TIMEOUT_INPROCESS if inprocess else API_TIMEOUT_CONTAINER)
    result = SelfTestResult(ok=False, via="cli", engine=engine)
    started = time.monotonic()
    layout = samples.SampleLayout(samples.default_root())
    try:
        layout = samples.install_samples()
        samples.clear_output(layout)
        _ensure_resources(layout)
        base = _api_base(env)
        ran: bool | None = None
        if via in {"auto", "api"}:
            if api_reachable(base):
                result.via = "api"
                ran = _run_api(str(base), engine, wait, result)
            else:
                result.notes.append("The web panel is not answering.")
            if ran is None and via == "api":
                result.message = "The test could not go through the web panel."
                ran = False
        if ran is None:
            result.via = "cli"
            result.notes.append("CLI path — the web panel and the worker were not exercised.")
            ran = _run_cli(layout, engine, wait, env, result)
        result.tables = samples.count_output_rows(layout)
        if ran:
            wrong = {t: n for t, n in result.tables.items() if n != samples.EXPECTED_ROWS[t]}
            result.ok = not wrong
            result.message = (
                "The sample pipeline ran and every table holds the expected rows."
                if result.ok
                else "The run finished but the output is wrong: "
                + ", ".join(
                    f"{t} has {'no table' if n is None else n} (expected {samples.EXPECTED_ROWS[t]})"
                    for t, n in wrong.items()
                )
            )
    except Exception as exc:
        result.message = f"{type(exc).__name__}: {exc}"
    finally:
        if not keep:
            samples.clear_output(layout)
    result.seconds = round(time.monotonic() - started, 1)
    result.finished_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    target = result_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(asdict(result), indent=2) + "\n", encoding="utf-8")
    return result


def format_result(result: SelfTestResult) -> str:
    """Render a result as plain text."""
    path = "web panel + worker" if result.via == "api" else "command line"
    lines = [
        f"True test: {'PASSED' if result.ok else 'FAILED'}  "
        f"({path}, engine {result.engine}, {result.seconds} s)",
        f"  {result.message}",
    ]
    for table, rows in result.tables.items():
        shown = "missing" if rows is None else f"{rows} rows"
        lines.append(f"  {table:<10} {shown}  (expected {samples.EXPECTED_ROWS[table]})")
    lines += [f"  note: {note}" for note in result.notes]
    if result.log_tail:
        lines += ["  last log lines:", *(f"    {line}" for line in result.log_tail.splitlines())]
    return "\n".join(lines)


def register(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the ``selftest`` subcommand."""
    parser = subparsers.add_parser(
        "selftest",
        help="Run the sample pipeline for real and check its output (the true test).",
    )
    parser.add_argument(
        "--via",
        choices=("auto", "api", "cli"),
        default="auto",
        help="auto: through the web panel when it answers, else the command line.",
    )
    parser.add_argument("--engine", default=None, help="Engine name (default: the default engine).")
    parser.add_argument("--keep", action="store_true", help="Keep the output tables.")
    parser.add_argument("--timeout", type=int, default=None, help="Seconds to wait for the run.")
    parser.add_argument("--json", action="store_true", help="Print the result as JSON.")
    parser.set_defaults(_command="selftest", _entry=_entry)


def _entry(args: argparse.Namespace) -> int:
    result = run_selftest(via=args.via, engine=args.engine, keep=args.keep, timeout=args.timeout)
    print(json.dumps(asdict(result), indent=2) if args.json else format_result(result))
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit("Run `ovid2 selftest`.")
