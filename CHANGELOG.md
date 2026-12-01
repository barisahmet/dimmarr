# Changelog

## 0.3.0

- **Picture subtitles (PGS) can be dimmed.** The subtitles of Blu-ray discs are images, so there is no text to
  recolor; Dimmarr darkens the colors each picture is drawn with instead, by the amount a line of text would be
  dimmed. Off by default (Settings → Subtitles → Dim Picture Subtitles). Only for languages without a text
  subtitle, only in MKV files, and always as a track inside the video. This is new: it was tried on subtitles
  of real discs and looked at through ffmpeg's decoder, not yet on many players. If it looks wrong on yours,
  Undo Dimming takes the track out again, and an issue with the player's name helps.

## 0.2.1

Fixes for wrong results; worth updating for.

- **A film could come out dimmed to the darkest color from start to end.** When the picture format changes in
  the middle of a video (often for the last seconds: another size or color description), the brightness
  measurement lost everything before the change. Hardware decoding then reported nothing and the slow software
  measurement took over, so such a film also took many times longer. Measurements now survive the change, and a
  measurement that covers only a fraction of the video is refused instead of used. A stored measurement of the
  broken kind is noticed and redone the next time the file is processed: use **Process** on a film that came
  out all dark.
- **Rewriting an MKV could damage the timing of other subtitle tracks in it.** A few videos made from discs hold
  some picture subtitles (PGS) ahead of their time. When Dimmarr wrote such a video again (embedded track,
  replacing a track inside the video, or undoing those), ffmpeg moved the lines that follow an early one, and
  they flashed by or disappeared. Text subtitles and the dimmed track were not affected. Dimmarr now notices
  when ffmpeg cannot copy a subtitle track exactly, leaves that video as it is and writes the dimmed subtitle
  as a file next to it instead. Tracks that were damaged before this version cannot be repaired from the file;
  get the video again if you need them.
- In an MKV whose picture does not start at time zero, an added subtitle track was late by that offset and the
  lines were colored for the scene that much earlier (usually a fraction of a second). Times are now kept as
  they are everywhere.

## 0.2.0

- **Jellyfin and Emby** connections: they are told about changed files, bulk work waits while they are busy, and
  a file that is being played is left alone.
- **Plex:** the dimmed subtitle can also be selected for the people you share your server with (off by default;
  only where someone had a subtitle in that language selected).
- **Notifications** on Discord, ntfy or a JSON webhook when a file fails, a connection breaks or a new version is
  out.
- **Intel and AMD graphics are used automatically** (VAAPI). The first time a hardware decoder meets a new kind of
  video, a few seconds are measured with it and in software, and it is only trusted if the results agree.
- **Balanced measuring** for machines without a graphics card: key frames first, then a closer look only where a
  subtitle line sits at a jump in brightness. It is the new automatic choice there; Quick and Thorough can be
  chosen under Settings → Processing.
- A video that Sonarr or Radarr rename keeps its brightness measurement instead of being measured again.
- New downloads are no longer held back for ten minutes when Sonarr, Radarr or Bazarr announce them, and bulk work
  starts no new file while a download is being dimmed.
- Queue and history show the name of the movie or the series with season, episode and episode title; the file
  name is an optional column.
- Timing Tolerance (Settings → Dimming) for subtitles that are a little early or late.
- Old subtitle files that are not UTF-8 are read with the encoding that fits their language.
- The web UI is up right away after a start, also with a big library; the backup download no longer builds the
  ZIP in memory; the login cookie is marked Secure behind an https proxy.
- Defaults for a fresh install: an external file for new downloads too, a library scan every six hours.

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
