import sys
from pathlib import Path
from unittest.mock import Mock, call

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from whisperkey.streams import Streams  # noqa: E402


@pytest.fixture
def backend():
    return Mock(PortAudioError=OSError)


def test_late_microphone_and_changed_index(backend):
    streams = Streams()
    resolve = Mock(side_effect=[None, 3, 7])
    for index in (3, 7):
        stream, fallback = streams.record(backend, resolve, "Buds")
        assert not fallback
        backend.InputStream.assert_called_with(device=index)
        streams.close(stream)
    backend._terminate.assert_called_once_with()
    backend._initialize.assert_called_once_with()


@pytest.mark.parametrize("name, fallback", [("", False), ("Buds", True)])
def test_default_input(backend, name, fallback):
    _, missing = Streams().record(backend, Mock(return_value=None), name)
    assert missing is fallback
    backend.InputStream.assert_called_once_with(device=None)
    assert backend._initialize.called is fallback


def test_missing_mic_refresh_pauses_and_reopens_only_the_listener(backend):
    streams = Streams()
    owner = object()
    first, reopened, recorder = Mock(), Mock(), Mock()
    backend.InputStream.side_effect = [first, reopened, recorder]
    events = Mock()
    events.attach_mock(first, "first")
    events.attach_mock(backend, "backend")
    streams.start_pausable(owner, backend.InputStream, device=1)

    stream, fallback = streams.record(backend, Mock(side_effect=[None, 4]), "Headset")

    assert stream is recorder and not fallback
    assert [item for item in events.mock_calls if item in [
        call.first.stop(), call.first.close(), call.backend._terminate(),
        call.backend._initialize(), call.backend.InputStream(device=4),
    ]] == [
        call.first.stop(), call.first.close(), call.backend._terminate(),
        call.backend._initialize(), call.backend.InputStream(device=4),
    ]
    assert backend.InputStream.call_args_list == [call(device=1), call(device=1), call(device=4)]
    streams.close_pausable(owner)
    reopened.close.assert_called_once_with()


def test_listener_refresh_is_attempted_once_when_mic_stays_missing(backend):
    streams = Streams()
    backend.InputStream.side_effect = [Mock() for _ in range(5)]
    streams.start_pausable(object(), backend.InputStream)
    for refresh_allowed in (False, True, True):
        recording, fallback = streams.record(
            backend, Mock(return_value=None), "Headset", allow_refresh=refresh_allowed
        )
        assert fallback
        streams.close(recording)
        assert backend._initialize.call_count == int(refresh_allowed)
    backend._terminate.assert_called_once_with()


def test_missing_mic_can_appear_after_the_first_refresh(backend, monkeypatch):
    streams = Streams()
    backend.InputStream.side_effect = lambda **_: Mock(active=True)
    streams.start_pausable(object(), backend.InputStream)
    now = 100.0
    monkeypatch.setattr("time.monotonic", lambda: now)
    # The device is plugged in after the first refresh, but the old list is cached.
    resolve = Mock(side_effect=lambda name: 4 if backend._initialize.call_count >= 2 else None)

    def record():
        stream, fallback = streams.record(backend, resolve, "Headset")
        streams.close(stream)
        return fallback

    assert record()
    now += 29
    assert record()
    playback = streams.start(backend.OutputStream)
    now += 1
    assert record()
    backend._initialize.assert_called_once_with()
    playback.close.assert_not_called()
    streams.close(playback)

    assert not record()
    assert backend._initialize.call_count == 2
    backend.InputStream.assert_called_with(device=4)


def test_listener_close_failure_does_not_reset_portaudio(backend):
    streams = Streams()
    listener = backend.InputStream.return_value
    listener.close.side_effect = OSError("stream close failed")
    streams.start_pausable(object(), backend.InputStream)

    with pytest.raises(OSError, match="stream close failed"):
        streams.record(backend, Mock(return_value=None), "Headset")

    backend._terminate.assert_not_called()
    backend._initialize.assert_not_called()


def test_failed_start_closes_before_refresh(backend):
    failed = Mock()
    failed.start.side_effect = OSError()
    backend.InputStream.side_effect = [failed, Mock()]
    _, fallback = Streams().record(backend, Mock(side_effect=[3, None]), "Buds")
    failed.close.assert_called_once_with()
    assert fallback
    assert backend.InputStream.call_args_list == [call(device=3), call(device=None)]


@pytest.mark.parametrize("factory", ["InputStream", "OutputStream"])
def test_refresh_waits_for_other_stream_to_close(backend, factory):
    streams = Streams()
    other = streams.start(getattr(backend, factory))
    backend.InputStream.return_value = Mock()
    resolve = Mock(return_value=None)
    recording, fallback = streams.record(backend, resolve, "Buds")
    assert fallback
    streams.close(recording)
    backend._terminate.assert_not_called()
    backend._initialize.assert_not_called()
    streams.close(other)
    streams.record(backend, resolve, "Buds")
    backend._initialize.assert_called_once_with()


def test_finished_stream_does_not_block_the_refresh(backend):
    streams = Streams()
    finished = streams.start(backend.OutputStream)
    finished.active = False
    _, fallback = streams.record(backend, Mock(side_effect=[None, 3]), "Buds")
    assert not fallback
    backend._initialize.assert_called_once_with()
    # Its owner closes it later, which must not reach PortAudio again.
    streams.close(finished)
    finished.close.assert_called_once_with()
