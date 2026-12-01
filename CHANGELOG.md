# Changelog

## 0.1.0

The first release.

- Dims subtitles by scene brightness, in any language, for SDR, HDR10, HLG and Dolby Vision (profiles 5, 7 and 8).
- Three places for the result: an embedded track in the MKV, an external file, or over the original (with a
  backup and Undo Dimming). New downloads and Mass Apply each have their own default, and you can choose per run.
- SRT (your player keeps its font and size), ASS or WebVTT.
- Connects to Sonarr and Radarr (library, posters, webhooks), Bazarr (new subtitles, subtitle folder) and Plex
  (refresh, subtitle selection, waiting while Plex is busy or playing).
- Mass Apply for an existing library, with a queue you can pause, a history with timings, and logs.
- Measures brightness on NVIDIA and VAAPI hardware or on the CPU, several parts of a video at once.
- Optional login, API key, backup download, update check.
