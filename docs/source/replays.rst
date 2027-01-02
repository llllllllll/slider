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

Use ``replay.hit_counts`` to inspect individual results such as
``replay.hit_counts.count_miss``. For osu!standard, ``replay.accuracy`` and
``replay.hit_counts.accuracy`` give the same fraction between 0 and 1.
High scores returned by the client also expose ``hit_counts`` and ``accuracy``.

The replay stores the max combo, the mods used, and all
of the user input as a time-series of (cursor location, keyboard state)
pairs.

Slider stores this information in a :class:`slider.replay.Action`. The offset
here is an offset from the previous action, not an absolute offset.
