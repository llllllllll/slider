from __future__ import annotations

import bisect
import datetime
import lzma
import os
from dataclasses import dataclass
from enum import unique
from functools import cached_property

from .beatmap import Beatmap, Circle, Slider, Spinner
from .bit_enum import BitEnum
from .game_mode import GameMode
from .mod import Mod, circle_radius, od_to_ms
from .position import Position
from .utils import (
    accuracy,
    consume_byte,
    consume_datetime,
    consume_int,
    consume_short,
    consume_string,
    orange,
)


@unique
class ActionBitMask(BitEnum):
    """The bitmask values for the action type."""

    m1 = 1
    m2 = 2
    k1 = 5
    k2 = 10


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
    def action_bitmask(self):
        """Get the action bitmask from an action."""
        return ActionBitMask.pack(
            m1=self.mouse1,
            m2=self.mouse2,
            k1=self.key1,
            k2=self.key2,
        )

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
        action_mask = ActionBitMask.unpack(int(raw_action_mask))
        offset += int(raw_offset)
        out.append(
            Action(
                datetime.timedelta(milliseconds=offset),
                Position(float(x), float(y)),
                action_mask["m1"],
                action_mask["m2"],
                action_mask["k1"],
                action_mask["k2"],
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
    """

    count_300: int
    count_100: int
    count_50: int
    count_geki: int
    count_katu: int
    count_miss: int


@dataclass(eq=False, repr=False)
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
    mods : set[Mod]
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
    mods: set[Mod]
    life_bar_graph: list[tuple[datetime.timedelta, float]]
    timestamp: datetime.datetime
    actions: list[Action]
    beatmap: Beatmap | None

    @cached_property
    def accuracy(self):
        """The accuracy achieved in the replay in the range [0, 1]."""
        if self.mode != GameMode.standard:
            raise NotImplementedError(
                "accuracy for non osu!standard replays is not yet supported",
            )

        return accuracy(
            self.hit_counts.count_300,
            self.hit_counts.count_100,
            self.hit_counts.count_50,
            self.hit_counts.count_miss,
        )

    @cached_property
    def failed(self):
        """Did the user fail this attempt?"""
        for _, value in self.life_bar_graph:
            if not value:
                return True

        return False

    @classmethod
    def from_path(
        cls, path, *, library=None, client=None, save=False, retrieve_beatmap=True
    ):
        """Read in a ``Replay`` object from a ``.osr`` file on disk.

        Parameters
        ----------
        path : str or pathlib.Path
            The path to the file to read from.
        library : Library, optional
            The library of beatmaps.
        client : Client, optional.
            The client used to find the beatmap.
        save : bool, optional
            If the beatmap needs to be downloaded with the client, should it be
            saved to disk?
        retrieve_beatmap : bool, optional
            Whether to retrieve the beatmap the replay is for.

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
            return cls.from_file(
                f,
                library=library,
                client=client,
                save=save,
                retrieve_beatmap=retrieve_beatmap,
            )

    @classmethod
    def from_directory(
        cls, path, *, library=None, client=None, save=False, retrieve_beatmap=True
    ):
        """Read in a list of ``Replay`` objects from a directory of ``.osr``
        files.

        Parameters
        ----------
        path : str or pathlib.Path
            The path to the directory to read from.
        library : Library, optional
            The library of beatmaps.
        client : Client, optional.
            The client used to find the beatmap.
        save : bool, optional
            If the beatmap needs to be downloaded with the client, should it be
            saved to disk?
        retrieve_beatmap : bool, optional
            Whether to retrieve the beatmap the replay is for.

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
            cls.from_path(
                p,
                library=library,
                client=client,
                save=save,
                retrieve_beatmap=retrieve_beatmap,
            )
            for p in os.scandir(path)
            if p.name.endswith(".osr")
        ]

    @classmethod
    def from_file(
        cls, file, *, library=None, client=None, save=False, retrieve_beatmap=True
    ):
        """Read in a ``Replay`` object from an open file object.

        Parameters
        ----------
        file : file-like
            The file object to read from.
        library : Library, optional
            The library of beatmaps.
        client : Client, optional.
            The client used to find the beatmap.
        save : bool, optional
            If the beatmap needs to be downloaded with the client, should it be
            saved to disk?
        retrieve_beatmap : bool, optional
            Whether to retrieve the beatmap the replay is for.

        Returns
        -------
        replay : Replay
            The parsed replay object.

        Raises
        ------
        ValueError
            Raised when the file cannot be parsed as a ``.osr`` file.
        """
        return cls.parse(
            file.read(),
            library=library,
            client=client,
            save=save,
            retrieve_beatmap=retrieve_beatmap,
        )

    @classmethod
    def parse(
        cls, data, *, library=None, client=None, save=False, retrieve_beatmap=True
    ):
        """Parse a replay from ``.osr`` file data.

        Parameters
        ----------
        data : bytes
            The data from an ``.osr`` file.
        library : Library, optional
            The library of beatmaps.
        client : Client, optional.
            The client used to find the beatmap.
        save : bool, optional
            If the beatmap needs to be downloaded with the client, should it be
            saved to disk?
        retrieve_beatmap : bool, optional
            Whether to retrieve the beatmap the replay is for.

        Returns
        -------
        replay : Replay
            The parsed replay.

        Raises
        ------
        ValueError
            Raised when ``data`` is not in the ``.osr`` format.
        """
        if retrieve_beatmap:
            if library is None and client is None:
                raise ValueError(
                    "one of library or client must be passed if you wish the"
                    " beatmap to be retrieved",
                )

            use_client = client is not None
            if use_client:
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
        mod_mask = consume_int(buffer)
        life_bar_graph = _consume_life_bar_graph(buffer)
        timestamp = consume_datetime(buffer)
        actions = _consume_actions(buffer)

        if retrieve_beatmap:
            try:
                beatmap = library.lookup_by_md5(beatmap_md5)
            except KeyError:
                if not use_client:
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
            mods={mod for mod in Mod if mod_mask & mod},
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
        actions = self.actions
        scores = {
            "300s": [],
            "100s": [],
            "50s": [],
            "misses": [],
            "slider_breaks": [],
        }
        easy = Mod.easy in self.mods
        hard_rock = Mod.hard_rock in self.mods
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
                ) and _within(actions[i].position, obj.position, rad):
                    # key pressed that wasn't before and
                    # event is in hit window and correct location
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

    def __repr__(self):
        try:
            accuracy = f"{self.accuracy * 100:.2f}"
        except NotImplementedError:
            accuracy = "<unknown>"

        beatmap = self.beatmap
        if beatmap is None:
            beatmap = "<unknown>"

        return (
            f"<{type(self).__qualname__}: {accuracy}% ("
            f"{self.hit_counts.count_300}/{self.hit_counts.count_100}/"
            f"{self.hit_counts.count_50}/{self.hit_counts.count_miss}) on {beatmap}>"
        )
