# Contributing

Thanks for wanting to help. Dimmarr is small on purpose: Python's standard library, ffmpeg, and a web UI in plain
JavaScript with no build step. You can read all of it in an afternoon.

## Run it

```sh
python3 -m dimmarr --config ./config     # needs Python 3.10+ and ffmpeg/ffprobe on your PATH
```

Open http://localhost:7979 and add a library folder under Settings → Media Management. Use a folder with a few
copies of videos you don't mind changing.

## Find your way around

| File | What lives there |
|---|---|
| `dimmarr/engine.py` | The actual work: finding subtitles, measuring brightness, coloring lines, writing the result safely |
| `dimmarr/app.py` | The service around it: queue and workers, library scan, Mass Apply, connections, housekeeping |
| `dimmarr/integrations.py` | Talking to Sonarr, Radarr, Bazarr and Plex |
| `dimmarr/web.py` | The HTTP server and the API |
| `dimmarr/config.py`, `dimmarr/docs.py` | Every setting, and the text that explains it |
| `dimmarr/db.py` | The SQLite database |
| `dimmarr/web/` | The UI |

A new setting needs one line in `config.py` and its explanation in `docs.py`; the Settings page draws itself from
those.

## Test it

```sh
python3 -m unittest tests/test_unit.py tests/test_e2e.py
```

The end-to-end tests make tiny videos with ffmpeg and run the real thing on them, so they need ffmpeg too. They
take about ten seconds. `tests/test_real.py` runs on real clips (HDR10, Dolby Vision and friends) if you point
`DIMMARR_REAL_FIXTURES` at a folder of them.

Two rules matter more than any style guide:

1. **Never put someone's library at risk.** A library file is only replaced by a finished, checked file, in one
   step, and only if it is still the file Dimmarr read. If a change touches that path, add a test that tries to
   break it.
2. **Say it plainly.** Text in the UI is for people who have never heard of a remux. If a setting needs a
   paragraph to explain, that's fine; put it in the `?`.

## Send it

Open a pull request against `main`. Say what the change is for and how you tried it. If it changes what users see,
add a line to `CHANGELOG.md`.
