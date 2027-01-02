import inspect
import operator as op
import re
from datetime import timedelta
from enum import IntEnum, unique
from functools import cached_property, partial
from itertools import chain, cycle, islice
from zipfile import ZipFile

import numpy as np

from .curve import Curve
from .game_mode import GameMode
from .mods import ar_to_ms, circle_radius, ms_300_to_od, ms_to_ar, od_to_ms_300
from .position import Point, Position, distance
from .utils import (
    accuracy as calculate_accuracy,
    memoize,
    no_default,
    orange,
)
from .hit_objects import (
    TimingPoint, HitObject, Circle, Spinner, Slider, HoldNote, _get_as_str, _get_as_float, _get_as_int, _get_as_bool, _get_as_int_list,
    _pack_bool, _pack_float, _pack_int, _pack_int_enum, _pack_str,
    _pack_timedelta, _pack_str_list, _pack_timedelta_list
)



def _moving_average_by_time(times, data, delta, num):
    """Take the moving average of some values and sample it at regular
    frequencies.

    Parameters
    ----------
    times : np.ndarray
        The array of times to use in the average.
    data : np.ndarray
        The array of values to take the average of. Each column is averaged
        independently.
    delta : int or float
        The length of the leading and trailing window in seconds
    num : int
        The number of samples to take.

    Returns
    -------
    times : np.ndarray
        A column vector of the times sampled at.
    averages : np.ndarray
        A column array of the averages. 1 column per column in the input
    """

    # take an even sample from 0 to the end time
    out_times = np.linspace(
        times[0].item(),
        times[-1].item(),
        num,
        dtype="timedelta64[ns]",
    )
    delta = np.timedelta64(int(delta * 1e9), "ns")

    # compute the start and stop indices for each sampled window
    window_start_ixs = np.searchsorted(times[:, 0], out_times - delta)
    window_stop_ixs = np.searchsorted(times[:, 0], out_times + delta)

    # a 2d array of shape ``(num, 2)`` where each row holds the start and stop
    # index for the window
    window_ixs = np.stack([window_start_ixs, window_stop_ixs], axis=1)

    # append a nan to the end of the values so that we can do many slices all
    # the way to the end in reduceat
    values = np.vstack([data, [np.nan] * data.shape[1]])

    # sum the values in the ranges ``[window_start_ixs, window_stop_ixs)``
    window_sums = np.add.reduceat(values, window_ixs.ravel())[::2]
    window_sizes = np.diff(window_ixs, axis=1).ravel()
    # convert window_sizes of 0 to 1 (inplace) to prevent division by zero
    np.clip(window_sizes, 1, None, out=window_sizes)

    out_values = np.stack(window_sums / window_sizes.reshape((-1, 1)))

    return out_times.reshape((-1, 1)), out_values


class Beatmap:
    """A beatmap for osu! standard.

    Parameters
    ----------
    format_version : int
        The version of the beatmap file.
    audio_filename : str
        The location of the audio file relative to the unpacked ``.osz``
        directory.
    audio_lead_in : timedelta
        The amount of time added before the audio file begins playing. Useful
        selection menu.
    preview_time : timedelta
        When the audio file should begin playing when selected in the song for
        audio files that begin immediately.
    countdown : bool
        Should the countdown be displayed before the first hit object.
    sample_set : str
        The set of hit sounds to use through the beatmap.
    stack_leniency : float
        How often closely placed hit objects will be placed together.
    mode : GameMode
        The game mode.
    letterbox_in_breaks : bool
        Should the letterbox appear during breaks.
    widescreen_storyboard : bool
        Should the storyboard be widescreen?
    bookmarks : list[timedelta]
        The time for all of the bookmarks.
    distance_spacing : float
        A multiplier for the 'distance snap' feature.
    beat_divisor : int
        The beat division for placing objects.
    grid_size : int
        The size of the grid for the 'grid snap' feature.
    timeline_zoom : float
        The zoom in the editor timeline.
    title : str
        The title of the song limited to ascii characters.
    title_unicode : str
        The title of the song with unicode support.
    artist : str
        The name of the song artist limited to ascii characters.
    artist_unicode : str
        The name of the song artist with unicode support.
    creator : str
        The username of the mapper.
    version : str
        The name of the beatmap's difficulty.
    source : str
        The origin of the song.
    tags : list[str]
        A collection of words describing the song. This is searchable on the
        osu! website.
    beatmap_id : int or None
        The id of this single beatmap. Old beatmaps did not store this in the
        file.
    beatmap_set_id : int or None
        The id of this beatmap set. Old beatmaps did not store this in the
        file.
    hp_drain_rate : float
        The ``HP`` attribute of the beatmap.
    circle_size, : float
        The ``CS`` attribute of the beatmap.
    overall_difficulty : float
        The ``OD`` attribute of the beatmap.
    approach_rate : float
        The ``AR`` attribute of the beatmap.
    slider_multiplier : float
        The multiplier for slider velocity.
    slider_tick_rate : float
        How often slider ticks appear.
    timing_points : list[TimingPoint]
        The timing points the the map.
    hit_objects : list[HitObject]
        The hit objects in the map.

    Notes
    -----
    This is currently missing the storyboard data.
    """

    _version_regex = re.compile(r"^osu file format v(\d+)$")

    def __init__(
        self,
        *,
        format_version,
        audio_filename,
        audio_lead_in,
        preview_time,
        countdown,
        sample_set,
        stack_leniency,
        mode,
        letterbox_in_breaks,
        widescreen_storyboard,
        bookmarks,
        distance_spacing,
        beat_divisor,
        grid_size,
        timeline_zoom,
        title,
        title_unicode,
        artist,
        artist_unicode,
        creator,
        version,
        source,
        tags,
        beatmap_id,
        beatmap_set_id,
        hp_drain_rate,
        circle_size,
        overall_difficulty,
        approach_rate,
        slider_multiplier,
        slider_tick_rate,
        timing_points,
        hit_objects,
    ):
        self.format_version = format_version
        self.audio_filename = audio_filename
        self.audio_lead_in = audio_lead_in
        self.preview_time = preview_time
        self.countdown = countdown
        self.sample_set = sample_set
        self.stack_leniency = stack_leniency
        self.mode = mode
        self.letterbox_in_breaks = letterbox_in_breaks
        self.widescreen_storyboard = widescreen_storyboard
        self.bookmarks = bookmarks
        self.distance_spacing = distance_spacing
        self.beat_divisor = beat_divisor
        self.grid_size = grid_size
        self.timeline_zoom = timeline_zoom
        self.title = title
        self.title_unicode = title_unicode
        self.artist = artist
        self.artist_unicode = artist_unicode
        self.creator = creator
        self.version = version
        self.source = source
        self.tags = tags
        self.beatmap_id = beatmap_id
        self.beatmap_set_id = beatmap_set_id
        self.hp_drain_rate = hp_drain_rate
        self.circle_size = circle_size
        self.overall_difficulty = overall_difficulty
        self.approach_rate = approach_rate
        self.slider_multiplier = slider_multiplier
        self.slider_tick_rate = slider_tick_rate
        self.timing_points = timing_points
        self._hit_objects = hit_objects
        # cache hit object stacking at different ar and cs values
        self._hit_objects_with_stacking = {}

        # cache the stars with different mod combinations
        self._stars_cache = {}
        self._aim_stars_cache = {}
        self._speed_stars_cache = {}
        self._rhythm_awkwardness_cache = {}

    @property
    def display_name(self):
        """The name of the map as it appears in game."""
        return f"{self.artist} - {self.title} [{self.version}]"

    @memoize
    def bpm_min(self, *, half_time=False, double_time=False):
        """The minimum BPM in this beatmap.

        Parameters
        ----------
        half_time : bool
            The BPM with half time enabled.
        double_time : bool
            The BPM with double time enabled.

        Returns
        -------
        bpm : float
            The minimum BPM in this beatmap.
        """
        bpm = min(p.bpm for p in self.timing_points if p.bpm)
        if double_time:
            bpm *= 1.5
        elif half_time:
            bpm *= 0.75
        return bpm

    @memoize
    def bpm_max(self, *, half_time=False, double_time=False):
        """The maximum BPM in this beatmap.

        Parameters
        ----------
        half_time : bool
            The BPM with half time enabled.
        double_time : bool
            The BPM with double time enabled.

        Returns
        -------
        bpm : float
            The maximum BPM in this beatmap.
        """
        bpm = max(p.bpm for p in self.timing_points if p.bpm)
        if double_time:
            bpm *= 1.5
        elif half_time:
            bpm *= 0.75
        return bpm

    def hp(self, *, easy=False, hard_rock=False):
        """Compute the Health Drain (HP) value for different mods.

        Parameters
        ----------
        easy : bool, optional
            HP with the easy mod enabled.
        hard_rock : bool, optional
            HP with the hard rock mod enabled.

        Returns
        -------
        hp : float
            The HP value.
        """
        hp = self.hp_drain_rate
        if hard_rock:
            hp = min(1.4 * hp, 10)
        elif easy:
            hp /= 2
        return hp

    def cs(self, *, easy=False, hard_rock=False):
        """Compute the Circle Size (CS) value for different mods.

        Parameters
        ----------
        easy : bool, optional
            CS with the easy mod enabled.
        hard_rock : bool, optional
            CS with the hard rock mod enabled.

        Returns
        -------
        cs : float
            The CS value.
        """
        cs = self.circle_size
        if hard_rock:
            cs = min(1.3 * cs, 10)
        elif easy:
            cs /= 2
        return cs

    def od(self, *, easy=False, hard_rock=False, half_time=False, double_time=False):
        """Compute the Overall Difficulty (OD) value for different mods.

        Parameters
        ----------
        easy : bool, optional
            OD with the easy mod enabled.
        hard_rock : bool, optional
            OD with the hard rock mod enabled.
        half_time : bool, optional
            Effective OD with the half time mod enabled.
        double_time : bool, optional
            Effective OD with the double time mod enabled.

        Returns
        -------
        od : float
            The OD value.
        """
        od = self.overall_difficulty
        if hard_rock:
            od = min(1.4 * od, 10)
        elif easy:
            od /= 2

        if double_time:
            od = ms_300_to_od(2 * od_to_ms_300(od) / 3)
        elif half_time:
            od = ms_300_to_od(4 * od_to_ms_300(od) / 3)

        return od

    def ar(self, *, easy=False, hard_rock=False, half_time=False, double_time=False):
        """Compute the Approach Rate (AR) value for different mods.

        Parameters
        ----------
        easy : bool, optional
            AR with the easy mod enabled.
        hard_rock : bool, optional
            AR with the hard rock mod enabled.
        half_time : bool, optional
            Effective AR with the half time mod enabled.
        double_time : bool, optional
            Effective AR with the double time mod enabled.

        Returns
        -------
        ar : float
            The effective AR value.

        Notes
        -----
        ``double_time`` and ``half_time`` do not actually affect the in game
        AR; however, because the map is sped up or slowed down, the effective
        approach rate is changed.
        """
        ar = self.approach_rate
        if easy:
            ar /= 2
        elif hard_rock:
            ar = min(1.4 * ar, 10)

        if double_time:
            ar = ms_to_ar(2 * ar_to_ms(ar) / 3)
        elif half_time:
            ar = ms_to_ar(4 * ar_to_ms(ar) / 3)

        return ar

    def hit_objects(
        self,
        *,
        circles=True,
        sliders=True,
        spinners=True,
        stacking=True,
        easy=False,
        hard_rock=False,
        double_time=False,
        half_time=False,
    ):
        """Retrieve hit_objects.

        Parameters
        ----------
        circles : bool, optional
            If circles should be included.
        sliders : bool, optional
            If sliders should be included.
        spinners : bool, optional
            If spinners should be included.
        stacking : bool, optional
            If stacking should be calculated.
        easy : bool, optional
            Get the effective position of the hit objects with easy enabled.
        hard_rock : bool, optional
            Get the effective position of the hit objects with hard rock
            enabled.
        half_time : bool, optional
            Get the effective position of the hit objects with half time
            enabled.
        double_time : bool, optional
            Get the effective position of the hit objects with double time
            enabled.

        Returns
        -------
        hit_objects : list[HitObject]
            The objects with their effective positions and timings given the
            parameter set.
        """

        hit_objects = self._hit_objects

        if hard_rock:
            hit_objects = [ob.hard_rock for ob in hit_objects]

        if stacking:
            ar = self.ar(easy=easy, hard_rock=hard_rock)
            cs = self.cs(easy=easy, hard_rock=hard_rock)
            # stacking changes with ar and cs (or equivalently EZ/HR), so only
            # cache up to ar and cs
            stacking_key = (ar, cs)

            if self.format_version >= 6:
                resolve_stacking_method = self._resolve_stacking
            else:
                resolve_stacking_method = self._resolve_stacking_old

            # use cache if available
            if stacking_key in self._hit_objects_with_stacking:
                hit_objects = self._hit_objects_with_stacking[stacking_key]
            else:
                hit_objects = resolve_stacking_method(hit_objects, ar, cs)
                # cache stacking calculation
                self._hit_objects_with_stacking[stacking_key] = hit_objects

        if double_time:
            hit_objects = [ob.double_time for ob in hit_objects]
        elif half_time:
            hit_objects = [ob.half_time for ob in hit_objects]

        keep_classes = []
        if spinners:
            keep_classes.append(Spinner)
        if circles:
            keep_classes.append(Circle)
        if sliders:
            keep_classes.append(Slider)

        return tuple(ob for ob in hit_objects if isinstance(ob, tuple(keep_classes)))

    def _resolve_stacking(self, hit_objects, ar, cs):
        """
        Adjusts the hit objects to account for stacking in beatmap versions 6
        and up.

        Parameters
        ----------
        hit_objects : list[HitObject]
            The objects to resolve stacking for.
        ar : float
            The approach rate to resolve stacking for.
        cs : float
            The circle size to resolve stacking for.

        Returns
        -------
        hit_objects : list[HitObject]
            The objects with their new positions, as adjusted by account for
            stacking.
        """
        stack_threshold = ar_to_ms(ar) * self.stack_leniency
        stack_threshold = timedelta(milliseconds=stack_threshold)
        stack_dist = 3
        stack_height = {ob: 0 for ob in hit_objects}
        # reverse list so it's easier to process
        hit_objects = list(reversed(hit_objects))

        for i, ob_i in enumerate(hit_objects):

            if stack_height[ob_i] != 0 or isinstance(ob_i, Spinner):
                continue

            if isinstance(ob_i, Circle):
                for n, ob_n in enumerate(hit_objects[i + 1 :], start=i + 1):

                    if isinstance(ob_n, Spinner):
                        continue

                    if hasattr(ob_n, "end_time"):
                        end_time = ob_n.end_time
                    else:
                        end_time = ob_n.time

                    if (ob_i.time - end_time) > stack_threshold:
                        break

                    if (
                        isinstance(ob_n, Slider)
                        and distance(ob_n.curve(1), ob_i.position) < stack_dist
                    ):
                        offset = stack_height[ob_i] - stack_height[ob_n] + 1

                        for hj in hit_objects[i:n]:
                            # For each object which was declared under this
                            # slider, we will offset it to appear *below*
                            # the slider end (rather than above).
                            dist = distance(ob_n.curve(1), hj.position)
                            if dist < stack_dist:
                                stack_height[hj] -= offset

                        # We have hit a slider.  We should restart calculation
                        # using this as the new base.
                        # Breaking here will mean that the slider still has
                        # stack_height of 0, so it will be handled
                        # in the i-outer-loop.
                        break

                    if distance(ob_n.position, ob_i.position) < stack_dist:
                        # Keep processing as if there are no sliders.
                        # If we come across a slider, this gets cancelled out.
                        # NOTE: Sliders with start positions stacking
                        # are a special case that is also handled here.
                        stack_height[ob_n] = stack_height[ob_i] + 1
                        ob_i = ob_n

            elif isinstance(ob_i, Slider):
                # We have hit the first slider in a possible stack.
                # From this point on, we ALWAYS stack positive regardless.
                for n, ob_n in enumerate(hit_objects[i + 1 :], start=i + 1):

                    if isinstance(ob_n, Spinner):
                        continue

                    if ob_i.time - ob_n.time > stack_threshold:
                        break

                    if isinstance(ob_n, Slider):
                        ob_n_end_position = ob_n.curve(1)
                    else:
                        ob_n_end_position = ob_n.position

                    if distance(ob_n_end_position, ob_i.position) < stack_dist:
                        stack_height[ob_n] = stack_height[ob_i] + 1
                        ob_i = ob_n

        # reverse list again so it's normal
        hit_objects = list(reversed(hit_objects))

        # apply stacking
        radius = circle_radius(cs)
        stack_offset = radius / 10

        for hit_object in hit_objects:
            offset = stack_offset * stack_height[hit_object]
            p = hit_object.position
            p_new = Position(p.x - offset, p.y - offset)
            hit_object.position = p_new

        return hit_objects

    def _resolve_stacking_old(self, hit_objects, ar, cs):
        """
        Adjusts the hit objects to account for stacking in beatmap versions 5
        and below.

        Parameters
        ----------
        hit_objects : list[HitObject]
            The objects to resolve stacking for.
        ar : float
            The approach rate to resolve stacking for.
        cs : float
            The circle size to resolve stacking for.

        Returns
        -------
        hit_objects : list[HitObject]
            The objects with their new positions, as adjusted by account for
            stacking.
        """
        stack_threshold = ar_to_ms(ar) * self.stack_leniency
        stack_threshold = timedelta(milliseconds=stack_threshold)
        stack_dist = 3
        stack_height = {ob: 0 for ob in hit_objects}
        for i, ob_i in enumerate(hit_objects):

            if stack_height[ob_i] != 0 and not isinstance(ob_i, Slider):
                continue

            if hasattr(ob_i, "end_time"):
                start_time = ob_i.end_time
            else:
                start_time = ob_i.time
            slider_stack = 0

            for j, ob_j in enumerate(hit_objects[i + 1 :], start=i + 1):

                if ob_j.time - stack_threshold > start_time:
                    break

                if distance(ob_j.position, ob_i.position) < stack_dist:
                    stack_height[ob_i] += 1

                    if hasattr(ob_j, "end_time"):
                        start_time = ob_j.end_time
                    else:
                        start_time = ob_j.time

                elif (
                    isinstance(ob_i, Slider)
                    and distance(ob_j.position, ob_i.curve(1)) < stack_dist
                ):
                    # Case for sliders - bump notes down and right,
                    # rather than up and left.
                    slider_stack += 1
                    stack_height[ob_j] -= slider_stack

                    if hasattr(ob_j, "end_time"):
                        start_time = ob_j.end_time
                    else:
                        start_time = ob_j.time

        # apply stacking
        radius = circle_radius(cs)
        stack_offset = radius / 10

        for hit_object in hit_objects:
            offset = stack_offset * stack_height[hit_object]
            p = hit_object.position
            p_new = Position(p.x - offset, p.y - offset)
            hit_object.position = p_new

        return hit_objects

    @cached_property
    def _hit_object_times(self):
        """a (sorted) list of hitobject time's, so they can be searched with
        ``np.searchsorted``
        """
        return [hitobj.time for hitobj in self._hit_objects]

    def closest_hitobject(self, t, side="left"):
        """The hitobject closest in time to ``t``.

        Parameters
        ----------
        t : datetime.timedelta
            The time to find the hitobject closest to.
        side : {"left", "right"}
            Whether to prefer the earlier (left) or later (right) hitobject
            when breaking ties.

        Returns
        -------
        hit_object : HitObject
            The closest hitobject in time to ``t``.
        None
            If the beatmap has no hitobjects.
        """
        if len(self._hit_objects) == 0:
            raise ValueError(
                f"The beatmap {self!r} must have at least one "
                "hit object to determine the closest hitobject."
            )
        if len(self._hit_objects) == 1:
            return self._hit_objects[0]

        i = np.searchsorted(self._hit_object_times, t)
        # if ``t`` is after the last hitobject, an index of
        # len(self._hit_objects) will be returned. The last hitobject will
        # always be the closest hitobject in this case.
        if i == len(self._hit_objects):
            return self._hit_objects[-1]
        # similar logic follows for the first hitobject.
        if i == 0:
            return self._hit_objects[0]

        # searchsorted tells us the two closest hitobjects, but not which is
        # closer. Check both candidates.
        hitobj1 = self._hit_objects[i - 1]
        hitobj2 = self._hit_objects[i]
        dist1 = abs(hitobj1.time - t)
        dist2 = abs(hitobj2.time - t)

        hitobj1_closer = dist1 <= dist2 if side == "left" else dist1 < dist1

        if hitobj1_closer:
            return hitobj1
        return hitobj2

    @cached_property
    def max_combo(self):
        """The highest combo that can be achieved on this beatmap."""
        max_combo = 0

        for hit_object in self._hit_objects:
            if isinstance(hit_object, Slider):
                max_combo += hit_object.ticks
            else:
                max_combo += 1

        return max_combo

    def __repr__(self):
        return f"<{type(self).__qualname__}: {self.display_name}>"

    @classmethod
    def from_osz_path(cls, path):
        """Read a beatmap collection from an ``.osz`` file on disk.

        Parameters
        ----------
        path : str or pathlib.Path
            The file path to read from.

        Returns
        -------
        beatmaps : dict[str, Beatmap]
            A mapping from difficulty name to the parsed Beatmap.

        Raises
        ------
        ValueError
            Raised when the file cannot be parsed as a ``.osz`` file.
        """
        with ZipFile(path) as zf:
            return cls.from_osz_file(zf)

    @classmethod
    def from_path(cls, path):
        """Read in a ``Beatmap`` object from a file on disk.

        Parameters
        ----------
        path : str or pathlib.Path
            The path to the file to read from.

        Returns
        -------
        beatmap : Beatmap
            The parsed beatmap object.

        Raises
        ------
        ValueError
            Raised when the file cannot be parsed as a ``.osu`` file.
        """
        with open(path, encoding="utf-8-sig") as file:
            return cls.from_file(file)

    @classmethod
    def from_osz_file(cls, file):
        """Read a beatmap collection from a ``.osz`` file on disk.

        Parameters
        ----------
        file : zipfile.ZipFile
            The zipfile to read from.

        Returns
        -------
        beatmaps : dict[str, Beatmap]
            A mapping from difficulty name to the parsed Beatmap.

        Raises
        ------
        ValueError
            Raised when the file cannot be parsed as a ``.osz`` file.
        """
        return {
            beatmap.version: beatmap
            for beatmap in (
                Beatmap.parse(file.read(name).decode("utf-8-sig"))
                for name in file.namelist()
                if name.endswith(".osu")
            )
        }

    @classmethod
    def from_file(cls, file):
        """Read in a ``Beatmap`` object from an open file object.

        Parameters
        ----------
        file : file-like
            The file object to read from.

        Returns
        -------
        beatmap : Beatmap
            The parsed beatmap object.

        Raises
        ------
        ValueError
            Raised when the file cannot be parsed as a ``.osu`` file.
        """
        return cls.parse(file.read())

    _mapping_groups = frozenset(
        {
            "General",
            "Editor",
            "Metadata",
            "Difficulty",
        }
    )

    def write_path(self, path):
        """Write a ``Beatmap`` object to a file on disk.

        Parameters
        ----------
        path : str or pathlib.Path
            The path to the file to write to.

        Raises
        ------
        ValueError
            Raised when the ``Beatmap`` object is invalid to be
            written to a ``.osu`` file.
        """
        with open(path, mode="w", encoding="utf-8-sig") as file:
            self.write_file(file)

    def write_file(self, file):
        """Write a ``Beatmap`` object to an open file object.

        Parameters
        ----------
        file : file-like
            The file object to write to.

        Raises
        ------
        ValueError
            Raised when the ``Beatmap`` object is invalid to be
            written to a ``.osu`` file.
        """
        file.write(self.pack())

    @classmethod
    def _find_groups(cls, lines):
        """Split the input data into the named groups.

        Parameters
        ----------
        lines : iterator[str]
            The raw lines from the file.

        Returns
        -------
        groups : dict[str, list[str] or dict[str, str]]
            The lines in the section. If the section is a mapping section
            the the value will be a dict from key to value.
        """
        groups = {}

        current_group = None
        group_buffer = []

        def commit_group():
            nonlocal group_buffer

            if current_group is None:
                # we are not building a group, just return
                return

            # we are currently building a group
            if current_group in cls._mapping_groups:
                # build a dict from the ``Key: Value`` line format.
                mapping = {}
                for line in group_buffer:
                    split = line.split(":", 1)
                    try:
                        key, value = split
                    except ValueError:
                        key = split[0]
                        value = ""

                    # throw away whitespace
                    mapping[key.strip()] = value.strip()
                group_buffer = mapping

            groups[current_group] = group_buffer
            group_buffer = []

        for line in lines:
            # some (presmuably manually edited) beatmaps have whitespace at the
            # beginning or end of lines. This can cause logic relying on tokens
            # occurring at specific indices to fail, so we get rid of it.
            line = line.strip()
            if not line or line.startswith("//"):
                # filter out empty lines and comments
                continue

            if line[0] == "[" and line[-1] == "]":
                # we found a section header, commit the current buffered group
                # and start the new group
                commit_group()
                current_group = line[1:-1]
            else:
                group_buffer.append(line)

        # commit the final group
        commit_group()
        return groups

    @classmethod
    def parse(cls, data):
        """Parse a ``Beatmap`` from text in the ``.osu`` format.

        Parameters
        ----------
        data : str
            The data to parse.

        Returns
        -------
        beatmap : Beatmap
            The parsed beatmap object.

        Raises
        ------
        ValueError
            Raised when the data cannot be parsed in the ``.osu`` format.
        """
        data = data.lstrip()
        lines = iter(data.splitlines())
        line = next(lines)
        match = cls._version_regex.match(line)
        if match is None:
            raise ValueError(f"missing osu file format specifier in: {line!r}")

        format_version = int(match.group(1))
        groups = cls._find_groups(lines)

        artist = _get_as_str(groups, "Metadata", "Artist")
        title = _get_as_str(groups, "Metadata", "Title")
        od = _get_as_float(
            groups,
            "Difficulty",
            "OverallDifficulty",
        )

        timing_points = []
        # the parent starts as None because the first timing point should
        # not be inherited
        parent = None
        for raw_timing_point in groups["TimingPoints"]:
            timing_point = TimingPoint.parse(raw_timing_point, parent)
            if timing_point.parent is None:
                # we have a new parent node, pass that along to the new
                # timing points
                parent = timing_point
            timing_points.append(timing_point)

        slider_multiplier = _get_as_float(
            groups,
            "Difficulty",
            "SliderMultiplier",
            default=1.4,  # taken from wiki
        )
        slider_tick_rate = _get_as_float(
            groups,
            "Difficulty",
            "SliderTickRate",
            default=1.0,  # taken from wiki
        )

        return cls(
            format_version=format_version,
            audio_filename=_get_as_str(groups, "General", "AudioFilename"),
            audio_lead_in=timedelta(
                milliseconds=_get_as_int(groups, "General", "AudioLeadIn", 0),
            ),
            preview_time=timedelta(
                milliseconds=_get_as_int(groups, "General", "PreviewTime", -1),
            ),
            countdown=_get_as_bool(groups, "General", "Countdown", False),
            sample_set=_get_as_str(groups, "General", "SampleSet", "Normal"),
            stack_leniency=_get_as_float(
                groups,
                "General",
                "StackLeniency",
                0,
            ),
            mode=GameMode(_get_as_int(groups, "General", "Mode", 0)),
            letterbox_in_breaks=_get_as_bool(
                groups,
                "General",
                "LetterboxInBreaks",
                False,
            ),
            widescreen_storyboard=_get_as_bool(
                groups,
                "General",
                "WidescreenStoryboard",
                False,
            ),
            bookmarks=[
                timedelta(milliseconds=ms)
                for ms in _get_as_int_list(
                    groups,
                    "Editor",
                    "Bookmarks",
                    [],
                )
            ],
            distance_spacing=_get_as_float(
                groups,
                "Editor",
                "DistanceSpacing",
                1,
            ),
            beat_divisor=_get_as_int(groups, "Editor", "BeatDivisor", 4),
            grid_size=_get_as_int(groups, "Editor", "GridSize", 4),
            timeline_zoom=_get_as_float(groups, "Editor", "TimelineZoom", 1.0),
            title=title,
            title_unicode=_get_as_str(
                groups,
                "Metadata",
                "TitleUnicode",
                title,
            ),
            artist=artist,
            artist_unicode=_get_as_str(
                groups,
                "Metadata",
                "ArtistUnicode",
                artist,
            ),
            creator=_get_as_str(groups, "Metadata", "Creator"),
            version=_get_as_str(groups, "Metadata", "Version"),
            source=_get_as_str(groups, "Metadata", "Source", None),
            # space delimited list
            tags=_get_as_str(groups, "Metadata", "Tags", "").split(),
            beatmap_id=_get_as_int(groups, "Metadata", "BeatmapID", None),
            beatmap_set_id=_get_as_int(
                groups,
                "Metadata",
                "BeatmapSetID",
                None,
            ),
            hp_drain_rate=_get_as_float(groups, "Difficulty", "HPDrainRate"),
            circle_size=_get_as_float(groups, "Difficulty", "CircleSize"),
            overall_difficulty=_get_as_float(
                groups,
                "Difficulty",
                "OverallDifficulty",
            ),
            approach_rate=_get_as_float(
                groups,
                "Difficulty",
                "ApproachRate",
                # old maps didn't have an AR so the OD is used as a default
                default=od,
            ),
            slider_multiplier=slider_multiplier,
            slider_tick_rate=slider_tick_rate,
            timing_points=timing_points,
            hit_objects=list(
                map(
                    partial(
                        HitObject.parse,
                        timing_points=timing_points,
                        slider_multiplier=slider_multiplier,
                        slider_tick_rate=slider_tick_rate,
                    ),
                    groups["HitObjects"],
                )
            ),
        )

    def pack(self):
        """The string content in ``.osu`` file of this beatmap.
        Default values assumed by osu! client Beatmap editor are used to
        replace member values which are missing or are of incorrect type.

        Returns
        -------
        packed_str : str
            The packed str of this beatmap

        Raises
        ------
        ValueError
            Raised when essential member values are missing
            or are of incorrect type.
        """

        def pack_field(
            field, field_value, pack_func, default=no_default, skip_empty=False
        ):
            packed_field_str = pack_func(field, field_value, default=default)
            # if ``skip_empty`` is True, empty string will be
            # returned for empty fields
            if skip_empty and packed_field_str == "":
                return ""
            return field + ":" + packed_field_str + "\n"

        # we'll pin ourselves to file format v14 for packing for now. We'll
        # need to update this if we ever update the format in which we output
        # packed beatmaps in.
        packed_str = "osu file format v14\n\n"

        # pack General section
        packed_str += "[General]\n"
        packed_str += pack_field(
            "AudioFilename", self.audio_filename, _pack_str, no_default
        )
        packed_str += pack_field(
            "AudioLeadIn",
            self.audio_lead_in,
            _pack_timedelta,
            timedelta(milliseconds=0),
        )
        packed_str += pack_field(
            "PreviewTime",
            self.preview_time,
            _pack_timedelta,
            timedelta(milliseconds=-1),
        )
        packed_str += pack_field("Countdown", self.countdown, _pack_bool, False)
        packed_str += pack_field("SampleSet", self.sample_set, _pack_str, "None")
        packed_str += pack_field("StackLeniency", self.stack_leniency, _pack_float, 0)
        packed_str += pack_field("Mode", self.mode, _pack_int_enum, GameMode.standard)
        packed_str += pack_field(
            "LetterboxInBreaks", self.letterbox_in_breaks, _pack_bool, False
        )
        packed_str += pack_field(
            "WidescreenStoryboard", self.widescreen_storyboard, _pack_bool, False
        )
        packed_str += "\n"

        # pack Editor section
        packed_str += "[Editor]\n"
        # Bookmarks field actually does not even exist in .osu file
        # if there's no bookmark at all.
        packed_str += pack_field(
            "Bookmarks",
            self.bookmarks,
            partial(_pack_timedelta_list, sep=","),
            [],
            skip_empty=True,
        )
        packed_str += pack_field(
            "DistanceSpacing", self.distance_spacing, _pack_float, 1.0
        )
        packed_str += pack_field("BeatDivisor", self.beat_divisor, _pack_int, 4)
        packed_str += pack_field("GridSize", self.grid_size, _pack_int, 4)
        packed_str += pack_field("TimelineZoom", self.timeline_zoom, _pack_float, 1.0)
        packed_str += "\n"

        # pack Metadata section
        packed_str += "[Metadata]\n"
        # osu! beatmap editor forces mappers to enter Title, Artist,
        # Creator, Version fields when creating a new beatmap from
        # an audio file, so these fields are considered indispensable
        # for a valid Beatmap. When packing a Beatmap, ValueError will
        # be raised if these fields do not have sensible values.
        packed_str += pack_field("Title", self.title, _pack_str, no_default)
        packed_str += pack_field(
            "TitleUnicode", self.title_unicode, _pack_str, self.title
        )
        packed_str += pack_field("Artist", self.artist, _pack_str, no_default)
        packed_str += pack_field(
            "ArtistUnicode", self.artist_unicode, _pack_str, self.artist
        )
        packed_str += pack_field("Creator", self.creator, _pack_str, no_default)
        packed_str += pack_field("Version", self.version, _pack_str, no_default)
        packed_str += pack_field("Source", self.source, _pack_str, "")
        packed_str += pack_field(
            "Tags", self.tags, partial(_pack_str_list, sep=" "), ""
        )
        # old beatmaps did not store beatmap_id or beatmap_set_id.
        if self.beatmap_id is not None:
            packed_str += pack_field(
                "BeatmapID",
                self.beatmap_id,
                _pack_int,
            )

        if self.beatmap_set_id is not None:
            packed_str += pack_field("BeatmapSetID", self.beatmap_set_id, _pack_int)
        packed_str += "\n"

        # pack Difficulty section
        packed_str += "[Difficulty]\n"
        packed_str += pack_field("HPDrainRate", self.hp_drain_rate, _pack_float, 5.0)
        packed_str += pack_field("CircleSize", self.circle_size, _pack_float, 5.0)
        packed_str += pack_field(
            "OverallDifficulty", self.overall_difficulty, _pack_float, 5.0
        )
        packed_str += pack_field("ApproachRate", self.approach_rate, _pack_float, 5.0)
        packed_str += pack_field(
            "SliderMultiplier", self.slider_multiplier, _pack_float, 1.4
        )
        packed_str += pack_field(
            "SliderTickRate", self.slider_tick_rate, _pack_float, 1.0
        )
        packed_str += "\n"

        # pack Events section
        packed_str += "[Events]\n"
        packed_str += (
            "// Background and Video events\n"
            "// Break Periods\n"
            "// Storyboard Layer 0(Background)\n"
            "// Storyboard Layer 1(Fail)\n"
            "// Storyboard Layer 2(Pass)\n"
            "// Storyboard Layer 3(Foreground)\n"
            "// Storyboard Layer 4(Overlay)\n"
            "// Storyboard Sound Samples\n"
        )
        packed_str += "\n"

        # pack TimingPoints section
        packed_str += "[TimingPoints]\n"
        for timing_point in self.timing_points:
            # each timing point occupies a line
            packed_str += timing_point.pack() + "\n"
        packed_str += "\n"

        # pack Colours section
        # packed_str += '[Colours]\n'
        # # TODO
        # packed_str += '\n'

        # pack HitObjects section
        packed_str += "[HitObjects]\n"
        for hit_object in self._hit_objects:
            # each hit object occupies a line
            packed_str += hit_object.pack() + "\n"
        packed_str += "\n"

        return packed_str

    def timing_point_at(self, time):
        """Get the :class:`slider.beatmap.TimingPoint` at the given time.

        Parameters
        ----------
        time : datetime.timedelta
            The time to lookup the :class:`slider.beatmap.TimingPoint` for.

        Returns
        -------
        timing_point : TimingPoint
            The :class:`slider.beatmap.TimingPoint` at the given time.
        """
        for tp in reversed(self.timing_points):
            if tp.offset <= time:
                return tp

        return self.timing_points[0]
