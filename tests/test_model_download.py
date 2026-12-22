import errno
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from whisperkey.config import Config  # noqa: E402
from whisperkey.engine import Engine  # noqa: E402
from whisperkey.engine_proc import EngineProxy, _worker  # noqa: E402
from whisperkey.model_download import DownloadError, model_path  # noqa: E402


class Bar:
    def __init__(self, **kwargs):
        self.n = 0


@pytest.fixture
def hub(monkeypatch):
    download = Mock()
    for name, attrs in {
        "faster_whisper": dict(WhisperModel=Mock()),
        "faster_whisper.utils": dict(_MODELS={"tiny": "org/tiny"}),
        "huggingface_hub": dict(snapshot_download=download),
        "huggingface_hub.errors": dict(LocalEntryNotFoundError=FileNotFoundError),
        "tqdm": dict(tqdm=Bar),
    }.items():
        monkeypatch.setitem(sys.modules, name, SimpleNamespace(**attrs))
    return download


def test_cached_model_stays_offline(hub, tmp_path):
    for file in ("config.json", "model.bin", "tokenizer.json", "vocabulary.txt"):
        (tmp_path / file).touch()
    hub.return_value = str(tmp_path)
    notify = Mock()
    Engine(Config(model="tiny", device="cpu"), on_state=notify).load()
    assert hub.call_count == 1
    assert hub.call_args.kwargs["local_files_only"]
    notify.assert_called_once_with("loading", "warming up")
    assert model_path(str(tmp_path), notify) == str(tmp_path)
    assert hub.call_count == 1


def test_partial_cache_reports_progress_through_pipe(hub, tmp_path, capsys):
    (tmp_path / "config.json").touch()

    def download(repo, local_files_only=False, **options):
        assert repo == "org/tiny"
        if not local_files_only:
            bar = options["tqdm_class"]
            bar(unit="files").update(3)
            bar(unit="B").update(12_000_000)
            for file in ("model.bin", "tokenizer.json", "vocabulary.txt"):
                (tmp_path / file).touch()
        return str(tmp_path)

    hub.side_effect = download
    conn = Mock()
    conn.recv.return_value = ("quit",)
    _worker(conn, {"model": "tiny", "device": "cpu"})
    conn.recv.side_effect = [c.args[0] for c in conn.send.call_args_list]
    notify = Mock()
    proxy = EngineProxy(Config(), on_state=notify)
    try:
        assert proxy._receive(conn)[0] == "ready"
    finally:
        proxy.close()
    assert notify.call_args_list == [
        call("downloading", "downloading model 0 MB"),
        call("downloading", "downloading model 12 MB"),
        call("loading", "warming up"),
    ]
    assert "downloading model 12 MB" in capsys.readouterr().out


@pytest.mark.parametrize("error,hint", [
    (ConnectionError("offline"), "check network"),
    (OSError(errno.ENOSPC, "full"), "disk full"),
])
def test_download_errors_keep_the_cause(hub, error, hint):
    hub.side_effect = [FileNotFoundError(), error]
    with pytest.raises(DownloadError, match=hint) as caught:
        model_path("org/tiny", Mock())
    assert caught.value.__cause__ is error
