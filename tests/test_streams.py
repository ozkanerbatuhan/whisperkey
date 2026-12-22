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
