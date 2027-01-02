from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import pytest

from slider import GameMode, HitCounts, Mods, Replay
from slider.replay import ActionBitMask

DATA = Path(__file__).parent / "data"


def test_replay():
    # Tests loading from path instead of direct bytes
    r = Replay.from_path(DATA / "fdfd.osr")

    # Test replay fields
    assert r.mode == GameMode.standard
    assert r.version == 20151228
    assert r.beatmap_md5 == "da8aae79c8f3306b5d65ec951874a7fb"
    assert r.player_name == "chocomint"
    assert r.replay_md5 == "c326bd545891db19d4952862cddfd6f6"
    assert r.hit_counts == HitCounts(
        count_300=1978, count_100=5, count_50=0, count_geki=0, count_katu=0, count_miss=0
    )
    assert r.hit_counts.accuracy == pytest.approx((1978 * 300 + 5 * 100) / (1983 * 300))
    assert r.accuracy == r.hit_counts.accuracy
    assert r.score == 132408001
    assert r.max_combo == 2385
    assert r.full_combo
    assert r.mods == (Mods.hidden | Mods.hard_rock)
    assert r.timestamp == datetime(2016, 9, 20, 1, 51, 49)
    assert r.beatmap is None

    # Test replay actions
    click = r.actions[75]
    assert click.mouse1 and not click.key1
    assert click.action_bitmask is ActionBitMask.m1
    assert r.actions[134].action_bitmask is ActionBitMask.k2
    assert r.actions[409].action_bitmask == (ActionBitMask.k1 | ActionBitMask.k2)
    assert r.actions[412].action_bitmask is ActionBitMask.k1


def test_hits_requires_beatmap():
    replay = Replay.parse((DATA / "fdfd.osr").read_bytes())
    with pytest.raises(ValueError, match="requires a beatmap"):
        _ = replay.hits


def test_replay_library_lookup():
    library = Mock()
    replay = Replay.from_path(DATA / "fdfd.osr", library=library)
    library.lookup_by_md5.assert_called_once_with(replay.beatmap_md5)
    assert replay.beatmap is library.lookup_by_md5.return_value


def test_replay_library_miss():
    library = Mock()
    library.lookup_by_md5.side_effect = KeyError
    with pytest.raises(KeyError):
        Replay.from_path(DATA / "fdfd.osr", library=library)


def test_replay_client_uses_local_beatmap():
    client = Mock()
    replay = Replay.from_path(DATA / "fdfd.osr", client=client)
    assert replay.beatmap is client.library.lookup_by_md5.return_value
    client.beatmap.assert_not_called()


def test_replay_client_download(tmp_path):
    client = Mock()
    client.library.lookup_by_md5.side_effect = KeyError
    (tmp_path / "example.osr").write_bytes((DATA / "fdfd.osr").read_bytes())
    (replay,) = Replay.from_directory(tmp_path, client=client, save=True)
    client.beatmap.assert_called_once_with(beatmap_md5=replay.beatmap_md5)
    download = client.beatmap.return_value.beatmap
    download.assert_called_once_with(save=True)
    assert replay.beatmap is download.return_value


def test_replay_rejects_library_and_client():
    with pytest.raises(ValueError, match="only one of library or client"):
        Replay.from_path(DATA / "fdfd.osr", library=Mock(), client=Mock())
