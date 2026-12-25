import pytest

from changepilot.library import parse_value, same_value


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("10kΩ", (10000.0, "Ω")),
        ("4.7k", (4700.0, "Ω")),
        ("100nF", (1e-7, "F")),
        ("0.1uF", (1e-7, "F")),
        ("1mH", (1e-3, "H")),
    ],
)
def test_parse_value(text, expected):
    got = parse_value(text)
    assert got is not None
    assert got[0] == pytest.approx(expected[0])
    assert got[1] == expected[1]


def test_same_value_equivalent_units():
    assert same_value("4.7kΩ", "4700Ω")
    assert same_value("100nF", "0.1uF")
    assert not same_value("10kΩ", "4.7kΩ")


def test_same_value_non_numeric_literal():
    assert same_value("GREEN", "green")
    assert same_value("NE555DR", "NE555DR")
    assert not same_value("NE555DR", "NE555P")