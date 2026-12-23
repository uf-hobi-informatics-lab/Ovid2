---
title: Voice mode
summary: Talk to Agent Ovid hands-free; he answers aloud, writes what he says, and shows existing cards and forms you confirm.
audience: [user, admin, developer]
---

**Voice mode** lets you talk to **Agent Ovid** instead of typing. It lives in
the Agent Ovid panel on the right; there is no separate voice page. Ovid
answers in speech (a male American voice) and writes the same words in the
chat. When it helps, he shows the right *existing* card or form in the chat,
already filled in. He never makes new screens, and nothing runs or changes
until you press **Run** or **Apply**.

```text
you talk ─► your words appear live ─► pause ─► Agent Ovid ─► may show a card
                                                            │
   answer written in the chat and read aloud ◄──────────────┘
                     │
                     └─► Ovid listens again
```

## Use

1. Open **Agent Ovid** (the assistant button on the right rail).
2. Press **Talk** (the microphone button next to the chat box). Allow the
   microphone when the browser asks.
3. Just talk. Your words appear under **You** while you speak. When you pause
   for about a second, the question is sent.
4. Ovid answers. The answer is written in the chat, and the sentence he is
   saying is shown under **Ovid**. When he finishes, he listens again.
5. Close the panel if you like: Ovid keeps listening and talking (see
   [With the panel closed](#with-the-panel-closed)).
6. Say **"end the conversation"** (or press **Talk** again) to turn voice
   mode off.

Talking is never on by default, and Ovid only listens or speaks after you
say so. One press of **Talk** covers this browser tab: when you (or Ovid)
move to another page he keeps listening. If the browser holds the
microphone back on the new page, the bar shows **Start listening**. A new
tab or browser session starts with voice off.
**Interrupt him by talking.** While Ovid thinks or speaks, just start
talking: he pauses at once, and once your words are clear the rest of his
answer is dropped and what you said becomes the next question. Noise, a
filler word ("thank you", "um") or his own voice coming back from the
speakers is ignored, and he carries on where he paused. On speakers (no headset) he ignores his own
voice coming back into the microphone, so speak clearly over him; a headset
works best. Say **"stop"**, **"wait"** or **"hold on"** over him to cut the
answer short without asking anything new: he stops and listens again.
**Stop** in the voice bar does the same. You can still type while voice
mode is on.

**End the conversation.** Say "end the conversation", "that's all",
"stop listening" or "goodbye". Ovid says a short goodbye, the microphone
closes and **Talk** turns off; press it again to start a new voice
conversation. The common phrases are recognised in your browser, so they
work even when the model is slow; other ways of saying it go to Ovid, who
ends the conversation himself. The phrase must be the whole thing you say:
"how do I end a conversation?" is an ordinary question.

## With the panel closed

Once you have pressed **Talk** in this tab, voice mode keeps going when you
close the panel or move to another page. A small **voice pill** at the
bottom right shows what Ovid is doing and the sentence he is saying. It has
**Start listening** (when the browser holds the microphone after a page
change, or just click anywhere on the page), a button that opens the chat,
and **End**. Answers and cards are still written in the chat, so open the
panel to read them.

**The 🎙 in the tab title** shows that the microphone is open. It is there
whenever Ovid can hear you, including while he thinks or speaks (so you can
talk over him), and goes away as soon as the microphone closes.

Pick Ovid's voice and speaking speed from the two lists in the voice bar
(speed 1.0× to 1.5×, 1.3× by default). The choices are kept in this
browser, and Ovid says a short line so you can hear the change. He starts
speaking as soon as the first sentence of his answer arrives.

The bar under the chat shows what Ovid is doing and a small level meter: if
the meter stays flat while you talk, the browser is using another or a muted
microphone. Browsers only let a page use sound after a click; when voice
mode carries on to a new page, press **Start listening** and Ovid listens
again. Your words stop being recorded once they stop changing, even with
background noise.

## Resize the panel

Drag the panel's left edge to make it as wide as you like, up to almost the
whole window. Double-click the edge to go back to the normal width. With the
keyboard, focus the edge and use **←** / **→**, **Home** and **End**. The
width is kept in this browser for Agent Ovid, Appearance and Search.

## What Ovid can show

| Card | Shows | Your action |
| --- | --- | --- |
| Dataset | a saved address and the tables in it | none |
| Run form | a workflow or saved pipeline, ready to run | **Run** |
| Run status | a run's live status, step by step | none |
| Failed checks | a health run's failed checks, counts and the recommended fix | none |
| Fix form | one recommended fixer added to a package's fixer chain, before / after | **Apply** |

Ovid only *names* things (an address, a workflow, a run). The server checks
each name exists, that your role may see it, and reads the status, tables and
counts itself. A fix must be one the failed check recommends, for the table
and column the check flagged. Anything that fails a check is not shown; you
see a short note instead. "It" and "the run" mean the newest run shown.

In voice mode Ovid can do everything he can when you type (look things up,
open pre-filled pages, propose changes you confirm), plus show these cards.
Answers are short and plain so they read well aloud.

## Privacy

- Speech is turned into text, and answers into speech, by the **voice
  service on this server** (`ovid2 voice serve`, Whisper and Kokoro on the
  CPU). Audio never leaves the host and is never written to disk. The live
  words come from the same service.
- The audit log records sizes and durations only, never what was said.
- The text of your question goes to your configured general LLM, like any
  assistant turn, and is saved in your [session](sessions.md). Don't speak
  PHI.

## Turn it on (admin)

1. Install the speech libraries on the web host: `pip install 'ovid2[voice]'`
   (faster-whisper, kokoro-onnx, onnxruntime, PyAV). Or skip this and run
   the service as a container (step 3).
2. Fetch the models once: `ovid2 voice fetch-models` (needs network once;
   then the service runs offline). They go to
   `$OVID2_VOICE_MODELS_DIR`, else `$XDG_DATA_HOME/ovid2/voice-models`.
3. Start the service on the web host: `ovid2 voice serve` (default
   `127.0.0.1:8095`; it refuses another address unless you pass
   `--allow-remote`). `ovid2 voice probe` speaks a sentence, hears it back
   and prints the timings. As a container instead:

   ```bash
   docker build -f docker/voice.Dockerfile -t ovid2-voice:latest .
   docker run -d --name ovid2-voice --restart unless-stopped \
     --read-only --tmpfs /tmp:rw,exec,size=64m \
     -p 127.0.0.1:8095:8095 \
     -v "${XDG_DATA_HOME:-$HOME/.local/share}/ovid2/voice-models:/models:ro" \
     ovid2-voice:latest
   ```

   The image has a read-only root, so audio cannot land on disk.
4. The assistant must be on with a general model, and **assistant tools**
   must be on (see [Assistant & agents](index.md)).
5. In `settings.json`, set `voice.enabled` to `true`, then restart the
   panel. The **Talk** button appears next to the Agent Ovid chat box.

| Setting | Default | What it does |
| --- | --- | --- |
| `voice.enabled` | `false` | Offers voice mode in the Agent Ovid panel. |
| `voice.service_url` | `http://127.0.0.1:8095` | Where the voice service listens. Keep it on the same host so audio never leaves it. |
| `voice.voice` | `am_echo` | Ovid's default voice (users can pick another American male voice in the panel). |
| `voice.speed` | `1.3` | Default speaking rate (users pick 1.0×–1.5× in the panel). |
| `voice.max_audio_seconds` | `30` | Longest recording accepted for one question (3–120). |
