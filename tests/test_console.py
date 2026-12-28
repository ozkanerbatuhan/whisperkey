from whisperkey.platform import console


def _typed(recs):
    """Text the key-down records type, joined back from their UTF-16 units."""
    units = [r.Event.KeyEvent.UnicodeChar for r in recs if r.Event.KeyEvent.bKeyDown]
    return "".join(units).encode("utf-16-le", "surrogatepass").decode("utf-16-le")


def test_records_send_emoji_as_utf16_units():
    recs = console._records(console._keys("ok 😀", False))
    assert _typed(recs) == "ok 😀"
    # "ok " is three units, the emoji a surrogate pair: five units, one press and one release each
    assert len(recs) == 10
    assert [r.Event.KeyEvent.bKeyDown for r in recs] == [True, False] * 5

    plain = console._records(console._keys("ok", False))
    assert _typed(plain) == "ok"
    assert len(plain) == 4


def test_target_checks_the_process_only_for_recent_valid_timestamps(tmp_path, monkeypatch):
    import json
    from unittest.mock import Mock

    path = tmp_path / "last_answer.json"
    alive = Mock(return_value=True)
    monkeypatch.setattr(console, "_alive", alive)
    monkeypatch.setattr(console.time, "time", lambda: 100_000.0)

    def target(timestamp):
        path.write_text(json.dumps({"pid": 123, "time": timestamp}), encoding="utf-8")
        return console.target(str(path))

    stale = 100_000 - 12 * 3600 - 1
    for timestamp in (stale, None, {}, "broken", "nan", "inf", "-inf", 10**400):
        assert target(timestamp) is None
    alive.assert_not_called()

    assert target("99900.5") == 123
    alive.assert_called_once_with(123)
    alive.return_value = False
    assert target(99_900) is None
