from __future__ import annotations

import bisect
import datetime
import lzma
import os
from dataclasses import dataclass, field
from enum import IntFlag, unique
from functools import cached_property

from .beatmap import Beatmap, Circle, Slider, Spinner
from .game_mode import GameMode
from .mods import Mods, circle_radius, od_to_ms
from .position import Position
from .utils import (
    consume_byte,
    consume_datetime,
    consume_int,
    consume_short,
    consume_string,
    orange,
)


@unique
class ActionBitMask(IntFlag):
    """The bitmask values for the action type."""

    none = 0
    m1 = 1
    m2 = 2
    # osu! sets the corresponding mouse bit for keyboard presses too.
    k1 = m1 | 4
    k2 = m2 | 8


class Action:
    """A user action.

    Parameters
    ----------
    offset : timedelta
        The offset since the beginning of the song.
    position : Position
        The position of the cursor.
    key1 : bool
        Is the first keyboard key pressed?
    key2 : bool
        Is the second keyboard key pressed?
    mouse1 : bool
        Is the first mouse button pressed?
    mouse2 : bool
        is the second mouse button pressed?
    """

    def __init__(self, offset, position, key1, key2, mouse1, mouse2):
        self.offset = offset
        self.position = position
        self.key1 = key1
        self.key2 = key2
        self.mouse1 = mouse1
        self.mouse2 = mouse2

    @property
    def action_bitmask(self) -> ActionBitMask:
        """Get the action bitmask from an action."""
        mask = ActionBitMask.none
        if self.mouse1:
            mask |= ActionBitMask.m1
        if self.mouse2:
            mask |= ActionBitMask.m2
        if self.key1:
            mask |= ActionBitMask.k1
        if self.key2:
            mask |= ActionBitMask.k2
        return mask

    def __repr__(self):
        actions = []
        if self.key1:
            actions.append("K1")
        if self.key2:
            actions.append("K2")
        if self.mouse1:
            actions.append("M1")
        if self.mouse2:
            actions.append("M2")
        return (
            f"<{type(self).__qualname__}: {self.offset}, {self.position}, "
            f"{' + '.join(actions) or 'No Keypresses'}>"
        )


def _consume_life_bar_graph(buffer):
    life_bar_graph_raw = consume_string(buffer)
    return [
        (datetime.timedelta(milliseconds=int(offset)), float(value))
        for offset, value in (
            pair.split("|") for pair in life_bar_graph_raw.split(",") if pair
        )
    ]


def _consume_actions(buffer):
    compressed_byte_count = consume_int(buffer)
    compressed_data = buffer[:compressed_byte_count]
    del buffer[:compressed_byte_count]
    decompressed_data = lzma.decompress(compressed_data)

    out = []
    offset = 0
    for raw_action in decompressed_data.split(b","):
        if not raw_action:
            continue
        raw_offset, x, y, raw_action_mask = raw_action.split(b"|")
        action_mask = ActionBitMask(int(raw_action_mask))
        offset += int(raw_offset)
        out.append(
            Action(
                datetime.timedelta(milliseconds=offset),
                Position(float(x), float(y)),
                key1=ActionBitMask.k1 in action_mask,
                key2=ActionBitMask.k2 in action_mask,
                mouse1=ActionBitMask.m1 in action_mask,
                mouse2=ActionBitMask.m2 in action_mask,
            )
        )
    return out


def _within(p1, p2, d):
    """Determines whether 2 points are within a distance of each other

    Parameters
    ---------
    p1 : Position
        The first point
    p2 : Position
        The second point
    d : int or float
        The distance

    Returns
    ----------
    bool
        Whether the distance between the points is less than d
    """
    return (p1.x - p2.x) ** 2 + (p1.y - p2.y) ** 2 < d**2


def _pressed(datum):
    return datum.key1 or datum.key2 or datum.mouse1 or datum.mouse2


def _process_circle(obj, rdatum, hw, scores):
    out_by = abs(rdatum.offset - obj.time)
    if out_by < datetime.timedelta(milliseconds=hw.hit_300):
        scores["300s"].append(obj)
    elif out_by < datetime.timedelta(milliseconds=hw.hit_100):
        scores["100s"].append(obj)
    else:
        # must be within the 50 hit window or we wouldn't be here
        scores["50s"].append(obj)


def _process_slider(obj, rdata, head_hit, rad, scores):
    t_changes = []
    t_changes_append = t_changes.append
    duration = obj.end_time - obj.time

    if head_hit:
        t_changes_append((rdata[0].offset - obj.time) / duration)
        on = True
    else:
        scores["slider_breaks"].append(obj)
        on = False

    for datum in rdata:
        t = (datum.offset - obj.time) / duration
        if 0 <= t <= 1:
            nearest_pos = obj.curve(t)
            if on and not (
                _pressed(datum) and _within(nearest_pos, datum.position, rad * 2.4)
            ):
                t_changes_append(t)
                on = False
            elif not on and (
                _pressed(datum) and _within(nearest_pos, datum.position, rad)
            ):
                t_changes_append(t)
                on = True

    tick_ts = list(orange(obj.tick_rate, obj.num_beats, obj.tick_rate))
    missed_points = 0 if head_hit else 1
    for tick in tick_ts:
        bi = bisect.bisect_left(t_changes, tick)
        if bi % 2 == 0:
            # missed a tick
            if tick is tick_ts[-1]:
                if (
                    len(t_changes) > 0
                    and len(t_changes) == bi
                    and abs(tick_ts[-1] - t_changes[-1]) < 0.1
                ):
                    # held close enough to last tick
                    continue
                # end tick doesn't cause sliderbreak
            elif obj not in scores["slider_breaks"]:
                scores["slider_breaks"].append(obj)
            missed_points += 1

    if missed_points == obj.ticks:
        # all ticks and head missed -> miss
        scores["misses"].append(obj)
    elif missed_points > obj.ticks / 2:
        scores["50s"].append(obj)
    elif missed_points > 0:
        scores["100s"].append(obj)
    else:
        scores["300s"].append(obj)


@dataclass(frozen=True)
class HitCounts:
    """Hit counts in replay file order.

    Parameters
    ----------
    count_300 : int
        The number of 300's hit in the replay.
    count_100 : int
        The number of 100's hit in the replay.
    count_50 : int
        The number of 50's hit in the replay.
    count_geki : int
        The number of geki in the replay. A geki is when the user scores all
        300's for a given color section.
    count_katu : int
        The number of katu in the replay. A katu is when the user completes
        a given color section without any 50's or misses. All 300's would
        result in a geki instead of a katu.
    count_miss : int
        The number of misses in the replay.

    Notes
    -----
    In osu!standard, Geki and Katu are combo bonuses. Their hits are already
    counted in the regular judgements, so never add them to the total hit count.
    Other modes use these fields differently. In osu!mania, ``count_geki``
    counts MAX judgements and ``count_katu`` counts 200s. Both contribute to
    the total hit count and accuracy.
    """

    count_300: int
    count_100: int
    count_50: int
    count_geki: int
    count_katu: int
    count_miss: int

    @property
    def accuracy(self) -> float:
        """osu!standard accuracy as a fraction between 0 and 1."""
        points = self.count_300 * 300 + self.count_100 * 100 + self.count_50 * 50
        total_hits = self.count_300 + self.count_100 + self.count_50 + self.count_miss
        return points / (total_hits * 300)


@dataclass(eq=False)
class Replay:
    """An osu! replay.

    Parameters
    ----------
    mode : GameMode
        The game mode.
    version : int
        The version of osu! used to create this replay.
    beatmap_md5 : str
        The md5 hash of the beatmap played in this replay.
    player_name : str
        The name of the player who recorded this replay.
    replay_md5 : str
        The md5 hash of part of the data in this replay.
    hit_counts : HitCounts
        The six hit counts recorded in the replay.
    score : int
        The score earned in this replay. This is the normal score, not
        performance points.
    max_combo : int
        The largest combo achieved in this replay.
    full_combo : bool
        Did the player earn a max combo in this replay?
    mods : Mods
        The mods enabled for this play.
    life_bar_graph : list[tuple[timedelta, float]]
        A list of time points paired with the value of the life bar at that
        time. These appear in sorted order. The values are in the range [0, 1].
    timestamp : datetime
        When this replay was created.
    actions : list[Action]
        A sorted list of all of the actions recorded from the player.
    beatmap : Beatmap or None
        The beatmap played in this replay if known, otherwise None.
    """

    mode: GameMode
    version: int
    beatmap_md5: str | None
    player_name: str | None
    replay_md5: str | None
    hit_counts: HitCounts
    score: int
    max_combo: int
    full_combo: bool
    mods: Mods
    life_bar_graph: list[tuple[datetime.timedelta, float]] = field(repr=False)
    timestamp: datetime.datetime
    actions: list[Action]= field(repr=False)
    beatmap: Beatmap | None

    @property
    def accuracy(self) -> float:
        """The accuracy achieved in the replay in the range [0, 1]."""
        if self.mode != GameMode.standard:
            raise NotImplementedError(
                "accuracy for non osu!standard replays is not yet supported",
            )

        return self.hit_counts.accuracy

    @cached_property
    def failed(self):
        """Did the user fail this attempt?"""
        for _, value in self.life_bar_graph:
            if not value:
                return True

        return False

    @classmethod
    def from_path(cls, path, *, library=None, client=None, save=False):
        """Read in a ``Replay`` object from a ``.osr`` file on disk.

        Parameters
        ----------
        path : str or pathlib.Path
            The path to the file to read from.
        library : Library, optional
            Look up the beatmap locally by MD5.
        client : Client, optional
            Search the client's library and download the beatmap if missing.
            Supply at most one of library and client. Omit both to leave
            the replay's beatmap as None.
        save : bool, optional
            If the beatmap needs to be downloaded with the client, should it be
            saved to disk?

        Returns
        -------
        replay : Replay
            The parsed replay object.

        Raises
        ------
        ValueError
            Raised when the file cannot be parsed as an ``.osr`` file.
        """
        with open(path, "rb") as f:
            return cls.from_file(f, library=library, client=client, save=save)

    @classmethod
    def from_directory(cls, path, *, library=None, client=None, save=False):
        """Read in a list of ``Replay`` objects from a directory of ``.osr``
        files.

        Parameters
        ----------
        path : str or pathlib.Path
            The path to the directory to read from.
        library : Library, optional
            Look up the beatmap locally by MD5.
        client : Client, optional
            Search the client's library and download the beatmap if missing.
            Supply at most one of library and client. Omit both to leave
            the replay's beatmap as None.
        save : bool, optional
            If the beatmap needs to be downloaded with the client, should it be
            saved to disk?

        Returns
        -------
        replays : list[Replay]
            The parsed replay objects.

        Raises
        ------
        ValueError
            Raised when any file cannot be parsed as an ``.osr`` file.
        """
        return [
            cls.from_path(p, library=library, client=client, save=save)
            for p in os.scandir(path)
            if p.name.endswith(".osr")
        ]

    @classmethod
    def from_file(cls, file, *, library=None, client=None, save=False):
        """Read in a ``Replay`` object from an open file object.

        Parameters
        ----------
        file : file-like
            The file object to read from.
        library : Library, optional
            Look up the beatmap locally by MD5.
        client : Client, optional
            Search the client's library and download the beatmap if missing.
            Supply at most one of library and client. Omit both to leave
            the replay's beatmap as None.
        save : bool, optional
            If the beatmap needs to be downloaded with the client, should it be
            saved to disk?

        Returns
        -------
        replay : Replay
            The parsed replay object.

        Raises
        ------
        ValueError
            Raised when the file cannot be parsed as a ``.osr`` file.
        """
        return cls.parse(file.read(), library=library, client=client, save=save)

    @classmethod
    def parse(cls, data, *, library=None, client=None, save=False):
        """Parse a replay from ``.osr`` file data.

        Parameters
        ----------
        data : bytes
            The data from an ``.osr`` file.
        library : Library, optional
            Look up the beatmap locally by MD5.
        client : Client, optional
            Search the client's library and download the beatmap if missing.
            Supply at most one of library and client. Omit both to leave
            the replay's beatmap as None.
        save : bool, optional
            If the beatmap needs to be downloaded with the client, should it be
            saved to disk?

        Returns
        -------
        replay : Replay
            The parsed replay.

        Raises
        ------
        ValueError
            Raised when ``data`` is not in the ``.osr`` format.
        """
        if client is not None:
            if library is not None:
                raise ValueError("only one of library or client can be passed")
            library = client.library

        buffer = bytearray(data)

        mode = GameMode(consume_byte(buffer))
        version = consume_int(buffer)
        beatmap_md5 = consume_string(buffer)
        player_name = consume_string(buffer)
        replay_md5 = consume_string(buffer)
        hit_counts = HitCounts(
            count_300=consume_short(buffer),
            count_100=consume_short(buffer),
            count_50=consume_short(buffer),
            count_geki=consume_short(buffer),
            count_katu=consume_short(buffer),
            count_miss=consume_short(buffer),
        )
        score = consume_int(buffer)
        max_combo = consume_short(buffer)
        full_combo = bool(consume_byte(buffer))
        mods = Mods(consume_int(buffer))
        life_bar_graph = _consume_life_bar_graph(buffer)
        timestamp = consume_datetime(buffer)
        actions = _consume_actions(buffer)

        if library is not None:
            try:
                beatmap = library.lookup_by_md5(beatmap_md5)
            except KeyError:
                if client is None:
                    raise
                beatmap = client.beatmap(
                    beatmap_md5=beatmap_md5,
                ).beatmap(save=save)
        else:
            beatmap = None

        return cls(
            mode=mode,
            version=version,
            beatmap_md5=beatmap_md5,
            player_name=player_name,
            replay_md5=replay_md5,
            hit_counts=hit_counts,
            score=score,
            max_combo=max_combo,
            full_combo=full_combo,
            mods=mods,
            life_bar_graph=life_bar_graph,
            timestamp=timestamp,
            actions=actions,
            beatmap=beatmap,
        )

    @cached_property
    def hits(self):
        """Dictionary containing beatmap's hit objects sorted into
        300s, 100s, 50s, misses, slider_breaks as they were hit in the replay

        Each hit object will be in exactly one category except sliders which
        may be in slider_breaks in addition to another category

        Slider calculations are unreliable so some objects may in the wrong
        category.
        Spinners are not yet calculated so are always in the 300s category.
        """
        beatmap = self.beatmap
        if beatmap is None:
            raise ValueError(
                "Replay.hits requires a beatmap. Load the replay with library or client."
            )
        actions = self.actions
        scores = {
            "300s": [],
            "100s": [],
            "50s": [],
            "misses": [],
            "slider_breaks": [],
        }
        easy = Mods.easy in self.mods
        hard_rock = Mods.hard_rock in self.mods
        hw = od_to_ms(beatmap.od(easy=easy, hard_rock=hard_rock))
        rad = circle_radius(beatmap.cs(easy=easy, hard_rock=hard_rock))
        hit_50_threshold = datetime.timedelta(milliseconds=hw.hit_50)
        i = 0
        for obj in beatmap.hit_objects():
            if hard_rock:
                obj = obj.hard_rock
            if isinstance(obj, Spinner):
                # spinners are hard
                scores["300s"].append(obj)
                continue
            # we can ignore events before the hit window so iterate
            # until we get past the beginning of the hit window
            while actions[i].offset < obj.time - hit_50_threshold:
                i += 1
            starti = i
            while actions[i].offset < obj.time + hit_50_threshold:
                if (
                    (actions[i].key1 and not actions[i - 1].key1)
                    or (actions[i].key2 and not actions[i - 1].key2)
                    or (actions[i].mouse1 and not actions[i - 1].mouse1)
                    or (actions[i].mouse2 and not actions[i - 1].mouse2)
                ) and _within(actions[i].position, obj.position, rad):
                    # New button press within the hit window
                    # and at the correct location.
                    if isinstance(obj, Circle):
                        _process_circle(obj, actions[i], hw, scores)
                    elif isinstance(obj, Slider):
                        # Head was hit
                        starti = i
                        while actions[i].offset <= obj.end_time:
                            i += 1
                        _process_slider(obj, actions[starti : i + 1], True, rad, scores)
                    break
                i += 1
            else:
                # no events in the hit window were in the correct location
                if isinstance(obj, Slider):
                    # Slider ticks might still be hit
                    while actions[i].offset <= obj.end_time:
                        i += 1
                    _process_slider(obj, actions[starti : i + 1], False, rad, scores)
                else:
                    scores["misses"].append(obj)
            i += 1
        return scores

