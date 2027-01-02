from slider import HitCounts


def test_accuracy():
    assert HitCounts(1, 0, 0, 0, 0, 0).accuracy == 1.0
    assert HitCounts(0, 1, 0, 0, 0, 0).accuracy == 1 / 3
    assert HitCounts(0, 0, 1, 0, 0, 0).accuracy == 1 / 6
    assert HitCounts(0, 0, 0, 0, 0, 1).accuracy == 0.0
    assert round(HitCounts(982, 100, 43, 0, 0, 14).accuracy, 4) == 0.8977
