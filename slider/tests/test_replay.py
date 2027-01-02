from datetime import datetime
from slider import GameMode, HitCounts, Mods, Replay
from pathlib import Path

DATA = Path(__file__).parent / "data"

def test_replay():
    # Tests loading from path instead of direct bytes
    r = Replay.from_path(DATA / "fdfd.osr", retrieve_beatmap=False)

    assert r.mode == GameMode.standard
    assert r.version == 20151228
    assert r.beatmap_md5 == "da8aae79c8f3306b5d65ec951874a7fb"
    assert r.player_name == "chocomint"
    assert r.replay_md5 == "c326bd545891db19d4952862cddfd6f6"
    assert r.hit_counts == HitCounts(count_300=1978, count_100=5, count_50=0, count_geki=0, count_katu=0, count_miss=0)
    assert r.score == 132408001
    assert r.max_combo == 2385
    assert r.full_combo == True
    assert r.mods == (Mods.hidden | Mods.hard_rock)
    assert r.timestamp == datetime(2016, 9, 20, 1, 51, 49)
    assert r.beatmap == None
