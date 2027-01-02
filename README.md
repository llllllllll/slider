# slider

Utilities for working with [osu!](https://osu.ppy.sh/) files and data.

[Read the docs!](https://llllllllll.github.io/slider)

## Included Tools

### Beatmap Parser

Slider includes an osu! beatmap parser for programmatic access and manipulation of
`.osu` and `.osz` files.

### Replay Parser

Slider includes an osu! replay parser for reading metadata, 300/100/50/miss
counts, and input stream data out of `.osr` files.

### Osu! API

Slider includes a Python interface to the osu! web API for requesting
information about users or beatmaps.

## Dependencies

Slider currently requires Python 3.6+.

Slider also requires NumPy, SciPy, and Requests. See `setup.py` for the full
list of dependencies.

## Project Guidelines

Slider aims to support both osu!(lazer) and osu!(stable) file formats,
including legacy behavior.

Slider aims to match the official osu! implementation. When the two disagree,
matching osu! takes precedence over preserving Slider's existing behavior.

When adding or changing a value or calculation, cite the relevant section of
the [osu! wiki](https://osu.ppy.sh/wiki/en/). For details the wiki omits,
cite the [official osu! source code](https://github.com/ppy/osu).

## Thanks

I would like to thank [peppy](https://github.com/peppy) for creating osu! and
providing resources for writing these tools.
