import importlib.util
import sys
import types
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


def test_missing_model_stops_listener_and_reports_it(monkeypatch, tmp_path):
    # CI has neither the audio nor the voice packages: fake all of them.
    monkeypatch.setitem(sys.modules, "numpy", Mock())
    monkeypatch.setitem(sys.modules, "sounddevice", Mock())
    livekit = types.ModuleType("livekit")
    livekit.rtc = Mock()
    vosk = types.ModuleType("vosk")

    def model(path):
        raise Exception("Failed to create a model")

    vosk.Model = model
    vosk.KaldiRecognizer = Mock()
    vosk.SetLogLevel = Mock()
    monkeypatch.setitem(sys.modules, "livekit", livekit)
    monkeypatch.setitem(sys.modules, "vosk", vosk)

    path = Path(__file__).resolve().parents[1] / "src/whisperkey/listener.py"
    spec = importlib.util.spec_from_file_location("whisperkey._test_listener_failure", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    on_command = Mock(return_value=None)
    listener = module.Listener(str(tmp_path / "no-such-model"), on_command)
    listener._running = True
    listener._run()

    assert listener._running is False
    on_command.assert_called_once_with("voice_error", "voice model not found")
