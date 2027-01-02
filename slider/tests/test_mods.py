from slider import Mods


def test_parse_mods():
    assert Mods.parse("") is Mods.none
    assert Mods.parse("HD") is Mods.hidden
    mods = Mods.parse("HDHR")
    assert isinstance(mods, Mods)
    assert mods == (Mods.hidden | Mods.hard_rock)
    assert int(mods) == 0b11000
