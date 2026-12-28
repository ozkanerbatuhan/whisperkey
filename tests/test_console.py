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
