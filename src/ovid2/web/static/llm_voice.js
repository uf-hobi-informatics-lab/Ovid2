/*
 * Voice mode in Agent Ovid (adr-voice-genui.md).
 *
 * The Talk button next to the chat box turns voice mode on. Talking is never
 * a default and always needs the user's approval: voice mode is remembered
 * only for this tab's session (sessionStorage "ovid2VoiceMode"). Ovid opens
 * the microphone or speaks only after the user pressed Talk or Start
 * listening in this tab session (sessionStorage "ovid2VoiceApproved"; a
 * click elsewhere does not count); a new tab or browser session starts off.
 * While on, approved and the panel is open, Ovid listens hands-free:
 *
 *   listening ─ speech starts ─▶ hearing ─ ~1.2 s pause ─▶ thinking
 *       ▲                          │ every ~1.2 s: POST /voice/transcribe
 *       │                          │ partial=1 → the live words ("You: …")
 *       └──── speech queue drains ◀─ speaking ◀─ answer (Ovid2Llm.send)
 *
 * Barge-in: the mic stays open while Ovid thinks and speaks. Speech clearly
 * louder than his own voice coming back through the speakers (an adaptive
 * echo level) pauses him at once; when the words are a real question (not
 * filler, not his own words echoed) the answer is stopped and the new
 * question is sent, otherwise he carries on where he paused. Two overlapping recorders, restarted every second while
 * he talks, keep up to two seconds of lead-in so the first word is not lost.
 *
 * The mic is closed while Ovid thinks or speaks and whenever the panel is
 * closed. Browsers start Web Audio "suspended" unless it begins inside a
 * click: the one AudioContext is created / resumed inside the Talk click (and
 * any later click in the page) and kept for the page's life, and a silent
 * clip unlocks playback in the same click. If the browser still holds the
 * audio, the voice bar shows a "Start listening" button; the level meter
 * shows whether the microphone hears anything at all. Audio goes only to this server's /voice/* routes (the local
 * Whisper / Kokoro sidecar); it is never stored. Everything Ovid says is
 * also written: the answer is in the chat, the sentence being spoken is in
 * the caption, and lines said outside a model turn are added to the chat.
 *
 * Cards (ui_component): this file is the only place their HTML is
 * inserted, and only through checkedHtml() — HTML the server checked and
 * rendered (genui_svc). A card in a reopened session is re-rendered through
 * POST /voice/component (same gate), never from stored HTML. Run / Apply
 * buttons carry a server-built request for an existing /api/v1 route and run
 * only on the human's click; ACTIONS re-checks method and path.
 */
(function () {
  "use strict";

  var COMPONENTS = ["dataset_card", "run_form", "run_card", "check_table", "fix_form"];
  // The only requests a Run / Apply button may send (existing routes).
  var ACTIONS = [
    ["POST", /^\/api\/v1\/workflows\/[A-Za-z0-9_.-]+\/run$/],
    ["POST", /^\/api\/v1\/pipelines\/[A-Za-z0-9_.-]+\/run$/],
    ["PUT", /^\/api\/v1\/pipeline-packages\/[A-Za-z0-9_]+\/fixers$/],
  ];
  var MODE_KEY = "ovid2VoiceMode";
  var APPROVED_KEY = "ovid2VoiceApproved"; // the user's yes, for this tab session
  var CARRY_KEY = "ovid2VoiceCarry";       // what Ovid had left to say when a page opened
  var MIN_SPEECH_TICKS = 4;   // + the 150 ms start: ~350 ms of speech at least
  // Whisper's usual inventions on noise / silence, never real questions.
  var NOISE_WORDS = /^(you|thank you|thank you very much|thanks|thanks for watching|so,? thank you|bye|bye-bye|okay|ok|uh|um|hmm|oh|the end)[.!?]*$/i;
  var VOICE_KEY = "ovid2Voice";
  var SPEED_KEY = "ovid2VoiceSpeed";
  var POLL_MS = 2000;
  var PARTIAL_MS = 1200;      // live words cadence while the user talks
  var START_MS = 150;         // this much sound starts an utterance
  var END_MS = 1200;          // this much quiet ends it
  var IDLE_RESTART_MS = 15000; // drop silent audio this often while waiting
  var MIN_LEVEL = 0.015;      // RMS floor for speech
  var BARGE_WINDOW = 12;      // ticks (50 ms) looked back over for a barge-in
  var BARGE_LOUD = 7;         // loud ticks in that window (speech has gaps)
  var BARGE_MIN = 0.05;       // and it must be at least this loud
  var CLIP_GUARD_MS = 500;    // ignore the first moment of each spoken sentence

  var html = document.documentElement;
  var panel = document.getElementById("llm-panel");
  var toggleBtn = document.getElementById("llm-voice-toggle");
  var bar = document.getElementById("llm-voice-bar");
  if (!panel || !toggleBtn || !bar || !document.getElementById("llm-voice-start")) return;
  var statusEl = document.getElementById("llm-voice-status");
  var select = document.getElementById("llm-voice-select");
  var speedSel = document.getElementById("llm-voice-speed");
  var stopBtn = document.getElementById("llm-voice-stop");
  var startBtn = document.getElementById("llm-voice-start");
  var meter = document.getElementById("llm-voice-level");
  var meterFill = meter ? meter.querySelector("span") : null;
  var capYou = document.getElementById("llm-caption-you");
  var capOvid = document.getElementById("llm-caption-ovid");
  var audio = new Audio();

  var cfg = { max_audio_seconds: 30, max_speak_chars: 600, voices: [], voice: "", speeds: [], speed: 1.2 };
  var st = {
    on: false, phase: "off", stream: null, ctx: null, analyser: null, buf: null,
    timer: null, opening: false, source: null, sink: null, zeroSince: 0, recorder: null,
    fallback: false, maxLevel: 0, lastPartial: "", spokenChars: 0, approved: false,
    recObj: null, prevRec: null, barged: false, speechGen: 0, echo: 0, clipStart: 0,
    bargePending: false, wasPhase: "", loudTicks: 0, recentSpoken: [], unsaid: [], chunks: [], recStart: 0, heardAt: 0, quietAt: 0,
    loudAt: 0, floor: 0.01, partialBusy: false, partialAt: 0, utterance: 0,
    speakQueue: Promise.resolve(), speaking: 0, turnText: null, blocked: false,
  };
  var slots = new WeakMap(); // component entry → its card element

  /* ------------------------------------------------------------ helpers */

  function csrf() {
    try { return (JSON.parse(document.body.getAttribute("hx-headers") || "{}")["X-CSRF-Token"]) || ""; }
    catch (e) { return ""; }
  }

  function fetchPostHeaders(extra) {
    var h = Object.assign({ "X-Requested-With": "fetch" }, extra || {});
    var t = csrf();
    if (t) h["X-CSRF-Token"] = t;
    return h;
  }

  function llm() { return window.Ovid2Llm || null; }
  function panelOpen() { return html.classList.contains("llm-panel-open"); }

  function setPhase(phase, text) {
    st.phase = phase;
    bar.setAttribute("data-phase", phase);
    var words = {
      off: "", paused: "Voice paused while the panel is closed.", held: "",
      checking: "Checking the voice service…",
      starting: "Starting the microphone…", listening: "Listening — just talk.",
      hearing: "Hearing you…", transcribing: "Got it…", thinking: "Thinking…",
      speaking: "Speaking…",
    };
    statusEl.textContent = text || words[phase] || "";
  }

  function caption(el, text, live) {
    var span = el.querySelector("span");
    span.textContent = text || "";
    el.hidden = !text;
    el.classList.toggle("is-live", !!live);
  }

  /** The answer as speech: no markdown, tags or stray tool markup. */
  function spoken(text) {
    return String(text || "")
      .replace(/<\/?[A-Za-z_][\w:-]*[^>]*>/g, " ")
      .replace(/```[\s\S]*?```/g, " ")
      .replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")
      .replace(/[*_`#>|~]/g, " ")
      .replace(/\s+/g, " ").trim();
  }

  function sentences(text) {
    var clean = spoken(text);
    if (!clean) return [];
    return (clean.match(/[^.!?]+[.!?]*/g) || [clean])
      .map(function (s) { return s.trim().slice(0, cfg.max_speak_chars); })
      .filter(Boolean);
  }

  /* --------------------------------------------------------------- cards */

  /** Server-checked HTML of a ui_component, or null. The only HTML source. */
  function checkedHtml(ev) {
    if (!ev || typeof ev.html !== "string" || COMPONENTS.indexOf(ev.component) === -1) return null;
    var tpl = document.createElement("template");
    tpl.innerHTML = ev.html;
    tpl.content.querySelectorAll("script, iframe, object, embed").forEach(function (n) { n.remove(); });
    return tpl.content;
  }

  function component(name, props) {
    return fetch("/voice/component", {
      method: "POST", credentials: "same-origin",
      headers: fetchPostHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ component: name, props: props }),
    }).then(function (r) {
      return r.json().then(function (j) {
        if (!r.ok) throw new Error(j.message || ("HTTP " + r.status));
        return { component: name, html: j.html, props: j.props };
      });
    });
  }

  function fill(slot, ev) {
    var frag = checkedHtml(ev);
    if (!frag) return false;
    slot.replaceChildren(frag);
    slot.querySelectorAll("[data-genui-action]").forEach(function (btn) {
      btn.addEventListener("click", function () { runAction(slot, btn); });
    });
    var live = slot.querySelector("[data-genui-live]");
    if (live) {
      var props;
      try { props = JSON.parse(live.getAttribute("data-genui-props") || "{}"); } catch (e) { props = null; }
      if (props) setTimeout(function () { refresh(slot, ev.component, props); }, POLL_MS);
    }
    return true;
  }

  function refresh(slot, name, props, away) {
    if (!slot.isConnected) {
      // Briefly detached while the chat redraws; a card gone for a minute
      // (another session opened) stops polling.
      away = (away || 0) + 1;
      if (away > 30) { slot.dataset.stale = "1"; return; }
      setTimeout(function () { refresh(slot, name, props, away); }, POLL_MS);
      return;
    }
    component(name, props).then(function (ev) {
      var wasLive = !!slot.querySelector("[data-genui-live]");
      fill(slot, ev);
      if (wasLive && !/data-genui-live/.test(ev.html)) onRunSettled(ev);
    }).catch(function () {
      setTimeout(function () { refresh(slot, name, props); }, POLL_MS * 2);
    });
  }

  function slotFor(entry) {
    var slot = slots.get(entry);
    if (slot && !slot.dataset.stale) return slot;
    slot = document.createElement("div");
    slot.className = "llm-card-slot";
    slot.dataset.component = entry.component;
    slots.set(entry, slot);
    if (entry.html) {
      fill(slot, entry);
    } else {
      slot.textContent = "Loading card…";
      component(entry.component, entry.props || {}).then(function (ev) {
        if (!fill(slot, ev)) slot.textContent = "";
      }).catch(function (err) {
        slot.textContent = "This card can no longer be shown (" + (err.message || err) + ").";
      });
    }
    return slot;
  }

  /** Cards of one assistant message (meta.components), reusing live DOM. */
  function cards(list) {
    var box = document.createElement("div");
    box.className = "llm-cards";
    (list || []).forEach(function (entry) {
      if (entry && COMPONENTS.indexOf(entry.component) !== -1) box.appendChild(slotFor(entry));
    });
    box._list = list;
    return box;
  }

  function runAction(slot, btn) {
    var a;
    try { a = JSON.parse(btn.getAttribute("data-genui-action") || "null"); } catch (e) { a = null; }
    var ok = a && ACTIONS.some(function (x) { return x[0] === a.method && x[1].test(a.path || ""); });
    if (!ok) { setPhase(st.phase, "Refused: not an action this panel runs."); return; }
    btn.disabled = true;
    var label = btn.textContent;
    btn.textContent = label + "…";
    fetch(a.path, {
      method: a.method, credentials: "same-origin",
      headers: fetchPostHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify(a.body || {}),
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (j) {
        if (!r.ok) throw new Error((j && (j.detail || j.message)) || ("HTTP " + r.status));
        return j;
      });
    }).then(function (j) {
      btn.textContent = a.then === "applied" ? "Applied" : "Started";
      var props = null;
      if (a.then === "workflow_run" && j.run_id) props = { workflow_run_id: j.run_id };
      if (a.then === "job" && j.job_id) props = { job_id: j.job_id };
      if (props) {
        return component("run_card", props).then(function (ev) { addCard(slot, ev); });
      }
      if (a.then === "applied") say("Fix applied. Re-run to see the effect.");
      return null;
    }).catch(function (err) {
      btn.disabled = false;
      btn.textContent = label;
      setPhase(st.phase, String(err.message || err));
    });
  }

  /* A card a button opened goes under the card that opened it, and is kept on
     the same message so a reopened session shows it too. */
  function addCard(afterSlot, ev) {
    var box = afterSlot.parentNode;
    var entry = { component: ev.component, props: ev.props || {}, html: ev.html };
    var slot = slotFor(entry);
    delete entry.html;
    if (box && box._list) { box._list.push(entry); var l = llm(); if (l && l.save) l.save(); }
    if (box) box.appendChild(slot);
    slot.scrollIntoView({ block: "nearest" });
  }

  function onRunSettled(ev) {
    var failed = /is-err/.test(ev.html);
    say(failed ? "The run finished with a problem." : "The run finished.");
  }

  /** Ids of the cards in the chat, newest first (sent as ui_context.voice). */
  function shownIds() {
    var out = { workflow_runs: [], jobs: [], health_instances: [] };
    var canvas = document.getElementById("llm-canvas");
    if (!canvas) return out;
    var els = Array.prototype.slice.call(canvas.querySelectorAll("[data-genui-stage]")).reverse();
    els.forEach(function (el) {
      var ids;
      try { ids = JSON.parse(el.getAttribute("data-genui-stage") || "{}"); } catch (e) { return; }
      Object.keys(out).forEach(function (k) {
        (ids[k] || []).forEach(function (v) {
          if (typeof v === "string" && out[k].indexOf(v) === -1 && out[k].length < 10) out[k].push(v);
        });
      });
    });
    return out;
  }

  /* -------------------------------------------------------------- speech */

  function chosenVoice() {
    var v = select && select.value;
    return v || cfg.voice || undefined;
  }

  function chosenSpeed() {
    var v = speedSel ? Number(speedSel.value) : NaN;
    return isFinite(v) && v > 0 ? v : undefined;
  }

  function speakOne(text) {
    var clip = fetch("/voice/speak", {
      method: "POST", credentials: "same-origin",
      headers: fetchPostHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ text: text, voice: chosenVoice(), speed: chosenSpeed() }),
    }).then(function (r) { return r.ok ? r.blob() : null; }).catch(function () { return null; });
    var gen = st.speechGen;
    st.speaking += 1;
    st.unsaid.push(text);
    st.speakQueue = st.speakQueue.then(function () { return clip; }).then(function (blob) {
      if (gen !== st.speechGen) return null; // interrupted: drop the rest
      return play(blob, text, gen);
    }).then(function () {
      if (gen !== st.speechGen) return;
      st.speaking -= 1;
      if (st.speaking <= 0) { st.speaking = 0; afterSpeech(); }
    });
  }

  function speak(text) {
    if (!st.approved) return; // never speak before the user said yes on this page
    var parts = sentences(text);
    if (!parts.length) { if (st.speaking <= 0) afterSpeech(); return; }
    if (st.phase !== "speaking" && !st.bargePending) { st.echo = Math.max(MIN_LEVEL, st.floor * 3); setPhase("speaking"); }
    parts.forEach(speakOne);
  }

  /* The answer as it streams: speak each sentence as soon as it is complete
     (the text up to the last ". " / "! " / "? "), so Ovid starts talking
     while the rest is still arriving. A tag not yet closed is left out until
     it is, so the spoken prefix never shifts. */
  function speakStreaming(raw) {
    if (!st.approved) return;
    var text = String(raw || "").replace(/<[^>]*$/, "");
    var clean = spoken(text);
    var cut = -1;
    var re = /[.!?]["')\]]*\s/g;
    var m;
    while ((m = re.exec(clean + " ")) !== null) {
      if (m.index + m[0].length - 1 <= clean.length) cut = m.index + m[0].length - 1;
    }
    // Only sentences ended by punctuation *and* followed by more text count.
    if (cut > st.spokenChars && cut < clean.length) {
      var chunk = clean.slice(st.spokenChars, cut);
      st.spokenChars = cut;
      if (st.phase !== "speaking" && !st.bargePending) { st.echo = Math.max(MIN_LEVEL, st.floor * 3); setPhase("speaking"); }
      sentences(chunk).forEach(speakOne);
    }
  }

  /** Say a line outside a model turn: spoken and written in the chat. */
  function say(text) {
    var l = llm();
    if (l && l.addVoiceNote) l.addVoiceNote(text);
    if (st.on) speak(text);
  }

  function play(blob, text, gen) {
    if (!blob || !st.on) return null;
    if (st.bargePending) {
      // The user may be talking over him: start the next sentence only once
      // that is settled (a real question drops it via speechGen).
      return new Promise(function (resolve) {
        var iv = setInterval(function () {
          if (gen !== undefined && gen !== st.speechGen) { clearInterval(iv); resolve(); return; }
          if (!st.bargePending) { clearInterval(iv); resolve(play(blob, text, gen)); }
        }, 100);
      });
    }
    return new Promise(function (resolve) {
      var url = URL.createObjectURL(blob);
      function done() {
        URL.revokeObjectURL(url); audio.onended = null; audio.onerror = null;
        var i = st.unsaid.indexOf(text);
        if (i !== -1) st.unsaid.splice(0, i + 1);
        resolve();
      }
      caption(capOvid, text, false);
      st.clipStart = Date.now();
      var at = st.unsaid.indexOf(text);
      if (at !== -1) st.unsaid.splice(0, at); // everything before it was said
      st.recentSpoken.push(text);
      if (st.recentSpoken.length > 4) st.recentSpoken.shift();
      audio.onended = done;
      audio.onerror = done;
      audio.src = url;
      audio.play().catch(function () {
        held("Your browser held Ovid's voice. Press Start listening, then ask again.");
        done();
      });
    });
  }

  function stopSpeaking() {
    st.speechGen += 1;
    st.unsaid = [];
    audio.pause();
    audio.removeAttribute("src");
    st.speakQueue = Promise.resolve();
    st.speaking = 0;
  }

  function afterSpeech() {
    if (!st.on || st.bargePending) return;
    if (!st.approved) { held("Voice mode is on. Press Start listening when you want Ovid to listen and talk."); return; }
    var l = llm();
    if (l && l.busy()) { setPhase("thinking"); return; }
    listenAgain();
  }

  /* A page is about to open (open_page): keep what Ovid had not said yet so
     he finishes it on the new page, instead of holding the page back. */
  function carryOver() {
    if (!st.on || !st.approved) return;
    var left = st.unsaid.slice(0, 8);
    stopSpeaking();
    if (!left.length) return;
    try { sessionStorage.setItem(CARRY_KEY, JSON.stringify({ at: Date.now(), say: left })); } catch (e) { /* ignore */ }
  }

  function takeCarry() {
    var raw = null;
    try { raw = sessionStorage.getItem(CARRY_KEY); sessionStorage.removeItem(CARRY_KEY); } catch (e) { raw = null; }
    if (!raw) return "";
    try {
      var c = JSON.parse(raw);
      if (!c || Date.now() - c.at > 20000 || !Array.isArray(c.say)) return "";
      return c.say.filter(function (x) { return typeof x === "string"; }).join(" ").slice(0, 2000);
    } catch (e) { return ""; }
  }

  /** Back to listening for the next question (the mic may still be open). */
  function listenAgain() {
    if (!st.on || !st.approved) return;
    if (!panelOpen()) { setPhase("paused"); return; }
    if (st.stream && !st.fallback) {
      startRecorder();
      st.loudAt = 0;
      setPhase("listening");
      return;
    }
    if (st.stream) closeMic();
    openMic();
  }

  /* ----------------------------------------------------------- listening */

  function pickType() {
    var types = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/webm", "audio/mp4"];
    if (!window.MediaRecorder || !MediaRecorder.isTypeSupported) return "";
    for (var i = 0; i < types.length; i++) if (MediaRecorder.isTypeSupported(types[i])) return types[i];
    return "";
  }

  // A short silent WAV: playing it inside a click unlocks later playback.
  var SILENCE = "data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAIA+AAACABAAZGF0YQAAAAA=";

  /** Create / resume the page's one AudioContext. Call inside a click. */
  function ensureCtx() {
    var Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return null;
    if (!st.ctx) {
      try { st.ctx = new Ctx(); } catch (e) { st.ctx = null; return null; }
    }
    if (st.ctx.state === "suspended") { try { st.ctx.resume(); } catch (e) { /* ignore */ } }
    return st.ctx;
  }

  function unlockAudio() {
    try {
      audio.muted = false;
      if (!audio.src || audio.paused) {
        audio.src = SILENCE;
        var p = audio.play();
        if (p && p.catch) p.catch(function () { /* still locked */ });
      }
    } catch (e) { /* ignore */ }
  }

  /** Inside any click: wake the audio, and start listening if we were held. */
  function onGesture() {
    if (!st.approved) return; // only Talk / Start listening approve talking
    ensureCtx();
    unlockAudio();
    if (st.blocked) {
      st.blocked = false;
      startBtn.hidden = true;
      if (st.ctx && st.ctx.state !== "running") {
        st.ctx.resume().then(function () { if (st.phase === "held") setPhase("listening"); });
      } else if (st.phase === "held") {
        setPhase("listening");
      }
    }
  }

  function held(text) {
    st.blocked = true;
    startBtn.hidden = false;
    setPhase("held", text || "Your browser is holding the microphone. Press Start listening.");
  }

  function showLevel(lv) {
    if (!meterFill) return;
    var pct = Math.min(100, Math.round(Math.sqrt(Math.max(0, lv)) * 220));
    meterFill.style.width = pct + "%";
    meter.setAttribute("aria-valuenow", String(pct));
  }

  function openMic() {
    if (!st.on || !st.approved || st.stream || st.opening) return;
    // Opened while Ovid thinks or speaks: watch for barge-in, keep the phase.
    var keep = st.phase === "thinking" || st.phase === "speaking";
    if (!navigator.mediaDevices || !window.MediaRecorder) {
      setPhase("off", "This browser cannot record audio; type instead.");
      return;
    }
    if (!keep) setPhase("starting");
    st.opening = true;
    navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    }).then(function (stream) {
      st.opening = false;
      if (!st.on || !panelOpen()) { stream.getTracks().forEach(function (t) { t.stop(); }); setPhase(st.on ? "paused" : "off"); return; }
      st.stream = stream;
      var ctx = ensureCtx();
      if (!ctx) { setPhase("off", "This browser cannot measure the microphone; type instead."); closeMic(); return; }
      st.source = ctx.createMediaStreamSource(stream);
      st.analyser = ctx.createAnalyser();
      st.analyser.fftSize = 1024;
      st.buf = new Uint8Array(st.analyser.fftSize);
      st.source.connect(st.analyser);
      // Safari (and some Chrome set-ups) only run an analyser that reaches the
      // output: route it there through a muted gain, so nothing is heard.
      st.sink = ctx.createGain();
      st.sink.gain.value = 0;
      st.analyser.connect(st.sink);
      st.sink.connect(ctx.destination);
      // Once this page fell back to listening by words, keep doing so.
      st.fallback = !!st.fallbackSticky;
      if (meter) meter.hidden = st.fallback;
      st.maxLevel = 0;
      st.lastPartial = "";
      watchTrack(stream);
      st.zeroSince = 0;
      startRecorder();
      st.timer = setInterval(tick, 50);
      if (keep && (st.phase === "thinking" || st.phase === "speaking")) {
        // stay in the phase; tick() watches for barge-in
      } else if (ctx.state === "running") {
        setPhase("listening");
      } else {
        // Give resume() a moment; if the browser still holds it, ask for a click.
        setPhase("listening");
        setTimeout(function () {
          if (st.on && st.ctx && st.ctx.state !== "running" && st.stream) held();
        }, 400);
      }
    }).catch(function () {
      st.opening = false;
      setPhase("off", "Microphone blocked: allow it for this site, or type instead.");
    });
  }

  function closeMic() {
    clearInterval(st.timer);
    st.timer = null;
    dropRec(st.prevRec);
    st.prevRec = null;
    st.recObj = null;
    if (st.recorder && st.recorder.state !== "inactive") {
      st.recorder.onstop = null;
      try { st.recorder.stop(); } catch (e) { /* ignore */ }
    }
    st.recorder = null;
    st.chunks = [];
    if (st.stream) st.stream.getTracks().forEach(function (t) { t.stop(); });
    st.stream = null;
    // The AudioContext stays (a new one would start suspended outside a click).
    if (st.source) { try { st.source.disconnect(); } catch (e) { /* ignore */ } }
    if (st.sink) { try { st.sink.disconnect(); } catch (e) { /* ignore */ } }
    st.source = null;
    st.sink = null;
    st.analyser = null;
    showLevel(0);
    st.heardAt = 0;
    st.loudAt = 0;
  }

  function makeRecorder() {
    var type = pickType();
    var rec = new MediaRecorder(st.stream, type ? { mimeType: type } : undefined);
    var r = { rec: rec, chunks: [], start: Date.now() };
    rec.ondataavailable = function (e) { if (e.data && e.data.size) r.chunks.push(e.data); };
    rec.start(250);
    return r;
  }

  function dropRec(r) {
    if (!r) return;
    r.rec.onstop = null;
    try { if (r.rec.state !== "inactive") r.rec.stop(); } catch (e) { /* ignore */ }
  }

  function useRec(r) {
    st.recObj = r;
    st.recorder = r.rec;
    st.chunks = r.chunks;
    st.recStart = r.start;
  }

  function startRecorder() {
    dropRec(st.prevRec);
    st.prevRec = null;
    if (st.recObj && st.recObj.rec === st.recorder) dropRec(st.recObj);
    else if (st.recorder && st.recorder.state !== "inactive") { st.recorder.onstop = null; try { st.recorder.stop(); } catch (e) { /* ignore */ } }
    useRec(makeRecorder());
    st.utterance += 1;
  }

  /* While Ovid thinks or speaks: keep the newest two recorders (each about a
     second apart) so a barge-in has its lead-in. */
  function rotateRecorders() {
    dropRec(st.prevRec);
    st.prevRec = st.recObj;
    useRec(makeRecorder());
  }

  /** You talked over Ovid: stop him, stop the answer, hear the new question. */
  function bargeIn(now) {
    // Pause Ovid at once; whether to drop his answer is decided once the
    // words are known (confirmBarge / resumeAfterPhantom).
    st.bargePending = true;
    st.wasPhase = st.phase;
    try { audio.pause(); } catch (e) { /* ignore */ }
    st.loudTicks = MIN_SPEECH_TICKS; // the trigger itself was loud speech
    if (st.prevRec) {
      // Keep the older recorder (it holds the lead-in), drop the newer.
      dropRec(st.recObj);
      useRec(st.prevRec);
      st.prevRec = null;
    }
    st.utterance += 1;
    st.heardAt = now - 600;
    st.lastPartial = "";
    st.quietAt = 0;
    st.partialAt = now;
    st.loudAt = 0;
    setPhase("hearing", "Hearing you\u2026 (Ovid paused)");
  }

  /** The barge-in was a real question: drop the rest of the answer. */
  function confirmBarge() {
    if (!st.bargePending) return;
    st.bargePending = false;
    st.barged = true;
    stopSpeaking();
    caption(capOvid, "", false);
    var l = llm();
    if (l && l.busy() && l.stop) l.stop();
  }

  /** It was noise or his own echo: carry on where he paused. */
  function resumeAfterPhantom() {
    if (!st.bargePending) return false;
    st.bargePending = false;
    var l = llm();
    if (st.speaking > 0) {
      setPhase("speaking");
      st.clipStart = Date.now();
      if (st.stream) startRecorder();
      try { audio.play().catch(function () { /* the queue moves on */ }); } catch (e) { /* ignore */ }
    } else if (l && l.busy()) {
      setPhase("thinking");
      if (st.stream) startRecorder();
    } else {
      listenAgain();
    }
    return true;
  }

  /** A transcript that is filler, too short, or Ovid's own words echoed. */
  function isPhantom(text) {
    var t = String(text || "").trim();
    if (!/[A-Za-z0-9]/.test(t) || NOISE_WORDS.test(t)) return true;
    if (!st.fallback && st.loudTicks < MIN_SPEECH_TICKS) return true;
    if (st.bargePending && st.recentSpoken.length) {
      var words = t.toLowerCase().match(/[a-z0-9']+/g) || [];
      var said = (st.recentSpoken.join(" ").toLowerCase().match(/[a-z0-9']+/g) || []);
      if (words.length) {
        var hit = 0;
        words.forEach(function (w) { if (said.indexOf(w) !== -1) hit++; });
        if (hit / words.length >= 0.7) return true;
      }
    }
    return false;
  }

  function level() {
    // Byte samples (centre 128) work in every browser.
    st.analyser.getByteTimeDomainData(st.buf);
    var sum = 0;
    for (var i = 0; i < st.buf.length; i++) { var v = (st.buf[i] - 128) / 128; sum += v * v; }
    return Math.sqrt(sum / st.buf.length);
  }

  /** What the browser gave us, for the status line when the mic is silent. */
  function micInfo() {
    var t = st.stream && st.stream.getAudioTracks()[0];
    if (!t) return "no microphone track";
    var name = t.label || "the default microphone";
    var bits = ["\u201c" + name + "\u201d"];
    if (t.muted) bits.push("muted by the system");
    if (!t.enabled) bits.push("disabled");
    if (t.readyState !== "live") bits.push(t.readyState);
    if (st.ctx) bits.push("audio " + st.ctx.state + " " + st.ctx.sampleRate + " Hz");
    return bits.join(", ");
  }

  function watchTrack(stream) {
    var t = stream.getAudioTracks()[0];
    if (!t) return;
    t.onmute = function () { if (st.stream === stream) setPhase(st.phase, "The microphone was muted by the system (" + micInfo() + ")."); };
    t.onunmute = function () { if (st.stream === stream && st.phase === "listening") setPhase("listening"); };
  }

  /* Fallback when the level never moves but the recorder runs (a browser
     whose Web Audio reads silence): find speech from the words themselves.
     The growing recording is re-read every ~1.5 s; words start a turn, and
     the turn is sent once the words stop changing. */
  function fallbackTick(now) {
    if (st.partialBusy || now - st.partialAt < 1500) return;
    st.partialAt = now;
    var b = blob();
    if (!b.size) return;
    var which = st.utterance;
    st.partialBusy = true;
    upload(b, true).then(function (j) {
      if (which !== st.utterance || !st.recorder) return;
      var text = String(j.text || "").trim();
      if (!/[A-Za-z0-9]/.test(text) || NOISE_WORDS.test(text)) {
        if (Date.now() - st.recStart > IDLE_RESTART_MS) { restartRecorder(); }
        return;
      }
      if (st.phase === "listening") setPhase("hearing");
      caption(capYou, text, true);
      if (text === st.lastPartial) { st.lastPartial = ""; finishUtterance(); return; }
      st.lastPartial = text;
      if (Date.now() - st.recStart > cfg.max_audio_seconds * 1000 - 1500) finishUtterance();
    }).catch(function () { /* next tick tries again */ })
      .then(function () { st.partialBusy = false; });
  }

  function restartRecorder() {
    if (!st.recorder) return;
    startRecorder();
  }

  function tick() {
    if (!st.analyser || !st.recorder) return;
    var now = Date.now();
    if (st.ctx && st.ctx.state !== "running") {
      if (!st.blocked) held();
      return;
    }
    if (st.fallback) { fallbackTick(now); return; }
    var lv = level();
    showLevel(lv);
    st.maxLevel = Math.max(st.maxLevel, lv);
    // Exactly zero for a while: the level reading gets nothing. If the
    // recorder still gets audio, listen by the words instead (fallback).
    if (lv === 0) {
      if (!st.zeroSince) st.zeroSince = now;
      if (now - st.zeroSince > 2500 && st.phase === "listening" && !st.maxLevel) {
        var t = st.stream && st.stream.getAudioTracks()[0];
        if (t && !t.muted && t.readyState === "live" && st.chunks.length) {
          st.fallback = true;
          st.fallbackSticky = true;
          st.partialAt = 0;
          st.lastPartial = "";
          if (meter) meter.hidden = true;
          setPhase("listening", "Listening — just talk. (Level meter unavailable in this browser: " + micInfo() + ".)");
          return;
        }
        setPhase("listening", "No sound from " + micInfo() + ". Check that it is not muted and is the input your browser uses.");
        st.zeroSince = now;
      }
    } else if (st.zeroSince) {
      st.zeroSince = 0;
      if (st.phase === "listening") setPhase("listening");
    }
    var gate = Math.max(MIN_LEVEL, st.floor * 3);
    if (st.phase === "thinking" || st.phase === "speaking") {
      if (!st.approved) return;
      if (now - st.recStart > 1000) rotateRecorders();
      var bargeGate;
      if (st.phase === "speaking") {
        // Learn how loud Ovid's own voice comes back through the mic, and
        // only treat clearly louder sound as the user talking over him.
        if (now - st.clipStart < CLIP_GUARD_MS) { st.bargeHist = []; return; }
        bargeGate = Math.max(BARGE_MIN, st.floor * 5, st.echo * 2.2);
        // Learn the echo only from quieter sound, so the user's own voice
        // does not raise the bar it has to clear.
        if (lv < bargeGate) st.echo = st.echo * 0.95 + lv * 0.05;
      } else {
        bargeGate = Math.max(MIN_LEVEL * 2, st.floor * 3);
      }
      var hist = st.bargeHist || (st.bargeHist = []);
      hist.push(lv > bargeGate);
      if (hist.length > BARGE_WINDOW) hist.shift();
      var loud = 0;
      for (var i = 0; i < hist.length; i++) if (hist[i]) loud++;
      if (loud === 1 && hist[hist.length - 1]) st.loudAt = now - 50;
      if (loud >= BARGE_LOUD) { st.bargeHist = []; bargeIn(now); }
      return;
    }
    if (st.phase === "listening") {
      // Track the room's noise floor while nobody talks.
      st.floor = lv < st.floor ? st.floor * 0.9 + lv * 0.1 : st.floor * 0.995 + lv * 0.005;
      if (lv > gate) {
        if (!st.loudAt) st.loudAt = now;
        if (now - st.loudAt >= START_MS) {
          st.heardAt = st.loudAt;
          st.lastPartial = "";
          st.loudTicks = 0;
          st.quietAt = 0;
          st.partialAt = now;
          setPhase("hearing");
        }
      } else {
        st.loudAt = 0;
        if (now - st.recStart > IDLE_RESTART_MS) {
          // Nothing said for a while: drop the silent audio, start afresh.
          restartRecorder();
        }
      }
      return;
    }
    if (st.phase !== "hearing") return;
    if (lv > gate) { st.quietAt = 0; st.loudTicks++; }
    else if (!st.quietAt) st.quietAt = now;
    var tooLong = now - st.recStart > cfg.max_audio_seconds * 1000 - 500;
    if ((st.quietAt && now - st.quietAt >= END_MS) || tooLong) { finishUtterance(); return; }
    if (!st.partialBusy && now - st.partialAt >= PARTIAL_MS) { st.partialAt = now; partial(); }
  }

  function blob() {
    var type = (st.recorder && st.recorder.mimeType) || pickType() || "audio/webm";
    return new Blob(st.chunks.slice(), { type: type });
  }

  function upload(b, isPartial) {
    var fd = new FormData();
    var ext = /ogg/.test(b.type) ? "ogg" : /mp4/.test(b.type) ? "m4a" : "webm";
    fd.append("audio", b, "question." + ext);
    if (isPartial) fd.append("partial", "1");
    return fetch("/voice/transcribe", { method: "POST", credentials: "same-origin", headers: fetchPostHeaders(), body: fd })
      .then(function (r) {
        return r.json().then(function (j) {
          if (!r.ok) throw new Error(j.message || ("HTTP " + r.status));
          return j;
        });
      });
  }

  /** The live words: the growing recording, re-read about once a second. */
  function partial() {
    var b = blob();
    if (!b.size) return;
    var which = st.utterance;
    st.partialBusy = true;
    upload(b, true).then(function (j) {
      if (which !== st.utterance || st.phase !== "hearing") return;
      var text = String(j.text || "").trim();
      if (!text) return;
      caption(capYou, text, true);
      // Words unchanged since the last read: you have finished, even if
      // background noise keeps the level up.
      if (text === st.lastPartial && Date.now() - st.heardAt > 2000) { st.lastPartial = ""; finishUtterance(); return; }
      st.lastPartial = text;
    }).catch(function () { /* the final transcript still comes */ })
      .then(function () { st.partialBusy = false; });
  }

  function finishUtterance() {
    var rec = st.recorder;
    st.utterance += 1; // late partials no longer write the caption
    setPhase("transcribing");
    rec.onstop = function () {
      var b = blob();
      // The mic stays open (to hear a barge-in); only the fallback closes it.
      dropRec(st.prevRec);
      st.prevRec = null;
      st.recorder = null;
      st.recObj = null;
      if (st.fallback) closeMic();
      upload(b, false).then(function (j) {
        var text = String(j.text || "").trim();
        if (isPhantom(text)) {
          // Noise, a filler word or Ovid's own voice: nothing is sent.
          caption(capYou, "", false);
          if (resumeAfterPhantom()) return;
          listenAgain();
          return;
        }
        confirmBarge();
        caption(capYou, text, false);
        caption(capOvid, "", false);
        setPhase("thinking");
        sendWhenFree(text, 0);
      }).catch(function (err) {
        if (resumeAfterPhantom()) return;
        listenAgain();
        setPhase(st.phase, String(err.message || err));
      });
    };
    try { rec.stop(); } catch (e) { closeMic(); }
  }

  /* After a barge-in the interrupted answer takes a moment to stop. */
  function sendWhenFree(text, tries) {
    var l = llm();
    if (!l) return;
    if (l.busy() && tries < 60) { setTimeout(function () { sendWhenFree(text, tries + 1); }, 100); return; }
    l.send(text);
  }

  /* ---------------------------------------------------------- mode, turn */

  function loadStatus() {
    return fetch("/voice/status", { credentials: "same-origin", headers: { Accept: "application/json" } })
      .then(function (r) { return r.json().then(function (j) { if (!r.ok) throw new Error(j.detail || j.message || ("HTTP " + r.status)); return j; }); })
      .then(function (j) {
        cfg = Object.assign(cfg, j);
        fillVoices();
        return j;
      });
  }

  function fillSpeeds() {
    if (!speedSel || speedSel.options.length) return;
    var saved = null;
    try { saved = localStorage.getItem(SPEED_KEY); } catch (e) { saved = null; }
    (cfg.speeds || []).forEach(function (v) {
      var o = document.createElement("option");
      o.value = String(v);
      o.textContent = Number(v).toFixed(1) + "\u00d7";
      speedSel.appendChild(o);
    });
    var vals = (cfg.speeds || []).map(String);
    var want = vals.indexOf(saved) !== -1 ? saved : String(cfg.speed);
    speedSel.value = vals.indexOf(want) !== -1 ? want : (vals[0] || "");
  }

  function fillVoices() {
    fillSpeeds();
    if (!select || select.options.length) return;
    var saved = null;
    try { saved = localStorage.getItem(VOICE_KEY); } catch (e) { saved = null; }
    (cfg.voices || []).forEach(function (v) {
      var o = document.createElement("option");
      o.value = v.id;
      o.textContent = v.label;
      select.appendChild(o);
    });
    var ids = (cfg.voices || []).map(function (v) { return v.id; });
    select.value = ids.indexOf(saved) !== -1 ? saved : (ids.indexOf(cfg.voice) !== -1 ? cfg.voice : (ids[0] || ""));
  }

  function setOn(on, fromUser) {
    st.on = on;
    toggleBtn.setAttribute("aria-pressed", on ? "true" : "false");
    toggleBtn.classList.toggle("active", on);
    html.classList.toggle("voice-mode", on);
    bar.hidden = !on;
    try { sessionStorage.setItem(MODE_KEY, on ? "1" : "0"); } catch (e) { /* ignore */ }
    if (!on) {
      st.approved = false;
      st.bargePending = false;
      try { sessionStorage.removeItem(APPROVED_KEY); } catch (e) { /* ignore */ }
      closeMic();
      stopSpeaking();
      st.blocked = false;
      startBtn.hidden = true;
      caption(capYou, "", false);
      caption(capOvid, "", false);
      setPhase("off");
      return;
    }
    setPhase("checking", "Checking the voice service…");
    loadStatus().then(function (j) {
      if (!st.on) return;
      if (!j.ok) { setPhase("off", j.message || "The voice service is not running."); return; }
      if (j.problems && j.problems.length) { setPhase("off", j.problems[0]); return; }
      if (fromUser && !panelOpen() && llm()) llm().open();
      if (!st.approved) {
        // Carried over from another page of this session: wait for a press.
        held("Voice mode is on. Press Start listening when you want Ovid to listen and talk.");
        return;
      }
      var l = llm();
      if (l && l.busy()) { setPhase("thinking"); return; }
      var carry = takeCarry();
      if (carry && panelOpen()) { speak(carry); return; } // then he listens again
      if (panelOpen()) openMic(); else setPhase("paused");
    }).catch(function (err) {
      setPhase("off", String(err.message || err));
    });
  }

  function approve() {
    st.approved = true;
    try { sessionStorage.setItem(APPROVED_KEY, "1"); } catch (e) { /* ignore */ }
  }

  toggleBtn.addEventListener("click", function () {
    // Inside the click: start Web Audio and unlock playback before any await.
    if (!st.on) { approve(); ensureCtx(); unlockAudio(); }
    setOn(!st.on, true);
  });

  startBtn.addEventListener("click", function () {
    approve(); // the user's own yes, for this tab session
    onGesture();
    if (st.on && !st.stream && panelOpen()) listenAgain();
  });

  stopBtn.addEventListener("click", function () {
    var l = llm();
    if (l && l.busy() && l.stop) { st.barged = true; l.stop(); }
    stopSpeaking();
    caption(capOvid, "", false);
    listenAgain();
  });

  if (speedSel) {
    speedSel.addEventListener("change", function () {
      try { localStorage.setItem(SPEED_KEY, speedSel.value); } catch (e) { /* ignore */ }
      if (st.on && st.phase === "listening") { speak("This is how fast I talk now."); }
    });
  }

  if (select) {
    select.addEventListener("change", function () {
      try { localStorage.setItem(VOICE_KEY, select.value); } catch (e) { /* ignore */ }
      if (st.on && st.phase === "listening") { speak("This is my voice now."); }
    });
  }

  document.addEventListener("ovid2:llm-turn", function (ev) {
    if (!st.on) return;
    var d = ev.detail || {};
    if (d.phase === "start") {
      // A typed question, or the one just spoken. The mic stays open (no new
      // recording of the question) so the user can talk over the answer.
      stopSpeaking();
      st.barged = false;
      st.spokenChars = 0;
      setPhase("thinking");
      if (st.approved && panelOpen()) {
        if (st.fallback) closeMic();
        else if (st.stream) { startRecorder(); st.loudAt = 0; }
        else openMic();
      }
      return;
    }
    if (st.barged) {
      // The answer the user talked over: nothing more of it is spoken.
      if (d.phase === "end") { st.barged = false; st.spokenChars = 0; }
      return;
    }
    if (d.phase === "delta") { speakStreaming(d.text); return; }
    if (d.phase === "end") {
      var rest = "";
      if (d.text) rest = spoken(d.text).slice(st.spokenChars);
      else if (!st.spokenChars) rest = d.notice || "";
      st.spokenChars = 0;
      speak(rest);
    }
  });

  document.addEventListener("ovid2:llm-panel", function (ev) {
    if (!st.on) return;
    if (ev.detail && ev.detail.open) {
      if (st.phase === "paused" || st.phase === "off") afterSpeech();
    } else {
      closeMic();
      stopSpeaking();
      setPhase("paused");
    }
  });

  // Browsers may hold the mic / sound until the user touches the page.
  document.addEventListener("pointerdown", function () { if (st.on) onGesture(); }, true);
  document.addEventListener("keydown", function () { if (st.on) onGesture(); }, true);

  window.Ovid2Voice = {
    active: function () { return st.on; },
    shownIds: shownIds,
    cards: cards,
    say: say,
    set: function (on) { setOn(!!on, true); },
    carryOver: carryOver,
    _checkedHtml: checkedHtml,
  };

  // llm_panel.js drew the chat before this file loaded: draw its cards now.
  if (llm() && llm().rerender) llm().rerender();

  // Never on by default: only this tab's session remembers it, and even then
  // the page waits for Start listening before using the microphone.
  try { localStorage.removeItem(MODE_KEY); } catch (e) { /* older builds kept it here */ }
  var wasOn = false;
  try { wasOn = sessionStorage.getItem(MODE_KEY) === "1"; } catch (e) { wasOn = false; }
  if (wasOn) {
    // The user said yes earlier in this tab: keep listening on this page too
    // (the browser may still ask for a click: Start listening shows then).
    try { st.approved = sessionStorage.getItem(APPROVED_KEY) === "1"; } catch (e) { st.approved = false; }
    setOn(true, false);
  }
})();
