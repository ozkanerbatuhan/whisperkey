"""The idle timer must not unload the engine while a recording is running.

The clock is passed in explicitly and the child process is replaced by a fake,
so these tests need no microphone, GPU or tkinter.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from whisperkey.config import Config  # noqa: E402
from whisperkey.engine_proc import EngineProxy  # noqa: E402


class FakeProcess:
    def __init__(self):
        self.alive = True

    def is_alive(self):
        return self.alive

    def join(self, timeout=None):
        pass

    def terminate(self):
        self.alive = False


def make_proxy(limit=6, recording=None, keep_warm=False):
    cfg = Config(idle_unload_sec=limit, keep_warm=keep_warm)
    proxy = EngineProxy(cfg, is_recording=recording)
    # The tests drive _check_idle with a fake clock; end the watcher thread.
    proxy._stop.set()
    proxy._proc = FakeProcess()
    proxy._last_use = 100.0  # when the engine was last used, on the fake clock
    return proxy


def test_engine_stays_loaded_while_recording_past_the_limit():
    recording = [True]
    proxy = make_proxy(limit=6, recording=lambda: recording[0])

    # 30 seconds of speech, five times the 6 second limit, one tick every 5 s
    for now in range(105, 131, 5):
        proxy._check_idle(now=now)
        assert proxy.loaded, f"unloaded during the recording at t={now}"

    # the recording ends: the normal limit applies from the last tick
    recording[0] = False
    proxy._check_idle(now=135)
    assert proxy.loaded
    proxy._check_idle(now=137)  # 7 s after the last tick, past the 6 s limit
    assert not proxy.loaded


def test_engine_unloads_after_the_limit_when_recording_is_cancelled():
    recording = [True]
    proxy = make_proxy(limit=6, recording=lambda: recording[0])
    proxy._check_idle(now=110)
    assert proxy.loaded

    # Esc cancels: audio stops arriving, so the timer runs from the last tick
    recording[0] = False
    proxy._check_idle(now=115)
    assert proxy.loaded
    proxy._check_idle(now=117)
    assert not proxy.loaded


def test_keep_warm_and_zero_limit_never_unload():
    proxy = make_proxy(limit=6, keep_warm=True)
    proxy._check_idle(now=10_000)
    assert proxy.loaded

    proxy = make_proxy(limit=0)
    proxy._check_idle(now=10_000)
    assert proxy.loaded
