Replays
=======

Osu! saves player replays in the osu!/data/r directory as ``.osr`` files. We can use
slider to read and process these binary files. Slider represents an osu! replay
with the :class:`~slider.replay.Replay` object. This object stores metadata
about the play like the user who was playing, when the replay was recorded, and
the hit counts. The replay also stores a time-series of all of the events the
user performed during the session.

Reading a :class:`~slider.replay.Replay`
----------------------------------------

You can read a replay directly from its file::

    from slider import Replay

    replay = Replay.from_path("example.osr")

By default, ``replay.beatmap`` is ``None``. You can still inspect the score,
hit counts, mods, and actions. To use ``replay.hits``, load the beatmap by
passing either a :class:`~slider.library.Library` or a :class:`~slider.client.Client`::

    replay = Replay.from_path("example.osr", library=library)
    replay = Replay.from_path("example.osr", client=client, save=True)

Both options look up the beatmap by the MD5 hash stored in the replay.
If the beatmap is missing locally, a library raises ``KeyError``. A client
can download it and save it to disk when ``save=True``.

Replay Data
-----------

The replay stores the user's hit counts (``count_300``, ``count_100``,
``count_50``, and ``count_miss``) along with the max combo. The replay also
tells us which mods were used when playing the song. The replay also stores all
of the user input as a time-series of (cursor location, keyboard state)
pairs.

Slider stores this information in a :class:`slider.replay.Action`. The offset
here is an offset from the previous action, not an absolute offset.
