# Voice + generative UI demo (2 minutes)

A rehearsed, repeatable demo of voice mode in Agent Ovid
(the adr-voice-genui design note). Speech stays on the host
(Whisper + Kokoro on CPU); the assistant (your general LLM) only picks
existing cards and forms; you press Run and Apply.

## Before you start

1. Models, once: `ovid2 voice fetch-models`.
2. Services on the demo host:
   - `ovid2 voice serve` (keep it running; `ovid2 voice probe` should print
     sub-second STT and TTS);
   - the web panel and worker (`ovid2 launch start`, or your dev instance).
3. Settings: assistant on with a general model, **assistant tools on**,
   `voice.enabled: true`.
4. Reset the demo: `ovid2 demo voice reset` (run it before *every* take).
5. Optional but recommended: `python scripts/demo/voice_rehearsal.py
   --base-url <panel URL>` must end `REHEARSAL GREEN: 2/2`.

Open any page in a full-screen browser window, open **Agent Ovid**, drag its
left edge to make the panel wide, and press **Talk** next to the chat box.
Allow the microphone and check the level meter moves when you speak. Voice mode is hands-free: talk, pause, listen.

## Script

| Time | You say / do | The chat shows | Ovid says (and writes) |
| --- | --- | --- | --- |
| 0:00 | "Load the demo clinic data." | **Dataset** card: `voice-demo-in`, its tables | one line on what is there |
| 0:15 | "Run the demo workflow on it." | **Run form** for `voice-demo`; press **Run** | that it is ready / started |
| 0:20–0:45 | (talk over it: audio never left this server) | **Run status** card, live: ETL, then health | — |
| 0:45 | run finishes | the card turns red: health step, 1 failed | "The run finished with a problem." |
| 0:50 | "What went wrong?" | **Failed checks**: FUTURE_DATE, ENCOUNTER, 12 rows, column ADMIT_DATE | two sentences: 12 admit dates in the future; null them with future_date_to_null |
| 1:15 | "Fix it." | **Fix form**: `voice_demo` · encounter, chain before / after; press **Apply** | what will change |
| 1:30 | "Re-run it." | **Run form** again; press **Run**; the card goes green | "All checks pass." |
| 2:00 | end | | |

Your words appear under **You** while you talk; check them before you pause.
If a line is misheard, type it in the chat box; the rest of the demo is
unchanged.

## Make it behave the same every time

- Fixed synthetic data (`src/ovid2/resources/samples/voice_demo/`, generated
  once by `scripts/demo/gen_voice_demo_data.py`, seeded): exactly 12
  encounters dated 2099.
- `ovid2 demo voice reset` before each take (it restores the fixer chain
  without the fix and empties the output).
- Voice mode goes straight to the general model at temperature 0 (no
  System 1 router). It keeps every typed-chat tool (a user decision,
  2026-12-20), so re-run the rehearsal after any change to the tool
  catalogue or prompts.

## Done when

- [ ] `voice_rehearsal.py` is green twice in a row.
- [ ] The demo runs **live** twice in a row without a hitch.
- [ ] A backup video (screen + audio) of one clean take is recorded and
      stored with the talk.
