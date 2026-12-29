# Changelog

## 0.3.9

- Fixed subtitles that could end up out of sync when Bazarr adjusted them while Dimmarr was working on the video, and Sonarr or Radarr mistaking an unfinished file for an episode or movie.

## 0.3.8

- Bug fixes and improvements

## 0.3.7

- Undo checks the original subtitle before restoring it, Mass Apply respects your language choices, and Dimmarr leaves edited subtitles alone.

## 0.3.6

- Added: subtitles you download in Plex are dimmed too
- Dimmarr saves them next to the video, the way Bazarr does
- Turn it off under Settings → Connections → Plex

## 0.3.5

- Fixed an issue where subtitles stopped showing in videos with a cover picture
- A video's cover now stays a cover when the video is written again
- Affected videos are repaired automatically after the update

## 0.3.4

- Fixed an issue where some subtitle lines went missing or were merged together
- Happened with subtitle files not laid out the usual way (no blank line between lines, odd timestamps)
- Affected videos are repaired automatically after the update

## 0.3.3

- Fixed an issue where subtitles stopped showing after a few minutes
- Happened in videos that also have a forced subtitle track
- Affected videos are repaired automatically after the update
- Run the repair again any time: System → Tasks → Repair Dimmed Tracks

## 0.3.1

- Added: people you share Plex with can keep the original subtitle (experimental)
- Added: an offer to update dimmed subtitles after you change the Dimming settings
- Changed: the darkest and brightest colors are now gray sliders with a live preview
- Added: a warning when a color is too dark to read
- Fixed an issue where the last lines of a video could get the wrong color without a graphics card

## 0.3.0

- Added: dimming for Blu-ray picture subtitles (PGS) (experimental)
- Off by default: turn it on under Settings → Subtitles

## 0.2.1

- Fixed an issue where some movies came out all dark
- Fixed an issue where a subtitle track could be damaged when a video was rewritten

## 0.2.0

- Added Jellyfin and Emby support
- Added notifications
- Added automatic Intel and AMD graphics support
- Faster measuring without a graphics card
- Movie and episode names in the queue

## 0.1.0

- First release
