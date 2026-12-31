"""Always-on voice commands: a small Vosk model listens for "Dayı ..." phrases.

Pipeline, one 10 ms frame at a time:

  microphone ─> echo canceller ─> grammar recognizer ─┐
                (WebRTC AEC)  └─> free recognizer ────┴─> commands.accept ─> on_command
  speaker output ─> reverse stream of the canceller

The read-aloud audio is known sample for sample, so it is fed to the canceller
as the far-end reference and removed from the microphone signal - otherwise
the speaker reading "sonraki" would trigger "next" by itself. A text check
(`commands.echoed`) backs it up.

Memory: ~105 MB for the Vosk model, ~2 MB for the canceller (measured).
Only the 10-15 command phrases are decided on; nothing else is kept.
"""

from __future__ import annotations

import json
import os
import queue
import threading
import time
from collections import deque

import numpy as np
import sounddevice as sd

from . import commands
from .speech_threshold import NoiseEstimator
from .streams import streams

RATE = 16000
FRAME = RATE // 100                 # 10 ms, what the canceller wants
CHUNK = 10                          # frames per recognizer call (100 ms)
SPEECH_RATIO = 3.0                  # speech = this many times the room noise...
SPEECH_FLOOR = 150                  # ...and at least this loud (int16 RMS, after AEC)
SPEECH_ONSET_FRAMES = 15            # 150 ms, longer than the start feedback tone
DEBUG = bool(os.environ.get("WHISPERKEY_VOICE_DEBUG"))  # print everything heard
CAPTURE_BEFORE = 2.5                # s of audio kept from before the name was recognized
CAPTURE_GRACE = 1.5                 # s to start talking after a bare name
CAPTURE_PAUSE = 0.8                 # s of quiet that ends the command sentence
CAPTURE_MAX = 5.0                   # s, longest command sentence
VERIFICATION_MAX_AGE = 3.0          # s, maximum wait before verifying a completed capture
STREAM_STALL_TIMEOUT = 5.0          # s without mic callbacks before restarting the stream
STREAM_RESTART_BACKOFF = (0.5, 1.0, 2.0)  # s, bounded increasing restart delays


class Listener:
    def __init__(self, model_path: str, on_command, device=None, log_path=None,
                 transcript_dir=None, command_model: str = "", model_dir=None,
                 language: str = "tr", command_device: str = "cpu",
                 start_limit: int = 3, rejection_limit: int = 12, limit_window: float = 600.0):
        self.model_path = model_path
        # second stage: a small Whisper on the CPU reads the sentence after
        # the wake name ("" = first stage only)
        self.command_model = command_model
        self.command_device = command_device    # cpu | cuda | auto
        self.model_dir = model_dir
        self.language = language
        self._model = None
        self._model_failed = False
        self._model_lock = threading.Lock()
        self._verification_lock = threading.Lock()
        self._rate_lock = threading.Lock()
        self._limit_window = limit_window
        self._limits = {"start": start_limit, "rejection": rejection_limit}
        self._events = {kind: deque() for kind in self._limits}
        self._ring: deque = deque(maxlen=int(CAPTURE_BEFORE * 100))   # 10 ms frames
        self._capture = None
        self._capture_done = None
        self._capture_started = 0.0
        self._capture_result: dict = {}
        self._capture_state = "idle"
        self._capture_grace = 0.0
        self.log_path = log_path                # command decisions, for tuning (jsonl)
        self.transcript_dir = transcript_dir    # everything heard, per day (opt-in)
        self._pending = None                    # (time, grammar result) awaiting the free one
        self.on_command = on_command            # on_command(action, phrase)
        self.device = device
        self.state = "idle"                     # idle | reading | dictating
        self.playing_text = ""                  # sentence the speaker is saying
        self.last_speech = 0.0                  # monotonic time of the last loud frame
        self.last_confirmed_speech = 0.0
        self._loud_frames = 0
        self._dictation_started_at = None
        self._speech_lock = threading.Lock()
        self._mic: queue.Queue = queue.Queue(maxsize=500)
        self._far: deque = deque()              # 16 kHz int16 samples from the speaker
        self._far_lock = threading.Lock()
        self._running = False
        self._generation = 0
        self._lifecycle_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._recent: deque = deque(maxlen=6)   # (time, free final text)
        self._peak_rms = 0.0
        self._level_at = 0.0
        self._noise_estimator = NoiseEstimator()
        self._partial = ""

    # ------------------------------------------------------------ speaker tap

    def feed_far(self, samples: np.ndarray, rate: int) -> None:
        """Called from the speaker's audio callback with what it just played."""
        if not self._running or not len(samples):
            return
        n = int(len(samples) * RATE / rate)
        idx = np.linspace(0, len(samples) - 1, n)
        res = np.interp(idx, np.arange(len(samples)), samples.astype(np.float32))
        with self._far_lock:
            self._far.extend(res.astype(np.int16).tolist())
            # never let the reference run far ahead (e.g. after a pause)
            while len(self._far) > RATE:
                self._far.popleft()

    def _far_frame(self) -> np.ndarray:
        with self._far_lock:
            if len(self._far) >= FRAME:
                return np.array([self._far.popleft() for _ in range(FRAME)], np.int16)
        return np.zeros(FRAME, np.int16)

    # ------------------------------------------------------------ run

    def start(self) -> None:
        with self._lifecycle_lock:
            if self._running:
                return
            self._generation += 1
            gen = self._generation
            self._running = True
            self._stop_event = threading.Event()
        threading.Thread(target=self._run, args=(gen,), daemon=True).start()

    def stop(self) -> None:
        with self._lifecycle_lock:
            self._generation += 1
            self._running = False
            self._stop_event.set()
        try:
            self._mic.put_nowait(None)
        except queue.Full:
            pass

    def _callback(self, indata, frames, _time, _status) -> None:
        try:
            self._mic.put_nowait((time.monotonic(), indata[:, 0].copy()))
        except queue.Full:
            pass                                # recognizer fell behind; drop

    def _fail(self, message: str, exc: BaseException, *, gen: int | None = None) -> None:
        # the thread ends here; the app is told, so it can show it and let the
        # user switch voice commands off and on again. A listener that was
        # stopped on purpose has nothing to report.
        with self._lifecycle_lock:
            if not self._running or (gen is not None and self._generation != gen):
                return
            self._generation += 1
            self._running = False
            self._stop_event.set()
        try:
            self._mic.put_nowait(None)
        except queue.Full:
            pass
        print(f"[warning] voice commands off - {message}: {exc}")
        self.on_command("voice_error", message)

    def _run(self, gen: int | None = None) -> None:
        with self._lifecycle_lock:
            if gen is None:
                gen = self._generation
            if not self._running or self._generation != gen:
                return
            stop_event = self._stop_event

        def still_running() -> bool:
            with self._lifecycle_lock:
                return self._running and self._generation == gen

        try:
            from livekit import rtc
            from vosk import KaldiRecognizer, Model, SetLogLevel
        except ImportError as exc:
            self._fail("voice packages not installed", exc, gen=gen)
            return

        SetLogLevel(-1)
        try:
            model = Model(self.model_path)
        except Exception as exc:
            missing = not os.path.isdir(self.model_path)
            self._fail("voice model not found" if missing else "voice model failed to load",
                       exc, gen=gen)
            return
        if not still_running():
            return
        free = KaldiRecognizer(model, RATE)
        active_grammar = None
        # auto gain: a command said from across the room arrives several times
        # quieter than one said into the microphone
        apm = rtc.AudioProcessingModule(echo_cancellation=True, high_pass_filter=True,
                                        noise_suppression=True, auto_gain_control=True)
        owner = object()

        def open_stream():
            return streams.start_pausable(
                owner,
                sd.InputStream,
                is_running=still_running,
                on_reopen_error=lambda exc: self._fail("microphone did not open", exc, gen=gen),
                samplerate=RATE,
                channels=1,
                dtype="int16",
                blocksize=FRAME,
                device=self.device,
                callback=self._callback,
            )

        try:
            stream = open_stream()
        except Exception as exc:
            self._fail("microphone did not open", exc, gen=gen)
            return
        if stream is None:
            return
        print("[whisperkey] voice commands on")

        try:
            batch: list[bytes] = []
            last_block = time.monotonic()
            attempts = 0
            while still_running():
                try:
                    item = self._mic.get(timeout=0.5)
                except queue.Empty:
                    if time.monotonic() - last_block < STREAM_STALL_TIMEOUT:
                        continue
                    # A clock jump on resume is one stall, not a series of failures.
                    streams.close_pausable(owner)
                    error = TimeoutError("no microphone audio")
                    while attempts < len(STREAM_RESTART_BACKOFF):
                        delay = STREAM_RESTART_BACKOFF[attempts]
                        attempts += 1
                        if stop_event.wait(delay) or not still_running():
                            return
                        try:
                            if open_stream() is None:
                                return
                        except Exception as exc:
                            error = exc
                            continue
                        batch.clear()
                        last_block = time.monotonic()
                        break
                    else:
                        self._fail("microphone stream stalled", error, gen=gen)
                        return
                    continue
                if item is None:
                    continue
                # A successful open isn't enough. Even a silent block is proof
                # that the device has started delivering data again.
                last_block = time.monotonic()
                attempts = 0
                captured_at, mic = item
                if len(mic) != FRAME:
                    continue
                far = rtc.AudioFrame(self._far_frame().tobytes(), RATE, 1, FRAME)
                apm.process_reverse_stream(far)
                frame = rtc.AudioFrame(mic.tobytes(), RATE, 1, FRAME)
                apm.process_stream(frame)
                clean = bytes(frame.data.cast("B"))
                pcm = np.frombuffer(clean, np.int16)
                rms = float(np.sqrt(np.mean(pcm.astype(np.float32) ** 2)))
                self._peak_rms = max(self._peak_rms, rms)
                self._track_speech(rms, captured_at)
                self._ring.append(pcm)
                if self._capture is not None:
                    self._capture.append(pcm)
                    self._capture_tick()
                batch.append(clean)
                if len(batch) < CHUNK:
                    continue
                chunk, batch = b"".join(batch), []

                # Settings can change the phrases without a state transition.
                grammar = commands.grammar(self.state)
                if grammar != active_grammar:
                    gram = KaldiRecognizer(model, RATE, json.dumps(grammar, ensure_ascii=False))
                    gram.SetWords(True)
                    active_grammar = grammar

                free_final = free.AcceptWaveform(chunk)
                if free_final:
                    text = json.loads(free.Result()).get("text", "")
                    if text:
                        self._recent.append((time.monotonic(), text))
                        if DEBUG:
                            print(f"[voice] heard: {text!r}")
                        if commands.sounds_like_wake(text):
                            self._log("heard", text)
                        self._transcribe(text)
                    self._partial = ""
                else:
                    # words still coming = still talking, even if quietly
                    partial = json.loads(free.PartialResult()).get("partial", "")
                    if partial != self._partial:
                        self._partial = partial
                        if partial:
                            self.last_speech = time.monotonic()
                if gram.AcceptWaveform(chunk):
                    result = json.loads(gram.Result())
                    text = result.get("text", "")
                    if self._capture is not None:
                        pass                        # the second stage is already listening
                    elif (self.command_model and self.state != "dictating"
                            and commands.addresses_me(text)):
                        # "<name> ...": hand the sentence to Whisper (second stage)
                        self._start_capture(result)
                    elif (text in commands.phrases(self.state)
                          and (commands.phrases(self.state)[text] != "dictate"
                               or not self._blocked(text, self.state))):
                        # the grammar recognizer finishes first; give the free one a
                        # moment to finish the same words before judging
                        self._pending = (time.monotonic(), result)
                        self._attention(result)
                if self._capture_done is not None:
                    self._second_stage(*self._capture_done, free)
                    self._capture_done = None
                if self._pending and (free_final or time.monotonic() - self._pending[0] > 0.8):
                    result, self._pending = self._pending[1], None
                    self._decide(result, free)
                if DEBUG and time.monotonic() - self._level_at > 5:
                    self._level_at = time.monotonic()
                    print(f"[voice] mic peak rms={self._peak_rms:.0f} noise={self._noise_estimator.noise:.0f}")
                    self._peak_rms = 0.0
        finally:
            try:
                streams.close_pausable(owner)
            except Exception:
                pass

    def begin_dictation(self, started_at: float) -> None:
        with self._speech_lock:
            self._dictation_started_at = started_at
            self._loud_frames = 0
            self.last_confirmed_speech = 0.0

    def _track_speech(self, rms: float, captured_at: float) -> None:
        # Keep the original silence signal; only dictation onset needs stability.
        noise = self._noise_estimator.update(rms)
        loud = rms > max(SPEECH_FLOOR, SPEECH_RATIO * noise)
        if loud:
            self.last_speech = time.monotonic()
        with self._speech_lock:
            # Queued microphone frames can predate the recording too.
            if self._dictation_started_at is None or captured_at <= self._dictation_started_at:
                return
            if loud:
                self._loud_frames += 1
                if self._loud_frames >= SPEECH_ONSET_FRAMES:
                    self.last_confirmed_speech = captured_at
            else:
                self._loud_frames = 0

    # ------------------------------------------------------------ rate limits

    def _limited(self, kind: str) -> bool:
        events = self._events[kind]
        now = time.monotonic()
        while events and now - events[0] >= self._limit_window:
            events.popleft()
        limit = self._limits[kind]
        return self._limit_window > 0 and limit > 0 and len(events) >= limit

    def _record_event(self, kind: str) -> None:
        if self._limit_window <= 0 or self._limits[kind] <= 0 or self._limited(kind):
            return
        self._events[kind].append(time.monotonic())
        if self._limited(kind):
            message = ("Voice dictation start limit reached" if kind == "start"
                       else "Voice command rejection limit reached")
            self._log("rate_limit", message, kind)
            self.on_command("rate_limit", message)

    def _blocked(self, phrase: str, state: str) -> bool:
        with self._rate_lock:
            return self._limited("rejection") or (
                commands.phrases(state).get(phrase) == "dictate" and self._limited("start"))

    def _dispatch(self, action: str, text: str) -> None:
        if action != "dictate":
            self.on_command(action, text)
            return
        with self._rate_lock:
            if not (self._limited("start") or self._limited("rejection")):
                if self.on_command(action, text):
                    self._record_event("start")

    # ------------------------------------------------------------ second stage

    def _start_capture(self, result: dict) -> None:
        """The name was heard: keep the last seconds (the name and whatever
        followed it is already in the past) and listen on until a pause."""
        if (self._verification_lock.locked()
                or self._blocked(result.get("text", ""), self.state)):
            return
        self._attention(result, force=True)
        self.on_command("wake", result.get("text", ""))
        self._capture = list(self._ring)[-int(CAPTURE_BEFORE * 100):]
        self._capture_started = time.monotonic()
        # a bare name ("dayı" ... pause ... "kapat") waits a moment for the rest
        bare = len(result.get("text", "").split()) == 1
        self._capture_grace = CAPTURE_GRACE if bare else 0.0
        self._capture_result = result
        self._capture_state = self.state

    def _capture_tick(self) -> None:
        now = time.monotonic()
        # a whole phrase ("dayı kapat") was already over when it was recognized:
        # end as soon as it is quiet; a bare name waits for the rest
        if self._capture_grace:
            quiet = now - max(self.last_speech, self._capture_started + self._capture_grace)                 > CAPTURE_PAUSE
        else:
            quiet = now - self.last_speech > CAPTURE_PAUSE
        if quiet or now - self._capture_started > CAPTURE_MAX:
            audio = np.concatenate(self._capture).astype(np.float32) / 32768.0
            self._capture = None
            self._capture_done = (audio, self._capture_result, self._capture_state)

    def _second_stage(self, audio, result: dict, state: str, free) -> None:
        """Whisper reads the captured sentence; the verb in it is the command.
        If Whisper finds none, the first stage's own verdict still applies."""
        deadline = time.monotonic() + VERIFICATION_MAX_AGE
        heard = " ".join(t for at, t in self._recent if time.monotonic() - at < 6.0)
        heard += " " + json.loads(free.PartialResult()).get("partial", "")

        def work():
            try:
                verify()
            finally:
                self._verification_lock.release()

        def verify():
            if self._blocked(result.get("text", ""), state):
                return
            text = self._whisper(audio, deadline=deadline)
            if text is None:
                return
            action = commands.intent(text, state) if text else None
            phrase = result.get("text", "")
            conf = [w.get("conf", 1.0) for w in result.get("result", [])]
            if action is None and phrase in commands.phrases(state):
                if commands.accept(phrase, conf, heard):
                    action = commands.phrases(state)[phrase]
            print(f"[voice] second stage: {text!r} -> {action}")
            self._log("whisper", text, action or "", conf)
            if action:
                self._recent.clear()
                self._dispatch(action, text)
            else:
                with self._rate_lock:
                    self._record_event("rejection")
                self.on_command("unheard", text)

        # Reserve the worker before spawning it so old commands cannot queue up.
        if not self._verification_lock.acquire(blocking=False):
            return
        try:
            threading.Thread(target=work, daemon=True).start()
        except RuntimeError:
            self._verification_lock.release()
            raise

    def _whisper(self, audio, deadline: float | None = None) -> str | None:
        with self._model_lock:
            # Only waiting counts toward expiry; a cold model may take longer to load.
            if deadline is not None and time.monotonic() >= deadline:
                return None
            if self._model is None:
                if self._model_failed:
                    return ""
                try:
                    from faster_whisper import WhisperModel

                    from .engine import _enable_cuda_dlls, cuda_available

                    # measured with "base": CPU int8 ~0.9 s per command, process RAM
                    # ~450 MB; GPU ~0.3 s, but the CUDA runtime adds ~700 MB of RAM
                    gpu = self.command_device == "cuda" or (
                        self.command_device == "auto" and cuda_available())
                    if gpu:
                        _enable_cuda_dlls()
                    self._model = WhisperModel(self.command_model,
                                               device="cuda" if gpu else "cpu",
                                               compute_type="float16" if gpu else "int8",
                                               download_root=self.model_dir)
                except Exception as exc:
                    self._model_failed = True
                    print(f"[warning] could not load command model {self.command_model!r}: "
                          f"{exc}. Using first-stage commands only.")
                    return ""
            names = ", ".join(sorted(commands.wake_names()))
            prompt = ", ".join(list(commands.WAKE) + list(commands.READING)[:4]) or names
            try:
                segs, _ = self._model.transcribe(audio, language=self.language,
                                                 beam_size=1, vad_filter=False,
                                                 initial_prompt=prompt)
                return " ".join(s.text.strip() for s in segs).strip()
            except Exception as exc:
                print(f"[warning] command transcription failed: {exc}")
                return ""

    def warm_command_model(self) -> None:
        if self.command_model:
            threading.Thread(target=lambda: self._whisper(np.zeros(RATE, np.float32)),
                             daemon=True).start()

    def _attention(self, result: dict, force: bool = False) -> None:
        """While reading, a sure "<name> ..." means you are talking to it: stop
        talking over you at once, so the command is heard in silence (the
        decision itself comes a moment later, and may still say no)."""
        if self.state != "reading" or not self.playing_text:
            return
        phrase = result.get("text", "")
        conf = [w.get("conf", 1.0) for w in result.get("result", [])]
        if force or (commands.addresses_me(phrase) and conf and min(conf) >= 0.9):
            self.on_command("attention", phrase)

    def _transcribe(self, text: str) -> None:
        """Everything the free recognizer heard, one line each, per day (opt-in).
        Lines heard while the speaker reads are marked: they may be its echo."""
        if not self.transcript_dir:
            return
        try:
            os.makedirs(self.transcript_dir, exist_ok=True)
            path = os.path.join(self.transcript_dir, time.strftime("%Y-%m-%d") + ".txt")
            mark = " [reading]" if self.playing_text else ""
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%H:%M:%S')}{mark} {text}\n")
        except OSError:
            pass

    def _log(self, kind: str, heard: str, phrase: str = "", conf=()) -> None:
        """One line per command decision or wake-like phrase: the tuning data.

        Only these few lines are written - never ordinary speech. Capped at
        ~1 MB, then it starts over.
        """
        if not self.log_path:
            return
        try:
            if os.path.exists(self.log_path) and os.path.getsize(self.log_path) > 1_000_000:
                os.replace(self.log_path, self.log_path + ".old")
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"t": time.strftime("%Y-%m-%d %H:%M:%S"), "kind": kind,
                                    "state": self.state, "phrase": phrase,
                                    "conf": [round(c, 2) for c in conf], "heard": heard,
                                    "noise": round(self._noise_estimator.noise)}, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _decide(self, result: dict, free) -> None:
        phrase = result.get("text", "")
        table = commands.phrases(self.state)
        if phrase not in table:
            return
        conf = [w.get("conf", 1.0) for w in result.get("result", [])]
        now = time.monotonic()
        heard = " ".join(t for at, t in self._recent if now - at < 4.0)
        heard += " " + json.loads(free.PartialResult()).get("partial", "")
        ok = commands.accept(phrase, conf, heard)
        if self.state == "reading":
            if commands.echoed(phrase, self.playing_text):
                print(f"[voice] ignored '{phrase}' - it is in the sentence being read")
                self._log("echo", heard.strip(), phrase, conf)
                return
            # the free recognizer hears the speaker more than you while reading
            # (reading controls only - closing a session needs both to agree)
            ok = ok or (table[phrase] in commands.READING_ACTIONS
                        and commands.trusted_alone(conf))
        print(f"[voice] {phrase!r} conf={[round(c, 2) for c in conf]} "
              f"free={heard.strip()!r} -> {'yes' if ok else 'no'}")
        self._log("accepted" if ok else "rejected", heard.strip(), phrase, conf)
        if ok:
            self._recent.clear()
            self._dispatch(table[phrase], phrase)
