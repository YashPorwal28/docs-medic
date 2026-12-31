import datetime as dt

from rota import schedule


def test_rotation_wraps_around():
    rows = schedule(["a", "b"], dt.date(2026, 12, 28), 3)
    assert rows[-1] == (dt.date(2027, 1, 11), "a")
