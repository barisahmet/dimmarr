<p align="center"><img src="dimmarr/web/logo.svg" width="96" alt="Dimmarr"></p>
<h1 align="center">Dimmarr</h1>
<p align="center"><b>Subtitles that dim with the scene.</b></p>

<p align="center"><img src="docs/demo.gif" alt="Subtitles changing color with the scene: gray in a dark hut, white over a sunny city, gray again at night" width="720"></p>

Have bright subtitles ever bothered you in a dark scene?

The room is dark, the movie is dark, your eyes have adjusted, and then a line of pure white text lights up the
bottom of the screen. On an OLED or an HDR TV it's like someone switched on a flashlight. You squint, you look away,
and the next line does it again.

Dimmarr fixes that. It looks at how bright the picture is behind every subtitle line and gives the line a matching
color. In a dark scene the text is a soft gray. In daylight it's white, the way it always was. You still read every
word; it just stops glowing at you.

<p align="center"><img src="docs/before-after.jpg" alt="The same dark scene: a white subtitle on the left, a dimmed gray subtitle on the right" width="900"></p>

It works the way Sonarr and Radarr do. You set it up once and forget about it: every new episode or movie, and
every subtitle Bazarr downloads later, gets dimmed by itself. For the library you already have, there's
**Mass Apply**.

## What you get

- **Any language.** Dimmarr dims whatever language Bazarr or the release brings. If you'd rather, only your own
  languages.
- **Subtitles from anywhere.** Files next to the video, in a `Subs` folder, or wherever Bazarr puts them. Text
  tracks inside the video work too, and so do subtitles you download in Plex.
- **Your player stays in charge.** The result is a normal SRT with a color and bold, nothing else. The font and
  the size still come from Plex, Kodi, or whatever you watch on.
- **Your video is safe.** Out of the box, Dimmarr writes a small subtitle file next to the video and doesn't touch
  the video at all.
- **You choose where it goes.** If you'd rather have it as a track inside the MKV, or straight over the original
  subtitle, that's one setting. Overwriting keeps a backup, and **Undo Dimming** puts everything back.
- **It understands HDR.** Brightness is measured in real light (nits) for SDR, HDR10, HLG and Dolby Vision, so a
  dark HDR scene counts as dark and a bright one as bright.
- **It gets along with Plex, Jellyfin and Emby.** It tells your media server about the change, waits while the
  server is busy, and never touches a file someone is watching. In Plex it also switches your subtitle to the
  dimmed one, and it can keep the people you share with on the original (experimental).
- **It runs on small machines.** No graphics card needed. Work on your existing library runs in the background
  at the lowest priority, so nobody's stream stutters, and a new download always goes first. If there is a
  graphics card, Dimmarr uses it: a two-hour 4K movie is then measured in about a minute (NVIDIA; Intel and AMD
  support is experimental).
- **It tells you when something's wrong.** A message on Discord, ntfy or your own webhook when a file fails or a
  connection breaks.

## A look around

<p align="center"><img src="docs/ui-library.jpg" alt="The Movies page: posters with a bar that shows how much of each movie is dimmed" width="820"></p>

Every file has a preview that draws the brightness of the whole movie, the two levels where dimming starts and
ends, and every subtitle line in the color it gets:

<p align="center"><img src="docs/ui-preview.jpg" alt="The preview of a movie: a brightness curve over time, with the subtitle lines below it in their colors" width="820"></p>

And you choose how dark is dark. The preview at the bottom follows your settings as you change them:

<p align="center"><img src="docs/ui-dimming.jpg" alt="The Dimming settings with a live preview of the colors for six scene brightness levels" width="820"></p>

## Install

Docker Compose is the easy way. Save this as `docker-compose.yml` (it's also in the repo as
[docker-compose.example.yml](docker-compose.example.yml)):

```yaml
services:
  dimmarr:
    image: ghcr.io/barisahmet/dimmarr:latest
    container_name: dimmarr
    environment:
      - PUID=1000              # the user that owns your media files (same as Sonarr/Radarr)
      - PGID=1000
      - TZ=Etc/UTC
    volumes:
      - ./config:/config
      - /path/to/tv:/tv            # use the same paths Sonarr/Radarr/Bazarr use
      - /path/to/movies:/movies
    ports:
      - 7979:7979
    restart: unless-stopped

    # NVIDIA GPU (optional, much faster): needs the NVIDIA Container Toolkit on the host
    # deploy:
    #   resources:
    #     reservations:
    #       devices:
    #         - driver: nvidia
    #           count: all
    #           capabilities: [gpu]

    # Intel / AMD graphics (optional, much faster; experimental)
    # devices:
    #   - /dev/dri:/dev/dri
```

```sh
docker compose up -d
```

Then open `http://<your-server>:7979`.

On **Unraid**, use the template in [templates/dimmarr.xml](templates/dimmarr.xml).

| Variable | What it does |
|---|---|
| `PUID` / `PGID` | The user and group Dimmarr runs as. Use the same as Sonarr and Radarr, so it's allowed to write next to your videos. |
| `TZ` | Your time zone, for the times in logs and history. |
| `UMASK` | Optional. The default is `022`. |

Two things that save trouble later:

- **Use the same paths as your other apps.** If Sonarr sees your series at `/tv`, give Dimmarr `/tv` too. Then
  everything matches by itself. If you can't, every connection has a *Path Mappings* setting for it.
- **There's no password at first.** That's fine at home. If Dimmarr can be reached from outside, turn on the
  login under **Settings → General → Authentication**.

## Setup

It takes about five minutes.

1. **Connect Sonarr and Radarr** (Settings → Connections). Enter the URL and the API key. Dimmarr takes over
   their library folders, and the **Add to Sonarr / Radarr** button makes them tell Dimmarr about new files the
   moment they arrive.
2. **Connect Bazarr.** URL and API key again. From then on, every subtitle Bazarr downloads is dimmed about a
   minute later. You don't have to change anything in Bazarr.
3. **Connect Plex, Jellyfin or Emby** if you use one. Your media server then shows the dimmed subtitle without
   waiting for its next library scan, and Plex switches to it for you. A subtitle you download in Plex itself is
   dimmed too: Dimmarr saves it next to the video, the way Bazarr would.
4. **Choose your languages** (Settings → Subtitles) and where the dimmed subtitle should go.
5. **Run Mass Apply** once, for everything you already have.

You don't need any of the connections. Without them, add your folders under **Settings → Media Management** and
Dimmarr checks them on a schedule.

Every setting has a line that says what it's for. The **?** next to it tells you the rest.

## How it works

1. Dimmarr goes through the video once and notes how bright the picture is. With a graphics card it looks at
   four frames of every second. Without one it looks at the key frames, the full pictures a video stores every
   few seconds, and then more closely only where a subtitle line sits at a jump between dark and bright. This
   is the slow part, and it only happens once per video; the result is a few kilobytes in `config/luma`, and it
   stays with the video when Sonarr or Radarr rename it.
2. For each subtitle line, it takes the brightness of the scene while that line is on screen, in nits.
3. A scene at **0.15 nits** or darker gets the darkest color (`#484848`). A scene at **8 nits** or brighter gets
   white. In between, the color follows the way eyes see brightness. Lines right after each other can't jump
   too far apart, so the text never flickers on fast cuts.
4. It writes the result where you asked:

| Output | What happens | Good for |
|---|---|---|
| **External file** (the default) | `Movie.en.dimmed.srt` next to the video. The video isn't touched. | Almost everyone. Nothing is rewritten, so it's quick and Plex has nothing to analyse again |
| **Overwrite original** | The dimmed subtitle replaces the original, and the original goes to `config/backups`. | Having just one subtitle per language in your player |
| **Embedded track** | A new track inside the MKV, called *Dimmed*, next to the original. The video file is written again. | Keeping everything in one file |

New downloads and Mass Apply each have their own setting, and you can choose again for every run.
Mass Apply checks each language separately. **Older settings** updates only existing dimmed subtitles.
If the selection changes before you confirm, check the new preview. Older queued jobs whose original filter
cannot be recovered appear as **Needs review**. Remove those entries and run Mass Apply again.

All of these numbers and colors are settings. The Dimming page shows a live preview while you change them, and
every file has a **Preview** button that draws the brightness of the whole movie with the color of each line.

Changed your mind? **Undo Dimming** (on a movie or series page, or in Mass Apply) removes what Dimmarr added and
puts overwritten originals back. Automatic jobs leave that language alone until its source changes.
If an original is missing or damaged, or you edited a dimmed subtitle, Dimmarr leaves the affected file
alone and reports the problem. Keep your own backup of the library.

## Questions

**Does Dimmarr change my video files?**
Not unless you ask it to. The default is a separate subtitle file. If you choose *Embedded track*, Dimmarr adds a
subtitle track and nothing else: picture and sound are copied bit for bit, never re-encoded. Before the new file
takes the place of the old one, Dimmarr checks that every video and audio stream is still there, that the length
and size are right and that Dolby Vision is intact. If anything looks off, the original stays.

**Which players show the colors?**
Any player that respects colors in SRT subtitles. Plex, Kodi, VLC and mpv do. If yours ignores them, switch the
format to ASS in Settings → Subtitles.

**Do I need a graphics card?**
No. Without one, Dimmarr works from a video's key frames and takes a closer look only where it matters. On a
desktop-class processor that's about seven minutes for a two-hour 4K movie and much less for 1080p; a small NAS
needs longer. It runs at low priority, on half of your cores at most. If a first run over a big library takes
too long, choose *Quick* under Settings → Processing: key frames only, three times faster, and a few lines in a
hundred end up a shade off.

With a graphics card (NVIDIA, or Intel/AMD through VAAPI) Dimmarr reads every frame and still needs only about a
minute for a 4K movie. It picks the card up by itself once the container can see it. Intel and AMD support is
experimental: it hasn't been tried on real hardware yet, and Dimmarr checks the card's results against the
processor's before it trusts them.

**What about PGS or VobSub subtitles?**
Those are pictures of text, not text. For PGS, the kind on Blu-ray discs, Dimmarr can darken the colors every
picture is drawn with, by the same amount it would dim a line of text. This is experimental: it hasn't been
tried on many players yet, so try one film first. It's off by default (Settings → Subtitles
→ Dim Picture Subtitles), it only happens for a language that has no text subtitle, and the result is always a
track inside the MKV, because media servers don't read picture subtitles from a separate file. VobSub, the DVD
kind, is skipped.

**The subtitle timing is a little off. Does that matter?**
The colors follow the timing in the subtitle file. If Bazarr syncs subtitles for you, Dimmarr always works on
the synced file, and if you sync one again later, it's colored again. An offset you set in your player only moves
the text on screen; Dimmarr can't see it. Within a scene that changes nothing. Only a line right at a cut
between a dark and a bright shot can end up with the color of the other shot.

**What happens when Sonarr upgrades or deletes a file?**
An upgraded video is measured and dimmed again. Backups follow renames, and when a video is deleted, its backup
goes too.

**Does it work with Jellyfin or Emby?**
Yes. Connect them like Plex and Dimmarr tells them about changed files, waits while they're busy and leaves
files alone that are being played. Switching your subtitle choice to the dimmed one is the only part that is
Plex-only; Jellyfin and Emby pick subtitles by your language settings.

**MP4, AVI and friends?**
They work, with an external file. Only MKV can take a new track inside the video.

## Updating and backing up

```sh
docker compose pull && docker compose up -d
```

Dimmarr tells you under **System → Updates** when there's a new version; it never updates by itself.
Everything it knows is in the `config` folder. **System → Backup** downloads the important part as a ZIP:
settings, database, and the originals of subtitles you overwrote. Dimmarr checks the archive against a file
manifest before sending it. To restore, stop Dimmarr and extract the archive into an empty config folder
at the same path. Keep the old config folder until you have checked the restored library.

## API

Everything the web UI does goes through `/api/v1`. Send your API key (Settings → General) in the `X-Api-Key`
header.

| Endpoint | |
|---|---|
| `POST /api/v1/command` | `{"name": "process", "paths": [...], "output": "external"}`<br>`{"name": "massapply", "languages": ["en"], "mode": "missing", "output": "overwrite"}`<br>`{"name": "undo", "paths": [...]}`<br>`{"name": "scan"}` |
| `GET /api/v1/queue` · `history` | What's waiting and what was done |
| `GET /api/v1/system/status` · `system/health` · `system/logs?level=warning` | How Dimmarr is doing |
| `POST /api/v1/webhook/sonarr` · `radarr` | Where Sonarr and Radarr report new files (`?apikey=`) |
| `POST /api/v1/webhook/bazarr` | `video=<path>` dims one video now, for Bazarr's custom post-processing |

For a batch, send `masspreview` with the same options as `massapply`. Include the returned `previewToken`
when you queue the batch. A changed selection returns HTTP 409 so you can preview it again.

## Development

```sh
python3 -m dimmarr --config ./config          # needs Python 3.10+, ffmpeg and ffprobe
python3 -m unittest tests/test_unit.py tests/test_e2e.py
docker build -t dimmarr .
```

There's nothing to install besides Python and ffmpeg, and the UI is plain JavaScript without a build step.
[CONTRIBUTING.md](CONTRIBUTING.md) shows you around the code.

## Built with AI

Dimmarr's code was written with an AI coding assistant (Claude, by Anthropic). I decided what it should do and
how it should behave, and I run it on my own library of several thousand movies and episodes. Everything that
touches your files is covered by automated tests, including runs on real HDR10 and Dolby Vision clips.

If that makes you cautious, that's fair. The default output never touches a video, and **Undo Dimming** removes
everything Dimmarr added.

## Credits

The demo and the two preview pictures on the Dimming settings page use [Sintel](https://durian.blender.org/),
© copyright Blender Foundation | durian.blender.org, licensed under
[CC BY 3.0](https://creativecommons.org/licenses/by/3.0/), with the English subtitles from the official
release. The screenshots show a demo library named after the Blender open movies; the one real
poster and the preview are from [Tears of Steel](https://mango.blender.org/), © Blender Foundation |
mango.blender.org, also CC BY 3.0. The clips are shortened and have subtitles drawn on them. The subtitle colors and brightness values you
see are Dimmarr's real output with the default settings.

## License

[GPL-3.0](LICENSE)
