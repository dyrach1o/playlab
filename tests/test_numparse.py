import pytest

from playlab.numparse import fmt, parse_all, parse_number

CASES = [
    ("1.2K", 1200), ("3.4M", 3.4e6), ("5B", 5e9), ("1e6", 1e6), ("12,345", 12345),
    ("$9.9k", 9900), ("1.5Qa", 1.5e15), ("2T", 2e12), ("750", 750), ("0.5", 0.5),
    ("Coins: 1,234,567", 1234567), ("Cost 250 Coins", 250), ("x2.5", 2.5), ("1O.5K", 10500),
    ("l,2OO", 1200), ("Level 7", 7), ("99.9%", 99.9), ("+15/s", 15), ("4.20m", 4.2e6),
    ("3 Sx", 3e21), ("1.25e3", 1250), ("Gems 85", 85), ("12.0B", 1.2e10), ("100K/s", 1e5), ("2,500 Cash", 2500),
]


@pytest.mark.parametrize("text,value", CASES)
def test_parse(text, value):
    assert parse_number(text) == pytest.approx(value)


def test_no_number():
    assert parse_number("Shop") is None
    assert parse_all("") == []


def test_many_numbers():
    assert parse_all("Lv 3 -> 4  cost 1.2K") == [3, 4, 1200]


def test_ocr_slash_counter():
    assert parse_all("o 6,000") == [0, 6000]
    assert parse_all("O / 250") == [0, 250]


def test_time():
    from playlab.numparse import parse_time
    assert parse_time("09:06") == 546
    assert parse_time("1:02:03") == 3723
    assert parse_time("Shop") is None


def test_fmt():
    assert fmt(1500) == "1.5K"
    assert fmt(None) == "?"
