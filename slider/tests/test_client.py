from datetime import datetime
from unittest.mock import Mock

from slider import HitCounts, Mods
from slider.client import HighScore


def test_high_score_accuracy():
    score = HighScore(
        client=Mock(),
        beatmap_id=1,
        score=142500,
        max_combo=64,
        count_300=87,
        count_100=9,
        count_50=3,
        count_miss=1,
        count_katu=6,
        count_geki=14,
        perfect=False,
        mods=Mods.none,
        user_id=1,
        date=datetime(2020, 1, 1),
        rank="B",
        pp=0,
    )
    assert score.hit_counts == HitCounts(87, 9, 3, 14, 6, 1)
    assert score.accuracy == score.hit_counts.accuracy == 0.905

    score.count_miss = 0
    assert score.accuracy == 27150 / (99 * 300)
