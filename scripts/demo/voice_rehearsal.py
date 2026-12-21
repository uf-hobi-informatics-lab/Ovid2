#!/usr/bin/env python3
"""Rehearse the 2-minute voice demo end to end, through the real surfaces.

Each pass:

1. resets the demo (``ovid2 demo voice reset``);
2. for every scripted line: has Kokoro *say* it in a stand-in "user" voice
   (the local voice service's ``POST /tts``, not Ovid's voice),
   has Whisper *hear* it back (``POST /voice/transcribe``), sends the
   transcript to the chat stream exactly as Agent Ovid's voice mode does, and checks
   that the expected component appears (server-checked ``ui_component``);
3. presses the cards' Run / Apply buttons the way the panel does (the
   server-built request in ``data-genui-action``) and follows the run card
   until the run settles, checking it fails first and passes after the fix;
4. checks each step against its time budget.

The demo is "rehearsal-ready" when two passes in a row are green
(``--passes 2``, the default). Exit code 0 = every pass green.

Usage::

    python scripts/demo/voice_rehearsal.py --base-url http://127.0.0.1:8090

With sign-in on, pass the browser's session cookie: ``--cookie 'ovid2_session=…'``.
See ``docs/demo-voice.md``.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import shlex
import subprocess
import sys
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

#: (spoken line, words the transcript must contain, component expected, budget s)
SCRIPT: list[tuple[str, tuple[str, ...], str, float]] = [
    ("Load the demo clinic data.", ("demo", "data"), "dataset_card", 20.0),
    ("Run the demo workflow on it.", ("run", "workflow"), "run_form", 20.0),
    ("What went wrong?", ("wrong",), "check_table", 25.0),
    ("Fix it.", ("fix",), "fix_form", 25.0),
    ("Re-run it.", ("run",), "run_form", 20.0),
]
RUN_BUDGET_S = 90.0
POLL_S = 2.0

_ACTION = re.compile(r'data-genui-action="([^"]+)"')
_STAGE = re.compile(r'data-genui-stage="([^"]+)"')


class RehearsalError(RuntimeError):
    """One step of the rehearsal failed."""


@dataclass
class Step:
    """Timing + outcome of one rehearsal step."""

    name: str
    seconds: float
    budget: float
    ok: bool
    note: str = ""


@dataclass
class Pass:
    """State of one rehearsal pass."""

    steps: list[Step] = field(default_factory=list)
    session_id: str | None = None
    stage: dict[str, list[str]] = field(
        default_factory=lambda: {"workflow_runs": [], "jobs": [], "health_instances": []}
    )

    def add_stage(self, ids: dict[str, list[str]]) -> None:
        for key, vals in ids.items():
            for v in reversed(vals):
                lst = self.stage.setdefault(key, [])
                if v in lst:
                    lst.remove(v)
                lst.insert(0, v)
                del lst[10:]


class Client:
    """Voice mode's HTTP calls (the Agent Ovid panel), made from a script."""

    def __init__(
        self,
        base_url: str,
        cookie: str | None,
        workspace: str | None = None,
        *,
        voice_service: str = "http://127.0.0.1:8095",
        user_voice: str = "af_heart",
    ) -> None:
        # The person's lines are voiced straight by the local voice service in
        # a voice unlike Ovid's (a stand-in for a human speaker); Ovid's own
        # answers go through the panel's route, /voice/speak.
        self.voice_service = voice_service.rstrip("/")
        self.user_voice = user_voice
        headers = {"X-Requested-With": "fetch"}
        if cookie:
            headers["Cookie"] = cookie
        if workspace:
            headers["X-Ovid2-Workspace"] = workspace
        self.http = httpx.Client(base_url=base_url, headers=headers, timeout=180.0, trust_env=False)
        status = self.http.get("/voice/status")
        if status.status_code != 200:
            raise RehearsalError(
                f"GET /voice/status answered {status.status_code}: is voice on and are you "
                "signed in?"
            )
        if not status.json().get("ok"):
            raise RehearsalError(f"voice service: {status.json().get('message')}")
        # Any page carries the CSRF token the panel sends (hx-headers on <body>).
        page = self.http.get("/")
        m = re.search(r'"X-CSRF-Token":\s*"([^"]*)"', page.text)
        self.csrf = m.group(1) if m else ""

    def _h(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        h = dict(extra or {})
        if self.csrf:
            h["X-CSRF-Token"] = self.csrf
        return h

    def say_as_user(self, text: str) -> bytes:
        with httpx.Client(timeout=60.0, trust_env=False) as sidecar:
            r = sidecar.post(
                f"{self.voice_service}/tts", json={"text": text, "voice": self.user_voice}
            )
        if r.status_code != 200:
            raise RehearsalError(f"voice service /tts: {r.status_code} {r.text[:200]}")
        return r.content

    def speak(self, text: str) -> bytes:
        r = self.http.post("/voice/speak", json={"text": text}, headers=self._h())
        if r.status_code != 200:
            raise RehearsalError(f"/voice/speak: {r.status_code} {r.text[:200]}")
        return r.content

    def transcribe(self, wav: bytes) -> str:
        r = self.http.post(
            "/voice/transcribe", files={"audio": ("q.wav", wav, "audio/wav")}, headers=self._h()
        )
        if r.status_code != 200:
            raise RehearsalError(f"/voice/transcribe: {r.status_code} {r.text[:200]}")
        return str(r.json().get("text") or "")

    def chat(self, text: str, rp: Pass) -> tuple[str, list[dict[str, Any]], list[str]]:
        body: dict[str, Any] = {
            "messages": [{"role": "user", "content": text}],
            "ui_context": {"voice_mode": True, "voice": rp.stage},
        }
        if rp.session_id:
            body["session_id"] = rp.session_id
        reply, components, notes = "", [], []
        with self.http.stream(
            "POST",
            "/api/v1/llm/chat/stream",
            json=body,
            headers=self._h({"Accept": "text/event-stream"}),
        ) as r:
            if r.status_code != 200:
                raise RehearsalError(f"chat stream: HTTP {r.status_code}")
            for raw in r.iter_lines():
                if not raw.startswith("data:"):
                    continue
                try:
                    ev = json.loads(raw[5:].strip())
                except ValueError:
                    continue
                kind = ev.get("type")
                if kind == "delta":
                    reply += ev.get("text") or ""
                elif kind == "ui_component":
                    components.append(ev)
                    rp.add_stage(ev.get("stage") or {})
                elif kind in ("notice", "refusal", "error"):
                    notes.append(str(ev.get("message") or ev.get("code")))
                elif kind == "session" and ev.get("session_id"):
                    rp.session_id = ev["session_id"]
        return reply.strip(), components, notes

    def component(self, name: str, props: dict[str, Any]) -> dict[str, Any]:
        r = self.http.post(
            "/voice/component", json={"component": name, "props": props}, headers=self._h()
        )
        if r.status_code != 200:
            raise RehearsalError(f"/voice/component {name}: {r.status_code} {r.text[:200]}")
        out: dict[str, Any] = r.json()
        return out

    def press(self, component_html: str) -> dict[str, Any]:
        """Press the component's Run / Apply button (its server-built request)."""
        m = _ACTION.search(component_html)
        if not m:
            raise RehearsalError("component has no Run / Apply button")
        action = json.loads(html.unescape(m.group(1)))
        if not str(action.get("path", "")).startswith("/api/v1/"):
            raise RehearsalError(f"refusing a non-API action: {action.get('path')}")
        r = self.http.request(
            action["method"], action["path"], json=action.get("body") or {}, headers=self._h()
        )
        if r.status_code >= 400:
            raise RehearsalError(
                f"{action['method']} {action['path']}: {r.status_code} {r.text[:300]}"
            )
        result: dict[str, Any] = {"then": action.get("then"), **(r.json() if r.content else {})}
        return result


def _follow_run(client: Client, rp: Pass, started: dict[str, Any], want_failure: bool) -> Step:
    t0 = time.monotonic()
    if started.get("then") == "workflow_run":
        props = {"workflow_run_id": started["run_id"]}
    else:
        props = {"job_id": started["job_id"]}
    card = client.component("run_card", props)
    while 'data-genui-live="1"' in card["html"]:
        if time.monotonic() - t0 > RUN_BUDGET_S:
            return Step("run settles", time.monotonic() - t0, RUN_BUDGET_S, False, "timed out")
        time.sleep(POLL_S)
        card = client.component("run_card", props)
    rp.add_stage(card.get("stage") or {})
    failed = "is-err" in card["html"] or " failed" in card["html"]
    ok = failed == want_failure
    note = (
        ("failed as scripted" if failed else "passed")
        if ok
        else ("passed but should have failed" if want_failure else "still failing")
    )
    return Step(
        "run fails (FUTURE_DATE)" if want_failure else "re-run passes",
        time.monotonic() - t0,
        RUN_BUDGET_S,
        ok,
        note,
    )


def run_pass(client: Client, reset_cmd: list[str]) -> Pass:
    rp = Pass()
    t0 = time.monotonic()
    rc = subprocess.run(reset_cmd, capture_output=True, text=True, check=False)
    rp.steps.append(
        Step("reset", time.monotonic() - t0, 30.0, rc.returncode == 0, rc.stderr.strip()[:200])
    )
    if rc.returncode != 0:
        return rp
    runs_done = 0
    for line, words, expected, budget in SCRIPT:
        t0 = time.monotonic()
        try:
            heard = client.transcribe(client.say_as_user(line))
            missing = [w for w in words if w not in heard.lower()]
            reply, comps, notes = client.chat(heard, rp)
            names = [c.get("component") for c in comps]
            ok = not missing and expected in names
            note = f"heard {heard!r}; showed {names or 'nothing'}; said {reply[:160]!r}"
            if missing:
                note += f"; missing words {missing}"
            if notes:
                note += f"; notes {notes}"
            if not reply:
                ok, note = False, note + "; no spoken answer"
            if re.search(r"</?[A-Za-z_][\w:-]*>", reply):
                note += "; answer had markup (the panel strips it)"
            reply = re.sub(r"</?[A-Za-z_][\w:-]*[^>]*>", " ", reply).strip()
            # Read the answer aloud the way the panel does (one sentence per call).
            for sentence in re.findall(r"[^.!?]+[.!?]*", reply):
                if sentence.strip():
                    client.speak(sentence.strip()[:600])
            rp.steps.append(Step(f"say: {line}", time.monotonic() - t0, budget, ok, note))
            if not ok:
                return rp
            comp = next(c for c in comps if c.get("component") == expected)
            if expected == "run_form":
                started = client.press(comp["html"])
                rp.steps.append(_follow_run(client, rp, started, want_failure=runs_done == 0))
                runs_done += 1
            elif expected == "fix_form":
                t1 = time.monotonic()
                client.press(comp["html"])
                rp.steps.append(Step("apply fix", time.monotonic() - t1, 5.0, True))
            if not rp.steps[-1].ok:
                return rp
        except RehearsalError as exc:
            rp.steps.append(Step(f"say: {line}", time.monotonic() - t0, budget, False, str(exc)))
            return rp
    return rp


def _report(number: int, rp: Pass) -> bool:
    print(f"\n=== Pass {number} ===")
    green = True
    total = 0.0
    for s in rp.steps:
        within = s.seconds <= s.budget
        mark = "OK " if s.ok and within else "BAD"
        green = green and s.ok and within
        total += s.seconds
        print(
            f"[{mark}] {s.seconds:6.1f}s / {s.budget:5.0f}s  {s.name}"
            + (f"  - {s.note}" if s.note else "")
        )
    complete = len(rp.steps) == 1 + len(SCRIPT) + 3
    green = green and complete
    print(f"Pass {number}: {'GREEN' if green else 'RED'} in {total:.1f}s")
    return green


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base-url", default="http://127.0.0.1:8090")
    parser.add_argument("--cookie", default=None, help="Browser session cookie when sign-in is on.")
    parser.add_argument("--passes", type=int, default=2, help="Passes in a row that must be green.")
    parser.add_argument("--workspace", default=None, help="Workspace the demo lives in.")
    parser.add_argument(
        "--voice-service",
        default="http://127.0.0.1:8095",
        help="Local voice service that voices the person's lines.",
    )
    parser.add_argument(
        "--user-voice", default="af_heart", help="Voice for the person's lines (not Ovid's)."
    )
    parser.add_argument(
        "--reset-cmd",
        default=None,
        help="Command that resets the demo (default: ovid2 [--workspace W] demo voice reset). "
        "For a dev instance: 'ovid2 dev exec NAME -- --workspace W demo voice reset'.",
    )
    args = parser.parse_args(argv)
    if args.reset_cmd:
        reset_cmd = shlex.split(args.reset_cmd)
    else:
        reset_cmd = [
            "ovid2",
            *(["--workspace", args.workspace] if args.workspace else []),
            "demo",
            "voice",
            "reset",
        ]
    try:
        client = Client(
            args.base_url,
            args.cookie,
            args.workspace,
            voice_service=args.voice_service,
            user_voice=args.user_voice,
        )
    except (RehearsalError, httpx.HTTPError) as exc:
        print(f"Cannot reach voice mode: {exc}", file=sys.stderr)
        return 2
    results = []
    for n in range(1, args.passes + 1):
        results.append(_report(n, run_pass(client, reset_cmd)))
        if not results[-1]:
            break
    ok = len(results) == args.passes and all(results)
    print(
        f"\n{'REHEARSAL GREEN' if ok else 'REHEARSAL RED'}: {sum(results)}/{args.passes} passes in a row"
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
