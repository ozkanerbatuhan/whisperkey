"""Read text aloud with a local Piper or Kokoro voice: play, pause, seek, chapters, speed.

The text comes from a file (`tts_source`) that something else keeps writing -
for example a Claude Code Stop hook that saves the last answer. One key
toggles play/pause; when the file has changed since the last reading, the
next press starts the new text from the top. Headings and bold-label
paragraphs become chapters, like the chapters of a video.

Thread layout:
  caller       toggle()/faster()/slower() - from the hook thread, kept short
  synth        one background thread renders sentences in order
  audio        sounddevice callback pulls samples from the current sentence

Speed changes re-render the current sentence and jump to the same relative
position, so the change is heard at once instead of at the next sentence.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path

import numpy as np
import sounddevice as sd

from .config import clamp_tts_speed
from .reading import chapters, decode_text, sentences
from .streams import streams

log = logging.getLogger(__name__)
SPEED_STEP = 0.1
SECONDS_PER_CHAR = 0.065        # rough estimate at 1x until a sentence is rendered
LOOKAHEAD_SECONDS = 60.0        # seconds of audio ahead of the playback cursor
RETAIN_BEHIND = 2               # prior sentences kept in memory for short back-seeks


class Speaker:
    def __init__(self, voice_path: str, source: str, speed: float = 1.5,
                 device: str | None = None,
                 on_error: Callable[[str], None] | None = None,
                 on_voice_rejected: Callable[[str, str], None] | None = None,
                 loader: Callable[[str], object] | None = None,
                 engine: str = "piper"):
        self.voice_path = voice_path
        self.on_error = on_error        # short message for the overlay, from any thread
        self.on_voice_rejected = on_voice_rejected
        self._loader = loader
        self._engine = engine
        self.source = Path(source).expanduser()
        # Clamp here too, not only in set_speed(): a hand-edited config value
        # must not read outside the range until the first speed key press.
        self.speed = clamp_tts_speed(speed, engine)
        self.device = device
        self._voice = None
        self._loaded_path = voice_path
        self._desired_path = voice_path
        self._voice_seq = 0
        self._loading_seq: int | None = None
        self._last_error: Exception | None = None
        self._last_error_seq: int | None = None
        self._voice_cond = threading.Condition()
        self._reading_voice = None
        self._lock = threading.RLock()
        self._wake = threading.Condition(self._lock)

        self._parts: list[str] = []
        self._starts: list[int] = []    # first sentence of each chapter
        self._titles: list[str] = []
        self._audio: list[np.ndarray | None] = []
        self._lengths: dict[int, int] = {}      # sample counts of rendered/evicted sentences
        self._idx = 0                   # sentence being played
        self._pos = 0                   # sample offset inside it
        self._pos_ratio: float | None = None  # unresolved seek inside not-yet-rendered audio
        self._gen = 0                   # bumps on new text / speed change
        self._mtime: float | None = 0.0
        self._stream = None
        self.state = "idle"             # idle | playing | paused
        self.tap = None                 # tap(samples, rate): what was just played (echo reference)
        threading.Thread(target=self._synth_loop, daemon=True).start()

    # ------------------------------------------------------------ voice

    def warm(self) -> None:
        """Load the voice and render one word; the first real call is then fast."""
        with self._voice_cond:
            if self._loading_seq is not None:
                return
            if self._voice is not None and self._loaded_path == self._desired_path:
                return
            if self._last_error is not None and self._last_error_seq == self._voice_seq:
                return
            self._start_load_locked(self._desired_path, report_error=False)

    def _select_voice(self, voice_path: str) -> None:
        with self._voice_cond:
            if voice_path == self._desired_path:
                if self._loading_seq is not None:
                    return
                if self._voice is not None and self._loaded_path == voice_path:
                    return
                if self._last_error is None:
                    # Never loaded and unchanged: stay lazy until warm() or start().
                    return
            if self._voice is not None and voice_path == self._loaded_path:
                # Reverted to the already-loaded voice while another load was in flight.
                self._desired_path = voice_path
                self._voice_seq += 1
                self._loading_seq = None
                self.voice_path = voice_path
                self._voice_cond.notify_all()
                return
            self._desired_path = voice_path
            self._start_load_locked(voice_path, report_error=True)

    def _start_load_locked(self, path: str, *, report_error: bool) -> int:
        self._voice_seq += 1
        seq = self._voice_seq
        self._loading_seq = seq
        self._last_error = None
        self._last_error_seq = None
        threading.Thread(
            target=self._load_voice_worker,
            args=(seq, path, report_error),
            daemon=True,
        ).start()
        return seq

    def _load_voice_worker(self, seq: int, path: str, report_error: bool) -> None:
        try:
            if self._loader is None:
                from piper import PiperVoice

                voice = PiperVoice.load(path)
            else:
                voice = self._loader(path)
            with self._voice_cond:
                if seq != self._voice_seq:
                    return
            for _ in voice.synthesize("hazır" if self._loader is None else "ready"):
                pass
        except Exception as exc:
            with self._voice_cond:
                stale = seq != self._voice_seq
                if not stale:
                    self._loading_seq = None
                    self._last_error = exc
                    self._last_error_seq = seq
                    if report_error or self._voice is not None:
                        self._desired_path = self._loaded_path
                    self._voice_cond.notify_all()
            if not stale:
                if report_error and self.on_voice_rejected is not None:
                    self.on_voice_rejected(path, self._loaded_path)
                self._report_voice_error(path, exc, notify=report_error)
            return

        with self._voice_cond:
            if seq != self._voice_seq:
                return
            self._voice = voice
            self._loaded_path = path
            self.voice_path = path
            self._loading_seq = None
            self._last_error = None
            self._last_error_seq = None
            self._voice_cond.notify_all()

    def _report_voice_error(self, path: str, exc: Exception, *, notify: bool) -> None:
        log.error("read aloud: cannot use voice %s: %s", path, exc)
        if notify and self.on_error is not None:
            self.on_error("voice not found" if isinstance(exc, FileNotFoundError)
                          else "read aloud failed")

    def _voice_ready(self):
        while True:
            with self._voice_cond:
                waited_seq = self._loading_seq
                if waited_seq is not None:
                    while self._loading_seq == waited_seq:
                        self._voice_cond.wait()
                    if self._loading_seq is not None:
                        continue
                    if self._voice is not None:
                        return self._voice
                    if self._last_error is not None and self._last_error_seq == self._voice_seq:
                        raise self._last_error
                    continue
                if self._voice is not None and self._loaded_path == self._desired_path:
                    return self._voice
                seq = self._start_load_locked(self._desired_path, report_error=False)
                while self._loading_seq == seq:
                    self._voice_cond.wait()
                if self._loading_seq is not None:
                    continue
                if self._voice is not None:
                    return self._voice
                if self._last_error is not None:
                    raise self._last_error

    @property
    def rate(self) -> int:
        if self._reading_voice is not None:
            return self._reading_voice.config.sample_rate
        return self._voice_ready().config.sample_rate

    def _render(self, text: str, speed: float, voice=None) -> np.ndarray:
        if voice is None:
            voice = self._voice_ready()
        if self._loader is None:
            from piper import SynthesisConfig

            cfg = SynthesisConfig(length_scale=1.0 / speed)
            raw_chunks = voice.synthesize(text, syn_config=cfg)
        else:
            raw_chunks = voice.synthesize(text, speed=speed)
        chunks = [c.audio_int16_array for c in raw_chunks]
        audio = np.concatenate(chunks) if chunks else np.zeros(0, np.int16)
        rate = voice.config.sample_rate
        # a short breath between sentences
        return np.concatenate([audio, np.zeros(int(rate * 0.12 / speed), np.int16)])

    def _synth_loop(self) -> None:
        while True:
            with self._wake:
                while (todo := self._next_missing()) is None:
                    self._wake.wait()
                gen, speed, text = self._gen, self.speed, self._parts[todo]
                voice = self._reading_voice
            try:
                audio = self._render(text, speed, voice)
            except Exception as exc:
                # Drop this reading, so the loop does not retry the same
                # sentence forever; the thread itself must stay alive.
                with self._wake:
                    stale = gen != self._gen
                    if not stale:
                        self._gen += 1
                        self._parts, self._starts, self._titles = [], [], []
                        self._audio = []
                        self._lengths = {}
                        self._reading_voice = None
                        self._idx = self._pos = 0
                        self._pos_ratio = None
                if not stale:
                    self._fail(exc)
                continue
            with self._lock:
                # The reader may have jumped away while synthesis was in flight.
                if gen == self._gen and todo == self._next_missing():
                    self._lengths[todo] = len(audio)
                    self._audio[todo] = audio
                    # A seek into this sentence may have happened before it was
                    # rendered; apply the saved relative position now that we know
                    # the real sample count.
                    if todo == self._idx and self._pos_ratio is not None:
                        self._pos = int(self._pos_ratio * len(audio))
                        self._pos = min(self._pos, max(0, len(audio) - 1))
                        self._pos_ratio = None

    def _fail(self, exc: Exception) -> None:
        """Stop reading after a voice error and tell the user (the path goes to the log)."""
        log.error("read aloud: cannot use voice %s: %s", self._desired_path, exc)
        self.stop()
        if self.on_error is not None:
            self.on_error("voice not found" if isinstance(exc, FileNotFoundError)
                          else "read aloud failed")

    def _lookahead(self):
        """Buffer about a minute, always including the next sentence."""
        left = int(self._rate_or_default() * LOOKAHEAD_SECONDS) + self._pos
        for i in range(self._idx, len(self._audio)):
            yield i
            audio = self._audio[i]
            if audio is None:
                break
            left -= len(audio)
            if left <= 0 and i > self._idx:
                break

    def _next_missing(self) -> int | None:
        return next((i for i in self._lookahead() if self._audio[i] is None), None)

    # ------------------------------------------------------------ playback

    def _callback(self, out, frames, _time, _status) -> None:
        out.fill(0)
        filled = 0
        with self._lock:
            while filled < frames and self._idx < len(self._parts):
                cur = self._audio[self._idx]
                if cur is None:
                    break               # renderer is behind; silence for now
                take = min(frames - filled, len(cur) - self._pos)
                out[filled:filled + take, 0] = cur[self._pos:self._pos + take]
                filled += take
                self._pos += take
                if self._pos >= len(cur):
                    self._idx += 1
                    self._pos = 0
                    drop = self._idx - RETAIN_BEHIND - 1
                    if drop >= 0:
                        self._audio[drop] = None
                    self._wake.notify()
            done = self._idx >= len(self._parts)
            rate = self._rate_or_default()
        if self.tap is not None and filled:
            self.tap(out[:filled, 0], rate)
        if done:
            self.state = "idle"
            raise sd.CallbackStop

    def _open_stream(self) -> None:
        self._close_stream()
        self._stream = streams.start(
            sd.OutputStream, samplerate=self.rate, channels=1, dtype="int16",
            device=self.device, callback=self._callback, blocksize=1024,
        )

    def _close_stream(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                streams.close(stream)
            except Exception:
                pass

    # ------------------------------------------------------------ commands

    def _source_mtime(self) -> float:
        try:
            return self.source.stat().st_mtime
        except OSError:
            return 0.0

    def configure(self, source: str, speed: float, voice_path: str | None = None) -> None:
        """Apply Settings without a restart. A new source file resets the
        mtime mark, so its next press starts it from the top even when it is
        older than the text that was read last."""
        path = Path(source).expanduser()
        if path != self.source:
            self.source = path
            # A missing file also reports 0.0, so keep a path change distinct.
            self._mtime = None
        if voice_path:
            self._select_voice(str(voice_path))
        self.set_speed(speed)

    def toggle(self) -> str:
        """Play / pause / resume. A newer source file restarts from the top."""
        fresh = self._mtime is None or self._source_mtime() > self._mtime
        if self.state == "playing":
            self.pause()
        elif self.state == "paused" and not fresh:
            self.resume()
        else:
            self.start()
        return self.state

    def _tell(self, message: str) -> None:
        """Short overlay text. The path stays in the log, as `_fail` does."""
        log.error("read aloud: %s: %s", message, self.source)
        if self.on_error is not None:
            self.on_error(message)

    def start(self) -> None:
        if not self.source.is_file():
            self._tell("file not found")
            return
        try:
            raw = decode_text(self.source.read_bytes())
        except OSError as exc:
            log.error("read aloud: cannot read %s: %s", self.source, exc)
            self._tell("file not found")
            return
        parts, starts, titles = [], [], []
        for title, body in chapters(raw):
            lines = sentences(body)
            if not lines:
                lines = [title]
            starts.append(len(parts))
            titles.append(title)
            parts += lines
        if not parts:
            self._tell("nothing to read")
            return
        try:
            voice = self._voice_ready()
        except Exception as exc:
            self._fail(exc)
            return
        with self._wake:
            self._mtime = self._source_mtime()
            self._gen += 1
            self._reading_voice = voice
            self._parts = parts
            self._starts, self._titles = starts, titles
            self._audio = [None] * len(parts)
            self._lengths = {}
            self._idx = self._pos = 0
            self._pos_ratio = None
            self._wake.notify()
        self._play_stream(parts)

    def _play_stream(self, parts: list[str]) -> None:
        with self._lock:
            if self._parts is not parts:
                return
        try:
            self._open_stream()
        except Exception as exc:
            self._fail(exc)
            return
        with self._lock:
            # Synthesis may have failed or playback finished while opening the stream.
            if self._parts is parts and self._idx < len(parts):
                self.state = "playing"

    def pause(self) -> None:
        if self.state == "playing":
            self.state = "paused"
            self._close_stream()

    def resume(self) -> None:
        with self._lock:
            if self.state != "paused":
                return
            parts = self._parts
        self._play_stream(parts)

    def stop(self) -> None:
        self.state = "idle"
        self._close_stream()

    def faster(self) -> float:
        return self.set_speed(self.speed + SPEED_STEP)

    def slower(self) -> float:
        return self.set_speed(self.speed - SPEED_STEP)

    def set_speed(self, speed: float) -> float:
        speed = clamp_tts_speed(speed, self._engine)
        if speed == self.speed:
            return speed
        with self._lock:
            idx = self._idx
            self.speed = speed
            self._gen += 1
            gen = self._gen
            busy = idx < len(self._parts)
            if not busy:
                self._audio = [None] * len(self._parts)
                self._lengths = {}
                return speed
            text = self._parts[idx]
            voice = self._reading_voice
        # render the current sentence right here so the change is heard at once
        audio = self._render(text, speed, voice)
        with self._wake:
            if self._gen != gen:
                return speed
            # A seek can land while the sentence is rendered above. Its offset counts
            # samples at the old speed, so carry the position over as a ratio.
            cur = self._audio[self._idx] if self._idx < len(self._audio) else None
            if cur is not None:
                self._pos_ratio = self._pos / len(cur) if len(cur) else None
            self._pos = 0
            self._audio = [None] * len(self._parts)
            self._lengths = {}
            if self._idx == idx:
                self._audio[idx] = audio
                self._lengths[idx] = len(audio)
                self._pos = min(int((self._pos_ratio or 0.0) * len(audio)), max(0, len(audio) - 1))
                self._pos_ratio = None
            self._wake.notify()
        return speed

    # ------------------------------------------------------------ chapters / seek

    def _jump(self, idx: int, pos: int = 0, ratio: float | None = None) -> None:
        """Move to sentence `idx`, optionally at a sample offset within it.

        `ratio` is used when the target sentence is not rendered yet: the real
        sample offset is applied once its audio exists.
        """
        with self._wake:
            if not self._parts:
                return
            self._idx = max(0, min(len(self._parts) - 1, idx))
            self._pos = max(0, pos)
            self._pos_ratio = ratio
            # A large jump must release the old buffer in both directions.
            lo = max(0, self._idx - RETAIN_BEHIND)
            hi = max(self._lookahead(), default=self._idx)
            for i in range(len(self._audio)):
                if not lo <= i <= hi:
                    self._audio[i] = None
            self._wake.notify()
            finished = self.state == "idle"
            parts = self._parts
        if finished:                    # jumping back into a finished text replays it
            self._play_stream(parts)

    def chapter(self) -> int:
        with self._lock:
            return max([c for c, s in enumerate(self._starts) if s <= self._idx], default=0)

    def next_chapter(self) -> None:
        c = self.chapter()
        if c + 1 < len(self._starts):
            self._jump(self._starts[c + 1])

    def prev_chapter(self) -> None:
        """Back to the start of this chapter; again within 2 s - the previous one."""
        c = self.chapter()
        durs = self._durations()
        into = sum(durs[self._starts[c]:self._idx]) + self._pos / self._rate_or_default()
        self._jump(self._starts[c - 1] if into < 2.0 and c > 0 else self._starts[c])

    def seek(self, fraction: float) -> None:
        with self._lock:
            durs = self._durations_locked()
            audio = list(self._audio)
        if not durs:
            return
        target = max(0.0, min(1.0, fraction)) * sum(durs)
        t = 0.0
        for i, d in enumerate(durs):
            if t + d > target or i == len(durs) - 1:
                offset = max(0.0, min(d, target - t))
                cur = audio[i]
                if cur is not None:
                    pos = int(offset / d * len(cur)) if d else 0
                    pos = min(pos, max(0, len(cur) - 1))
                    self._jump(i, pos)
                else:
                    # Not rendered yet: remember the relative position and apply it
                    # once this sentence has real audio.
                    ratio = (offset / d) if d else 0.0
                    self._jump(i, 0, ratio=ratio)
                return
            t += d

    # ------------------------------------------------------------ progress

    def _rate_or_default(self) -> int:
        voice = self._reading_voice or self._voice
        return voice.config.sample_rate if voice else 22050

    def _durations_locked(self) -> list[float]:
        """Seconds per sentence at the current speed; unrendered ones are estimated.

        Caller must hold self._lock.
        """
        rate = self._rate_or_default()
        lengths = [len(a) if a is not None else self._lengths.get(i)
                   for i, a in enumerate(self._audio)]
        done = [(n, len(p)) for n, p in zip(lengths, self._parts, strict=True)
                if n is not None]
        total_chars = sum(c for _, c in done)
        per_char = (sum(n for n, _ in done) / rate / total_chars) if total_chars \
            else SECONDS_PER_CHAR / self.speed
        return [n / rate if n is not None else len(p) * per_char
                for n, p in zip(lengths, self._parts, strict=True)]

    def _durations(self) -> list[float]:
        """Seconds per sentence at the current speed; unrendered ones are estimated."""
        with self._lock:
            return self._durations_locked()

    def progress(self) -> tuple[float, float]:
        """(elapsed, total) seconds of the current text at the current speed."""
        with self._lock:
            durs = self._durations_locked()
            if self._idx < len(durs):
                cur = self._audio[self._idx] if self._idx < len(self._audio) else None
                if cur is not None:
                    offset = self._pos / self._rate_or_default()
                elif self._pos_ratio is not None:
                    offset = self._pos_ratio * durs[self._idx]
                else:
                    offset = self._pos / self._rate_or_default()
            else:
                offset = 0.0
            elapsed = sum(durs[:self._idx]) + offset
            return elapsed, sum(durs)

    def timeline(self) -> list[tuple[float, float, str]]:
        """Chapters as (start, end, title) fractions of the whole text."""
        with self._lock:
            durs = self._durations()
            total = sum(durs) or 1.0
            ends = self._starts[1:] + [len(durs)]
            return [(sum(durs[:s]) / total, sum(durs[:e]) / total, t)
                    for s, e, t in zip(self._starts, ends, self._titles, strict=True)]

    @property
    def sentence(self) -> str:
        """The sentence being read now and the one before (for the echo check:
        a recognizer reports a word only after it ended, by then the reading
        may have moved on)."""
        with self._lock:
            return " ".join(self._parts[max(0, self._idx - 1):self._idx + 1])

    @property
    def title(self) -> str:
        with self._lock:
            return self._titles[self.chapter()] if self._titles else ""


def _demo() -> None:
    """python -m whisperkey.speaker <voice.onnx> <text-file>: read it, Ctrl+C to stop."""
    import sys

    sp = Speaker(sys.argv[1], sys.argv[2])
    t = time.time()
    sp.start()
    while sp.state != "idle":
        time.sleep(0.2)
        e, tot = sp.progress()
        print(f"\r{e:5.1f} / {tot:5.1f} s", end="")
    print(f"\ndone in {time.time() - t:.1f} s")


if __name__ == "__main__":
    _demo()
