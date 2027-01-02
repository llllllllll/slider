import inspect
import operator as op
import re
from datetime import timedelta
from enum import IntEnum, unique
from functools import cached_property, partial
from zipfile import ZipFile

import numpy as np

from .curve import Curve
from .game_mode import GameMode
from .mods import ar_to_ms, circle_radius, ms_300_to_od, ms_to_ar, od_to_ms_300
from .position import Point, Position, distance
from .utils import memoize, no_default


def _get(cs, ix, default=no_default):
    try:
        return cs[ix]
    except IndexError:
        if default is no_default:
            raise
        return default



class TimingPoint:
    """A timing point assigns properties to an offset into a beatmap.

    Parameters
    ----------
    offset : timedelta
        When this ``TimingPoint`` takes effect.
    ms_per_beat : float
        The milliseconds per beat, this is another representation of BPM.
    meter : int
        The number of beats per measure.
    sample_type : int
        The type of hit sound samples that are used.
    sample_set : int
        The set of hit sound samples that are used.
    volume : int
        The volume of hit sounds in the range [0, 100]. This value will be
        clipped if outside the range.
    parent : TimingPoint or None
        The parent of an inherited timing point. An inherited timing point
        differs from a normal timing point in that the ``ms_per_beat`` value is
        negative, and defines a new ``ms_per_beat`` based on the parent
        timing point. This can be used to change volume without affecting
        offset timing, or changing slider speeds. If this is not an inherited
        timing point the parent should be ``None``.
    kiai_mode : bool
        Wheter or not kiai time effects are active.
    """

    def __init__(
        self,
        offset,
        ms_per_beat,
        meter,
        sample_type,
        sample_set,
        volume,
        parent,
        kiai_mode,
    ):
        self.offset = offset
        self.ms_per_beat = ms_per_beat
        self.meter = meter
        self.sample_type = sample_type
        self.sample_set = sample_set
        self.volume = np.clip(volume, 0, 100)
        self.parent = parent
        self.kiai_mode = kiai_mode

    @cached_property
    def half_time(self):
        """The ``TimingPoint`` as it would appear with
        :data:`~slider.mods.Mods.half_time` enabled.
        """
        return type(self)(
            4 * self.offset / 3,
            self.ms_per_beat if self.inherited else (4 * self.ms_per_beat / 3),
            self.meter,
            self.sample_type,
            self.sample_set,
            self.volume,
            getattr(self.parent, "half_time", None),
            self.kiai_mode,
        )

    def double_time(self):
        """The ``TimingPoint`` as it would appear with
        :data:`~slider.mods.Mods.double_time` enabled.
        """
        return type(self)(
            2 * self.offset / 3,
            self.ms_per_beat if self.inherited else (2 * self.ms_per_beat / 3),
            self.meter,
            self.sample_type,
            self.sample_set,
            self.volume,
            getattr(self.parent, "double_time", None),
            self.kiai_mode,
        )

    @cached_property
    def bpm(self):
        """The bpm of this timing point.

        If this is an inherited timing point this value will be None.
        """
        ms_per_beat = self.ms_per_beat
        if ms_per_beat < 0:
            return None
        return round(60000 / ms_per_beat)

    def __repr__(self):
        if self.parent is None:
            inherited = "inherited "
        else:
            inherited = ""
        return (
            f"<{type(self).__qualname__}:"
            f" {inherited}{self.offset.total_seconds() * 1000:g}ms>"
        )

    @classmethod
    def parse(cls, data, parent):
        """Parse a TimingPoint object from a line in a ``.osu`` file.

        Parameters
        ----------
        data : str
            The line to parse.
        parent : TimingPoint
            The last non-inherited timing point.

        Returns
        -------
        timing_point : TimingPoint
            The parsed timing point.

        Raises
        ------
        ValueError
            Raised when ``data`` does not describe a ``TimingPoint`` object.
        """
        try:
            offset, ms_per_beat, *rest = data.split(",")
        except ValueError:
            raise ValueError(
                f"failed to parse {cls.__qualname__} from {data!r}",
            )

        try:
            offset_float = float(offset)
        except ValueError:
            raise ValueError(f"offset should be a float, got {offset!r}")

        offset = timedelta(milliseconds=offset_float)

        try:
            ms_per_beat = float(ms_per_beat)
        except ValueError:
            raise ValueError(
                f"ms_per_beat should be a float, got {ms_per_beat!r}",
            )

        try:
            meter = int(_get(rest, 0, "4"))
        except ValueError:
            raise ValueError(f"meter should be an int, got {meter!r}")

        try:
            sample_type = int(_get(rest, 1, "0"))
        except ValueError:
            raise ValueError(
                f"sample_type should be an int, got {sample_type!r}",
            )

        try:
            sample_set = int(_get(rest, 2, "0"))
        except ValueError:
            raise ValueError(
                f"sample_set should be an int, got {sample_set!r}",
            )

        try:
            volume = int(_get(rest, 3, "1"))
        except ValueError:
            raise ValueError(f"volume should be an int, got {volume!r}")

        try:
            inherited = not bool(int(_get(rest, 4, "1")))
        except ValueError:
            raise ValueError(f"inherited should be a bool, got {inherited!r}")

        try:
            kiai_mode = bool(int(_get(rest, 5, "0")))
        except ValueError:
            raise ValueError(f"kiai_mode should be a bool, got {kiai_mode!r}")

        return cls(
            offset=offset,
            ms_per_beat=ms_per_beat,
            meter=meter,
            sample_type=sample_type,
            sample_set=sample_set,
            volume=volume,
            parent=parent if inherited else None,
            kiai_mode=kiai_mode,
        )

    def pack(self):
        """The string representing this timing point used in ``.osu`` file,
        without trailing ``\\n``.

        Returns
        -------
        packed_str : str
            The packed str of this timing point.

        Raises
        ------
        ValueError
            Raised when essential member values are missing
            or are of incorrect type.
        """
        return ",".join(
            [
                _pack_timedelta("time", self.offset),
                _pack_float("beatLength", self.ms_per_beat),
                _pack_int("meter", self.meter),
                _pack_int("sampleSet", self.sample_type),
                _pack_int("sampleIndex", self.sample_set),
                _pack_int("volume", int(self.volume)),
                "1" if self.parent is None else "0",
                _pack_bool("effects", self.kiai_mode),
            ]
        )



class HitObject:
    """An abstract hit element for osu! standard.

    Parameters
    ----------
    position : Position
        Where this element appears on the screen.
    time : timedelta
        When this element appears in the map.
    hitsound : int
        The hitsound to play when this object is hit.
    addition : str, optional
        Unknown currently.
    new_combo : bool
        Whether this element is the start of a new combo.
    combo_skip : int
        How many combo colors to skip if this element is the start of a new
        combo.
    """

    time_related_attributes = frozenset({"time"})
    # must be set by subclasses
    type_code = None

    # TODO slider v1.x.x: reconsider argument order and default parameters
    # (defaults only exist right now for backwards compat). similarly for all
    # hitobject subclasses.
    def __init__(
        self,
        position,
        time,
        hitsound,
        addition="0:0:0:0:",
        new_combo=False,
        combo_skip=0,
    ):
        self.position = position
        self.time = time
        self.hitsound = hitsound
        self.addition = addition
        self.new_combo = new_combo
        self.combo_skip = combo_skip

        self.ht_enabled = False
        self.dt_enabled = False
        self.hr_enabled = False

    def __repr__(self):
        return (
            f"<{type(self).__qualname__}: {self.position},"
            f" {self.time.total_seconds() * 1000:g}ms>"
        )

    def _time_modify(self, coefficient):
        """Modify this ``HitObject`` by multiplying time related attributes
        by the ``coefficient``.

        Parameters
        ----------
        coefficient : float
            The coefficient to multiply the ``time_related`` values by.

        Returns
        -------
        modified : HitObject
            The modified hit object.
        """
        time_related_attributes = self.time_related_attributes
        kwargs = {}
        for name in inspect.signature(type(self)).parameters:
            value = getattr(self, name)
            if name in time_related_attributes:
                value *= coefficient
            kwargs[name] = value

        return type(self)(**kwargs)

    def _get_type_bits(self):
        # bit numbers below are zero indexed.

        # type code (bits number 0, 1, 3, and 7)
        bits = self.type_code
        # new combo (bit 2)
        bits |= self.new_combo << 2
        # combo_skip (bits 4, 5, and 6).
        bits |= self.combo_skip << 4
        return bits

    @cached_property
    def half_time(self):
        """The ``HitObject`` as it would appear with
        :data:`~slider.mods.Mods.half_time` enabled.
        """
        if self.ht_enabled:
            return self

        obj = self._time_modify(4 / 3)
        obj.ht_enabled = True
        return obj

    @cached_property
    def double_time(self):
        """The ``HitObject`` as it would appear with
        :data:`~slider.mods.Mods.double_time` enabled.
        """
        if self.dt_enabled:
            return self

        obj = self._time_modify(2 / 3)
        obj.dt_enabled = True
        return obj

    @cached_property
    def hard_rock(self):
        """The ``HitObject`` as it would appear with
        :data:`~slider.mods.Mods.hard_rock` enabled.
        """
        if self.hr_enabled:
            return self

        kwargs = {}
        for name in inspect.signature(type(self)).parameters:
            value = getattr(self, name)
            if name == "position":
                value = Position(value.x, 384 - value.y)
            kwargs[name] = value

        obj = type(self)(**kwargs)
        obj.hr_enabled = True
        return obj

    @classmethod
    def parse(
        cls, data, timing_points, slider_multiplier, slider_tick_rate, *, format_version=14
    ):
        """Parse a HitObject object from a line in a ``.osu`` file.

        Parameters
        ----------
        data : str
            The line to parse.
        timing_points : list[TimingPoint]
            The timing points in the map.
        slider_multiplier : float
            The slider multiplier for computing slider end_time and ticks.
        slider_tick_rate : float
            The slider tick rate for computing slider end_time and ticks.
        format_version : int
            Beatmap versions before 8 use different slider tick spacing.

        Returns
        -------
        hit_objects : HitObject
            The parsed hit object. This will be the concrete subclass given
            the type.

        Raises
        ------
        ValueError
            Raised when ``data`` does not describe a ``HitObject`` object.
        """
        try:
            x, y, time, type_, hitsound, *rest = data.split(",")
        except ValueError:
            raise ValueError(f"not enough elements in line, got {data!r}")

        try:
            # in old beatmaps (and potentially newer ones which were manually
            # edited?), x and y can be floats (see b/128). Without the
            # secondary float cast, parsing these maps would fail.
            # Lazer casts these to integers
            # (https://github.com/ppy/osu/blob/d4ea57c6607a77abb8a5e2fe55b220d8
            # dfeeb456/osu.Game/Rulesets/Objects/Legacy/ConvertHitObjectParser.
            # cs#L49), so we're still matching in-game positions even though we
            # technically lose precision from the .osu file by casting.
            x = int(float(x))
        except ValueError:
            raise ValueError(f"x should be an int, got {x!r}")

        try:
            y = int(float(y))
        except ValueError:
            raise ValueError(f"y should be an int, got {y!r}")

        try:
            time = timedelta(milliseconds=int(time))
        except ValueError:
            raise ValueError(f"type should be an int, got {time!r}")

        try:
            type_ = int(type_)
        except ValueError:
            raise ValueError(f"type should be an int, got {type_!r}")

        try:
            hitsound = int(hitsound)
        except ValueError:
            raise ValueError(f"hitsound should be an int, got {hitsound!r}")

        if type_ & Circle.type_code:
            parse = Circle._parse
        elif type_ & Slider.type_code:
            parse = partial(
                Slider._parse,
                timing_points=timing_points,
                slider_multiplier=slider_multiplier,
                slider_tick_rate=slider_tick_rate,
                format_version=format_version,
            )
        elif type_ & Spinner.type_code:
            parse = Spinner._parse
        elif type_ & HoldNote.type_code:
            parse = HoldNote._parse
        else:
            raise ValueError(f"unknown type code {type_!r}")

        # new combo info is in second bit (0-indexed)
        new_combo = bool(type_ & 0b00000100)
        # 3 bit int for combo skip is held in 4th, 5th, and 6th bits
        combo_skip = (type_ & 0b01110000) >> 4
        return parse(Position(x, y), time, hitsound, new_combo, combo_skip, rest)

    def pack(self):
        """The string representing this hit element used in .osu file,
        without trailing ``\\n``.

        Returns
        -------
        packed_str : str
            The packed str of this hit element.

        Raises
        ------
        ValueError
            Raised when essential member values are missing
            or are of incorrect type.
        """
        raise NotImplementedError("pack")


class Circle(HitObject):
    """A circle hit element.

    Parameters
    ----------
    position : Position
        Where this circle appears on the screen.
    time : timedelta
        When this circle appears in the map.
    hitsound : int
        The hitsound to play when this object is hit.
    new_combo : bool
        Whether this circle is the start of a new combo.
    combo_skip : int
        How many combo colors to skip if this circle is the start of a new
        combo.
    """

    type_code = 1

    @classmethod
    def _parse(cls, position, time, hitsound, new_combo, combo_skip, rest):
        if len(rest) > 1:
            raise ValueError("extra data: {rest!r}")

        return cls(position, time, hitsound, *rest, new_combo, combo_skip)

    def pack(self):
        """The string representing this circle hit element used in ``.osu`` file,
        without trailing ``\\n``.

        Returns
        -------
        packed_str : str
            The packed str of this circle hit element.

        Raises
        ------
        ValueError
            Raised when essential member values are missing
            or are of incorrect type.
        """
        # Circles do not have objectParams
        return ",".join(
            [
                _pack_float("x", self.position.x),
                _pack_float("y", self.position.y),
                _pack_timedelta("time", self.time),
                _pack_int("type", self._get_type_bits()),
                _pack_int("hitSound", self.hitsound),
                _pack_str("hitSample", self.addition),
            ]
        )


class Spinner(HitObject):
    """A spinner hit element

    Parameters
    ----------
    position : Position
        Where this spinner appears on the screen.
    time : timedelta
        When this spinner appears in the map.
    hitsound : int
        The hitsound to play when this object is hit.
    end_time : timedelta
        When this spinner ends in the map.
    addition : str
        Hitsound additions.
    new_combo : bool
        Whether this spinner is the start of a new combo.
    combo_skip : int
        How many combo colors to skip if this spinner is the start of a new
        combo.
    """

    type_code = 8
    time_related_attributes = frozenset({"time", "end_time"})

    def __init__(
        self,
        position,
        time,
        hitsound,
        end_time,
        addition="0:0:0:0:",
        new_combo=False,
        combo_skip=0,
    ):
        super().__init__(position, time, hitsound, addition, new_combo, combo_skip)
        self.end_time = end_time

    @classmethod
    def _parse(cls, position, time, hitsound, new_combo, combo_skip, rest):
        try:
            end_time, *rest = rest
        except ValueError:
            raise ValueError("missing end_time")

        try:
            end_time = timedelta(milliseconds=int(end_time))
        except ValueError:
            raise ValueError(f"end_time should be an int, got {end_time!r}")

        if len(rest) > 1:
            raise ValueError(f"extra data: {rest!r}")

        return cls(position, time, hitsound, end_time, *rest, new_combo, combo_skip)

    def pack(self):
        """The string representing this spinner hit element used in ``.osu`` file,
        without trailing ``\\n``.

        Returns
        -------
        packed_str : str
            The packed str of this spinner hit element.

        Raises
        ------
        ValueError
            Raised when essential member values are missing
            or are of incorrect type.
        """
        return ",".join(
            [
                _pack_float("x", self.position.x),
                _pack_float("y", self.position.y),
                _pack_timedelta("time", self.time),
                _pack_int("type", self._get_type_bits()),
                _pack_int("hitSound", self.hitsound),
                _pack_timedelta("endTime", self.end_time),
                _pack_str("hitSample", self.addition),
            ]
        )


def _slider_tick_progress(length, velocity, tick_distance):
    """Yield interior tick positions as fractions of the forward path."""
    # Match osu!'s SliderEventGenerator by adding distances in order. A beat
    # grid from np.arange can round differently at the strict 10 ms cutoff.
    # https://github.com/ppy/osu/blob/master/osu.Game/Rulesets/Objects/SliderEventGenerator.cs
    length = min(length, 100_000)
    step = min(tick_distance, length)
    if step <= 0:
        return
    distance = step
    cutoff = length - velocity * 10
    while distance < cutoff:
        yield distance / length
        distance += step


class Slider(HitObject):
    """A slider hit element.

    Parameters
    ----------
    position : Position
        Where this slider appears on the screen.
    time : datetime.timedelta
        When this slider appears in the map.
    end_time : datetime.timedelta
        When this slider ends in the map
    hitsound : int
        The sound played on the ticks of the slider.
    curve : Curve
        The slider's curve function.
    repeat : int
        The number of times the slider will repeat.
    length : float
        The length of this slider in osu! pixels.
    ticks : int or None
        Expected number of scoring points including the head and tail.
        Pass None to derive it from the path.
    num_beats : float
        The number of beats that this slider spans.
    tick_rate : float
        The number of ticks per beat, as defined in the
        `osu! file format <https://osu.ppy.sh/wiki/en/Client/File_formats/osu_(file_format)#difficulty>`_.
    ms_per_beat : int
        The milliseconds per beat during the segment of the beatmap that this
        slider appears in.
    edge_sounds : list[int]
        A list of hitsounds for each edge.
    edge_additions : list[str]
        A list of additions for each edge.
    addition : str
        Hitsound additions.
    new_combo : bool
        Whether this slider is the start of a new combo.
    combo_skip : int
        How many combo colors to skip if this slider is the start of a new
        combo.
    """

    type_code = 2
    time_related_attributes = frozenset({"time", "end_time", "ms_per_beat"})
    LEGACY_LAST_TICK_OFFSET = timedelta(milliseconds=36)

    def __init__(
        self,
        position,
        time,
        end_time,
        hitsound,
        curve,
        repeat,
        length,
        ticks,
        num_beats,
        tick_rate,
        ms_per_beat,
        edge_sounds,
        edge_additions,
        addition="0:0:0:0:",
        new_combo=False,
        combo_skip=0,
        _tick_progress=None,
    ):
        super().__init__(position, time, hitsound, addition, new_combo, combo_skip)
        self.end_time = end_time
        self.curve = curve
        self.repeat = repeat
        self.length = length
        if _tick_progress is None:
            pixels_per_beat = length * repeat / num_beats if num_beats else 0
            _tick_progress = tuple(
                _slider_tick_progress(
                    length, pixels_per_beat / ms_per_beat, pixels_per_beat / tick_rate
                )
            )
        self._tick_progress = _tick_progress
        self.ticks = 1 + repeat * (len(_tick_progress) + 1)
        if ticks is not None and ticks != self.ticks:
            raise ValueError(f"expected {ticks} ticks, generated {self.ticks}")
        self.num_beats = num_beats
        self.tick_rate = tick_rate
        self.ms_per_beat = ms_per_beat
        self.edge_sounds = edge_sounds
        self.edge_additions = edge_additions

    @property
    def _span_ms(self):
        return self.num_beats * self.ms_per_beat / self.repeat

    def _position_at(self, progress):
        # Some paths start with a zero-length segment.
        return self.position if progress == 0 else self.curve(progress)

    def _path_progress(self, elapsed):
        """Convert slider time to path progress, reflecting every other span."""
        duration = self.end_time - self.time
        if not duration:
            return self.repeat % 2
        span = elapsed / duration * self.repeat
        return 1 - abs(span % 2 - 1)

    @cached_property
    def tick_points(self):
        """Interior ticks, repeat points and the tail, in chronological order."""
        points = []
        span_ms = self._span_ms
        for span in range(self.repeat):
            reverse = span % 2
            ticks = reversed(self._tick_progress) if reverse else self._tick_progress
            for progress in ticks:
                time_progress = 1 - progress if reverse else progress
                offset = timedelta(milliseconds=(span + time_progress) * span_ms)
                pos = self._position_at(progress)
                points.append(Point(pos.x, pos.y, self.time + offset))

            pos = self._position_at(1 - reverse)
            end = self.time + timedelta(milliseconds=(span + 1) * span_ms)
            if span == self.repeat - 1:
                end = self.end_time
            points.append(Point(pos.x, pos.y, end))
        return points

    @cached_property
    def true_tick_points(self):
        """Tick points with the legacy judgement replacing the physical tail."""
        points = self.tick_points.copy()
        span_ms = self._span_ms
        if not span_ms:
            return points
        duration_ms = span_ms * self.repeat
        leniency_ms = self.LEGACY_LAST_TICK_OFFSET.total_seconds() * 1000
        elapsed_ms = max(duration_ms / 2, duration_ms - leniency_ms)
        progress = (elapsed_ms - (self.repeat - 1) * span_ms) / span_ms
        if self.repeat % 2 == 0:
            progress = 1 - progress
        pos = self._position_at(progress)
        offset = self.time + timedelta(milliseconds=elapsed_ms)
        points[-1] = Point(pos.x, pos.y, offset)
        return points

    @cached_property
    def hard_rock(self):
        """The ``HitObject`` as it would appear with
        :data:`~slider.mods.Mods.hard_rock` enabled.
        """
        if self.hr_enabled:
            return self

        kwargs = {}
        for name in inspect.signature(type(self)).parameters:
            value = getattr(self, name)
            if name == "position":
                value = Position(value.x, 384 - value.y)
            elif name == "curve":
                value = value.hard_rock
            kwargs[name] = value
        obj = type(self)(**kwargs)
        obj.hr_enabled = True
        return obj

    @classmethod
    def _parse(
        cls,
        position,
        time,
        hitsound,
        new_combo,
        combo_skip,
        rest,
        timing_points,
        slider_multiplier,
        slider_tick_rate,
        format_version,
    ):
        try:
            group_1, *rest = rest
        except ValueError:
            raise ValueError(f"missing required slider data in {rest!r}")

        try:
            slider_type, *raw_points = group_1.split("|")
        except ValueError:
            raise ValueError(
                "expected slider type and points in the first"
                f" element of rest, {rest!r}",
            )

        points = [position]
        for point in raw_points:
            try:
                x, y = point.split(":")
            except ValueError:
                raise ValueError(
                    f"expected points in the form x:y, got {point!r}",
                )

            try:
                x = int(x)
            except ValueError:
                raise ValueError("x should be an int, got {x!r}")

            try:
                y = int(y)
            except ValueError:
                raise ValueError("y should be an int, got {y!r}")

            points.append(Position(x, y))

        try:
            repeat, *rest = rest
        except ValueError:
            raise ValueError(f"missing repeat in {rest!r}")

        try:
            repeat = int(repeat)
        except ValueError:
            raise ValueError(f"repeat should be an int, got {repeat!r}")

        try:
            pixel_length, *rest = rest
        except ValueError:
            raise ValueError(f"missing pixel_length in {rest!r}")

        try:
            pixel_length = float(pixel_length)
        except ValueError:
            raise ValueError(
                f"pixel_length should be a float, got {pixel_length!r}",
            )

        try:
            raw_edge_sounds_grouped, *rest = rest
        except ValueError:
            raw_edge_sounds_grouped = ""

        raw_edge_sounds = raw_edge_sounds_grouped.split("|")
        edge_sounds = []
        if raw_edge_sounds != [""]:
            for edge_sound in raw_edge_sounds:
                try:
                    edge_sound = int(edge_sound)
                except ValueError:
                    raise ValueError(
                        f"edge_sound should be an int, got {edge_sound!r}",
                    )
                edge_sounds.append(edge_sound)

        try:
            edge_additions_grouped, *rest = rest
        except ValueError:
            edge_additions_grouped = ""

        if edge_additions_grouped:
            edge_additions = edge_additions_grouped.split("|")
        else:
            edge_additions = []

        if len(rest) > 1:
            raise ValueError(f"extra data: {rest!r}")

        for tp in reversed(timing_points):
            if tp.offset <= time:
                break
        else:
            tp = timing_points[0]

        if tp.parent is not None:
            velocity_multiplier = np.clip(-100 / tp.ms_per_beat, 0.1, 10)
            ms_per_beat = tp.parent.ms_per_beat
        else:
            velocity_multiplier = 1
            ms_per_beat = tp.ms_per_beat

        if repeat < 1 or slider_tick_rate <= 0 or slider_multiplier <= 0:
            raise ValueError("slider repeat, tick rate and multiplier must be positive")

        # Span duration = length / (SliderMultiplier * 100 * SV) * beatLength.
        # https://osu.ppy.sh/wiki/en/Client/File_formats/osu_(file_format)#slider-curves
        # Keep osu!'s float32 rounding for the inverse velocity multiplier.
        # https://github.com/ppy/osu/blob/master/osu.Game/Rulesets/Objects/Legacy/LegacyRulesetExtensions.cs
        bpm_multiplier = float(np.float32(100 / velocity_multiplier)) / 100
        velocity = slider_multiplier * 100 / (ms_per_beat * bpm_multiplier)
        tick_distance = velocity * ms_per_beat / slider_tick_rate
        if format_version < 8:
            # https://github.com/ppy/osu/blob/master/osu.Game.Rulesets.Osu/Beatmaps/OsuBeatmapConverter.cs
            tick_distance /= velocity_multiplier
        progress = tuple(_slider_tick_progress(pixel_length, velocity, tick_distance))
        duration_ms = repeat * pixel_length / velocity
        num_beats = duration_ms / ms_per_beat
        duration = timedelta(milliseconds=duration_ms)

        return cls(
            position,
            time,
            time + duration,
            hitsound,
            Curve.from_kind_and_points(slider_type, points, pixel_length),
            repeat,
            pixel_length,
            None,
            num_beats,
            slider_tick_rate,
            ms_per_beat,
            edge_sounds,
            edge_additions,
            *rest,
            _tick_progress=progress,
            new_combo=new_combo,
            combo_skip=combo_skip,
        )

    def pack(self):
        """The string representing this slider hit element used in ``.osu`` file,
        without trailing ``\\n``.

        Returns
        -------
        packed_str : str
            The packed str of this slider hit element.

        Raises
        ------
        ValueError
            Raised when essential member values are missing
            or are of incorrect type.
        """
        return ",".join(
            [
                _pack_float("x", self.position.x),
                _pack_float("y", self.position.y),
                _pack_timedelta("time", self.time),
                _pack_int("type", self._get_type_bits()),
                _pack_int("hitSound", self.hitsound),
                self.curve.pack(),
                _pack_int("slides", self.repeat),
                _pack_float("length", self.length),
                "|".join(
                    _pack_int("edgeSound", edge_sound)
                    for edge_sound in self.edge_sounds
                ),
                "|".join(
                    _pack_str("edgeSet", edge_addition)
                    for edge_addition in self.edge_additions
                ),
                _pack_str("hitSample", self.addition),
            ]
        )


class HoldNote(HitObject):
    """A HoldNote hit element.

    Parameters
    ----------
    position : Position
        Where this HoldNote appears on the screen.
    time : timedelta
        When this HoldNote appears in the map.
    new_combo : bool
        Whether this HoldNote is the start of a new combo.
    combo_skip : int
        How many combo colors to skip if this HoldNote is the start of a new
        combo.

    Notes
    -----
    A ``HoldNote`` can only appear in an osu!mania map.
    """

    type_code = 128
    time_related_attributes = frozenset({"time", "end_time"})

    def __init__(
        self,
        position,
        time,
        hitsound,
        end_time,
        addition="0:0:0:0:",
        new_combo=False,
        combo_skip=0,
    ):
        super().__init__(position, time, hitsound, addition, new_combo, combo_skip)
        self.end_time = end_time

    @classmethod
    def _parse(cls, position, time, hitsound, new_combo, combo_skip, rest):
        try:
            end_time, *rest = rest
        except ValueError:
            raise ValueError("missing end_time")

        try:
            end_time = timedelta(milliseconds=int(end_time))
        except ValueError:
            raise ValueError(f"end_time should be an int, got {end_time!r}")
        if len(rest) > 1:
            raise ValueError("extra data: {rest!r}")

        return cls(position, time, hitsound, end_time, new_combo, combo_skip, *rest)

    def pack(self):
        """The string representing this HoldNote hit element used in ``.osu`` file,
        without trailing ``\\n``.

        Returns
        -------
        packed_str : str
            The packed str of this HoldNote hit element.

        Raises
        ------
        ValueError
            Raised when essential member values are missing
            or are of incorrect type.
        """
        # HoldNotes differ with Sliders in that their endTime is
        # joined with hitSample with ':' rather than with ','
        return ",".join(
            [
                _pack_int("x", self.position.x),
                _pack_int("y", self.position.y),
                _pack_timedelta("time", self.time),
                _pack_int("type", self._get_type_bits()),
                _pack_int("hitSound", self.hitsound),
                ":".join(
                    [
                        _pack_timedelta("endTime", self.end_time),
                        _pack_str("hitSample", self.addition),
                    ]
                ),
            ]
        )



def _get_as_str(groups, section, field, default=no_default):
    """Lookup a field from a given section.

    Parameters
    ----------
    groups : dict[str, dict[str, str]]
        The grouped osu! file.
    section : str
        The section to read from.
    field : str
        The field to read.
    default : int, optional
        A value to return if ``field`` is not in ``groups[section]``.

    Returns
    -------
    cs : str
        ``groups[section][field]`` or default if ``field` is not in
         ``groups[section]``.
    """
    try:
        mapping = groups[section]
    except KeyError:
        if default is no_default:
            raise ValueError(f"missing section {section!r}")
        return default

    try:
        return mapping[field]
    except KeyError:
        if default is no_default:
            raise ValueError(f"missing field {field!r} in section {section!r}")
        return default


def _get_as_int(groups, section, field, default=no_default):
    """Lookup a field from a given section and parse it as an integer.

    Parameters
    ----------
    groups : dict[str, dict[str, str]]
        The grouped osu! file.
    section : str
        The section to read from.
    field : str
        The field to read and parse.
    default : int, optional
        A value to return if ``field`` is not in ``groups[section]``.

    Returns
    -------
    integer : int
        ``int(groups[section][field])`` or default if ``field` is not in
        ``groups[section]``.
    """
    v = _get_as_str(groups, section, field, default)

    if v is default:
        return v

    try:
        return int(v)
    except ValueError:
        raise ValueError(
            f"field {field!r} in section {section!r} should be an int," f" got {v!r}",
        )


def _get_as_int_list(groups, section, field, default=no_default):
    """Lookup a field from a given section and parse it as an integer list.

    Parameters
    ----------
    groups : dict[str, dict[str, str]]
        The grouped osu! file.
    section : str
        The section to read from.
    field : str
        The field to read and parse.
    default : int, optional
        A value to return if ``field`` is not in ``groups[section]``.

    Returns
    -------
    ints : list[int]
        ``int(groups[section][field])`` or default if ``field` is not in
        ``groups[section]``.
    """
    v = _get_as_str(groups, section, field, default)

    if v is default:
        return v

    if not v:
        return []

    try:
        return [int(e.strip()) for e in v.split(",")]
    except ValueError:
        raise ValueError(
            f"field {field!r} in section {section!r} should be an int list,"
            f" got {v!r}",
        )


def _get_as_float(groups, section, field, default=no_default):
    """Lookup a field from a given section and parse it as an float

    Parameters
    ----------
    groups : dict[str, dict[str, str]]
        The grouped osu! file.
    section : str
        The section to read from.
    field : str
        The field to read and parse.
    default : float, optional
        A value to return if ``field`` is not in ``groups[section]``.

    Returns
    -------
    f : float
        ``float(groups[section][field])`` or default if ``field` is not in
        ``groups[section]``.
    """
    v = _get_as_str(groups, section, field, default)

    if v is default:
        return v

    try:
        return float(v)
    except ValueError:
        raise ValueError(
            f"field {field!r} in section {section!r} should be a float," f" got {v!r}",
        )


def _get_as_bool(groups, section, field, default=no_default):
    """Lookup a field from a given section and parse it as an float

    Parameters
    ----------
    groups : dict[str, dict[str, str]]
        The grouped osu! file.
    section : str
        The section to read from.
    field : str
        The field to read and parse.
    default : float, optional
        A value to return if ``field`` is not in ``groups[section]``.

    Returns
    -------
    f : float
        ``float(groups[section][field])`` or default if ``field` is not in
        ``groups[section]``.
    """
    v = _get_as_str(groups, section, field, default)

    if v is default:
        return v

    try:
        # cast to int then to bool because '0' is still True; bools are written
        # to the file as '0' and '1' so this is safe.
        return bool(int(v))
    except ValueError:
        raise ValueError(
            f"field {field!r} in section {section!r} should be a bool," f" got {v!r}",
        )


def _invalid_to_default(field: str, field_value, expected_type, default=no_default):
    """
    Replaces the field_value with default value if it is invalid
    (missing or of incorrect type).

    Parameters
    ----------
    field : str
        The name of the field.
    field_value : Any
        Field value.
    expected_type : Any
        The expected type of ``field_value``.
    default : float, optional
        A value to return if ``field`` is invalid.

    Returns
    -------
    field_value : Any
        Valid ``field_value``

    Raises
    ------
    ValueError
        Raised when ``field_value`` is missing or is of incorrect type,
        but no default value is available.
    """
    if isinstance(field_value, expected_type):
        return field_value

    if default is no_default:
        raise ValueError(
            f"field {field!r} should be a {expected_type.__name__!r},"
            f" got {field_value.__class__.__name__!r}",
        )

    return default


def _pack_timedelta(field: str, td: timedelta, default=no_default):
    """Pack timedelta to a string.

    Parameters
    ----------
    field : str
        The name  of the field to be packed.
    td : timedelta
        The value to be packed to string.
    default : timedelta, optional
        A value to return if ``td`` is not valid.

    Returns
    -------
    packed_str : str
        The packed str.

    Raises
    ------
    ValueError
        Raised when ``td`` is not a timedelta and default is not available.
    """
    td = _invalid_to_default(field, td, timedelta, default)
    return str(td // timedelta(milliseconds=1))


def _pack_bool(field: str, bool_in: bool, default=no_default):
    """Pack bool to a string.

    Parameters
    ----------
    field : str
        The name  of the field to be packed.
    bool_in : bool
        The value to be packed to string.
    default : bool, optional
        A value to return if ``bool_in`` is not valid.

    Returns
    -------
    packed_str : str
        The packed str.

    Raises
    ------
    ValueError
        Raised when ``bool_in`` is not a bool and default is not available.
    """
    bool_in = _invalid_to_default(field, bool_in, bool, default)
    return "1" if bool_in else "0"


def _pack_int(field: str, int_in: int, default=no_default):
    """Pack int to a string.

    Parameters
    ----------
    field : str
        The name  of the field to be packed.
    int_in : int
        The value to be packed to string.
    default : int, optional
        A value to return if ``int_in`` is not valid.

    Returns
    -------
    packed_str : str
        The packed str.

    Raises
    ------
    ValueError
        Raised when ``int_in`` is not a int and default is not available.
    """
    int_in = _invalid_to_default(field, int_in, int, default)
    return str(int(int_in))


def _pack_float(field: str, float_in: float or int, default=no_default):
    """Pack float to a string. If the float number can be converted to
    int without loss, return the packed string of the converted int.

    Parameters
    ----------
    field : str
        The name  of the field to be packed.
    float_in : float
        The value to be packed to string.
    default : float, optional
        A value to return if ``float_in`` is not valid.

    Returns
    -------
    packed_str : str
        The packed str.

    Raises
    ------
    ValueError
        Raised when ``float_in`` is not a float and default is not available.
    """
    float_in = _invalid_to_default(field, float_in, (int, float), default)
    # try to give out an int-like string when packing float fields,
    # as osu! client does
    int_ = int(float_in)
    return str(int_) if int_ == float_in else str(float_in)


def _pack_str(field: str, str_in: str, default=no_default):
    """Pack string to a string, with validity check.

    Parameters
    ----------
    field : str
        The name  of the field to be packed.
    str_in : str
        The value to be packed to string.
    default : str, optional
        A value to return if ``str_in`` is not valid.

    Returns
    -------
    packed_str : str
        The packed str.

    Raises
    ------
    ValueError
        Raised when ``str_in`` is not a str and default is not available.
    """
    str_in = _invalid_to_default(field, str_in, str, default)
    return str_in


def _pack_int_enum(field: str, enum_in: IntEnum, default=no_default):
    """Pack IntEnum to a string.

    Parameters
    ----------
    field : str
        The name  of the field to be packed.
    enum_in : IntEnum
        The value to be packed to string.
    default : IntEnum, optional
        A value to return if ``enum_in`` is not valid.

    Returns
    -------
    packed_str : str
        The packed str.

    Raises
    ------
    ValueError
        Raised when ``enum_in`` is not a IntEnum and default is not available.
    """
    enum_in = _invalid_to_default(field, enum_in, IntEnum, default)
    return str(int(enum_in))


def _pack_str_list(field: str, list_str: list, sep: str = " ", default=no_default):
    """Pack a list of string to a string, with `sep` as separator
    between elements.

    Parameters
    ----------
    field : str
        The name  of the field to be packed.
    list_str : list
        The value to be packed to string.
    sep : str
        separator to join packed strings of elements
    default : list, optional
        A value to return if ``list_str`` is not valid.

    Returns
    -------
    packed_str : str
        The packed str.

    Raises
    ------
    ValueError
        Raised when ``list_str`` is not a list of str
        and default is not available.
    """
    list_str = _invalid_to_default(field, list_str, list, default)
    return sep.join(list_str)


def _pack_timedelta_list(field: str, list_td: list, sep: str = ",", default=no_default):
    """Pack a list of timedelta to a string, with `sep` as separator
    between elements.

    Parameters
    ----------
    field : str
        The name  of the field to be packed.
    list_td : list
        The value to be packed to string.
    sep : str
        separator to join packed strings of elements
    default : list, optional
        A value to return if ``list_td`` is not valid.

    Returns
    -------
    packed_str : str
        The packed str.

    Raises
    ------
    ValueError
        Raised when ``list_td`` is not a list of timedelta
        and default is not available.
    """
    list_td = _invalid_to_default(field, list_td, list, default)
    return sep.join(str(td // timedelta(milliseconds=1)) for td in list_td)
