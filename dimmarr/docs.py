"""What every setting means, in plain words.

key -> (short, details): the short line sits under the field, the details open with the "?" next to it.
Fields of a connection use "<kind>.<key>", or "*.<key>" when the text is the same for all four."""

DOCS = {
    # ---------------------------------------------------------------- media management
    "rootFolders": ("The folders your series and movies are in.",
        "Dimmarr only looks at, and only changes, files inside these folders.\n\n"
        "• Add opens a folder browser. It shows the folders the way Dimmarr sees them, which inside Docker means "
        "the right-hand side of your volume lines.\n"
        "• When you connect Sonarr or Radarr, their root folders are added for you.\n"
        "• Series or Movies only decides which page the folder shows up on.\n\n"
        "Dimmarr handles MKV, MP4, M4V, AVI, MOV, TS/M2TS, WMV, WebM and MPEG files. Only MKV can take a new "
        "subtitle track inside the video; the others always get an external file."),
    "subtitleFolders": ("Other places your subtitle files may be in.",
        "Dimmarr always looks next to the video. It also looks in these folders:\n\n"
        "• A name like Subs means a folder with that name inside the video's folder.\n"
        "• A full path like /data/subtitles means that one folder.\n\n"
        "If Bazarr is connected you don't have to do anything: Dimmarr reads where Bazarr saves subtitles and shows "
        "it here with a lock. To change it, change it in Bazarr."),
    "scanInterval": ("How often Dimmarr looks through your library.",
        "A scan lists your videos and the subtitle languages each one has. It notices deleted files and new "
        "subtitles that nobody told Dimmarr about. It also checks for missing or edited dimmed files. "
        "Scanning can wake up sleeping disks.\n\n"
        "With Sonarr, Radarr and Bazarr connected you rarely need it, because they tell Dimmarr about new files. "
        "Without them, a shorter interval means new subtitles are noticed sooner.\n\n"
        "0 turns the schedule off. You can always start a scan yourself with Scan Library."),
    "autoProcessNew": ("Dim subtitles that show up later, even without Bazarr.",
        "If a scan finds a subtitle that appeared after you installed Dimmarr, for example one you copied in by "
        "hand, it is dimmed automatically. After Undo, that language stays unchanged until its source changes.\n\n"
        "Subtitles that were already in your library before Dimmarr are left alone. Use Mass Apply for those."),
    "settleSeconds": ("Leave a file alone for a while after it changes.",
        "A file that changed a moment ago is probably still being copied. Dimmarr waits this long and then looks "
        "again, so it never reads half a file."),

    # ---------------------------------------------------------------- subtitles
    "preferredLanguages": ("The languages you watch with, most important first.",
        "Dimmarr uses this list in a few places:\n\n"
        "• 'Only my preferred languages' below.\n"
        "• Which dimmed track becomes the default one.\n"
        "• Which dimmed subtitle gets selected in Plex if you hadn't picked one.\n"
        "• Which languages are already ticked in Mass Apply and Process.\n\n"
        "Drag the languages to change their order."),
    "languageMode": ("Dim every language, or only yours.",
        "All languages: every subtitle that is downloaded or found gets dimmed.\n\n"
        "Only my preferred languages: other languages are left as they are. You can still dim any language by "
        "hand with Process or Mass Apply."),
    "sources": ("What to do when a language has a file and a track.",
        "A language can have two originals: a subtitle file (what Bazarr downloads) and a text track inside the "
        "video (what the release came with). This setting picks the one Dimmarr dims.\n\n"
        "Subtitle files are usually the better choice, because that's the one you or Bazarr picked on purpose.\n\n"
        "Picture subtitles (PGS) are only used when a language has no text subtitle at all, and only if you "
        "turn on Dim Picture Subtitles."),
    "skipForced": ("Don't touch forced subtitles.",
        "Forced subtitles only translate signs and the odd foreign sentence. They are short and rarely worth "
        "dimming."),
    "preferNonHI": ("With a regular and an SDH subtitle, dim the regular one.",
        "SDH (also called HI or CC) subtitles describe sounds for viewers who can't hear them. If a language has "
        "both kinds, Dimmarr takes the regular one. Turn this off to take whichever comes first."),
    "includeUndetermined": ("Also dim tracks that don't say what language they are.",
        "Some tracks inside a video have no language set (shown as 'und'). Dimmarr skips them because it can't "
        "tell what they are. Turn this on to dim them anyway."),
    "pictureSubtitles": ("New: try it on one film and check it on your player first.",
        "EXPERIMENTAL. This is new. It was tried on the subtitles of real discs and looked at through ffmpeg's "
        "decoder, but not yet on many players. Try it on one film and look at the result on your own player "
        "before you use it on a library; Undo Dimming takes the track out again.\n\n"
        "Discs carry their subtitles as pictures (PGS), not as text. There is no text to recolor, but every "
        "picture is drawn with a handful of colors, and Dimmarr can darken those by the same amount it would dim "
        "a line of text.\n\n"
        "• Only for a language that has no text subtitle. Text is always the better original.\n"
        "• Only in MKV files, and the dimmed copy always becomes a track inside the video: next to the original, "
        "or in its place if you chose Overwrite together with 'Replace the track inside the video'. Media servers "
        "don't read picture subtitles from a separate file, so the External file output doesn't apply here. The "
        "video file is written again (picture and sound are copied as they are).\n"
        "• One picture gets one brightness, like one line of text.\n\n"
        "DVD subtitles (VobSub) can't be dimmed."),
    "outputMode": ("Where the dimmed subtitle goes for new downloads.",
        "This is used for everything that arrives by itself (Sonarr, Radarr, Bazarr, the library scan) and is the "
        "choice the Process button starts with.\n\n"
        "• Embedded track: the dimmed subtitle becomes an extra track inside the MKV, next to the original. It "
        "travels with the file. The video file is written again (picture and sound are copied as they are, "
        "nothing is re-encoded), so Plex analyses the file again and your backups see a changed file.\n\n"
        "• External file: a file next to the video, for example Movie.en.dimmed.srt. The video isn't touched. "
        "Your player lists two subtitles for that language, the original and the dimmed one.\n\n"
        "• Overwrite original: the dimmed subtitle replaces the original, so your player shows just one. "
        "Undo Dimming checks the backup before restoring the original. If the backup is missing or damaged, "
        "Dimmarr keeps the current subtitle.\n\n"
        "A subtitle that is already dimmed is always updated where it is. Changing this setting never leaves you "
        "with two dimmed copies."),
    "massOutputMode": ("Where the dimmed subtitle goes for Mass Apply.",
        "This is only the choice Mass Apply starts with. You can pick another one for each run.\n\n"
        "For a library you already have, External file or Overwrite is the gentle choice. Thousands of videos "
        "stay untouched, Plex doesn't analyse every one of them again, and your backups don't grow."),
    "outputFormat": ("The kind of subtitle Dimmarr writes.",
        "• SRT: Dimmarr only sets the color and bold. Size, font and position stay the way your player shows "
        "subtitles. Works everywhere.\n\n"
        "• ASS: Dimmarr sets the font, size, outline and shadow too (the settings appear on the Dimming page).\n\n"
        "• WebVTT: for players that prefer it. Only for external files; an embedded track is written as "
        "SRT.\n\n"
        "Overwrite always keeps the format the original had."),
    "trackTitle": ("The name of the dimmed track in your player.",
        "Players show it next to the language, like 'English (Dimmed)'. Write {language} where the language name "
        "should go, for example '{language} Dimmed'.\n\n"
        "This is for embedded tracks. If you change the title later, add the old one to Old Track Titles "
        "so Dimmarr replaces those tracks instead of adding new ones."),
    "externalSuffix": ("The word that marks Dimmarr's files.",
        "External files are named video.language.tag.srt, for example Movie.en.dimmed.srt. The tag is how Dimmarr "
        "tells its own files from the originals. Players still read the language from the name.\n\n"
        "Use 2 to 20 lowercase letters or digits. It can't be a language code or a word like forced or sdh."),
    "defaultTrack": ("Which track inside the video plays by default.",
        "• The dimmed version of the current default: if the default subtitle was dimmed, the dimmed track becomes "
        "the default.\n"
        "• The dimmed track in my first preferred language.\n"
        "• Don't change.\n\n"
        "Only tracks inside the video have this mark; external files don't. Plex stops following it once "
        "someone has picked a subtitle, which is why Dimmarr can also select the subtitle in Plex for you "
        "(Connections → Plex)."),
    "originalHandling": ("Where the original track goes when a dimmed one is added.",
        "This is for the Embedded track output, when the original is also a track inside the video.\n\n"
        "• Keep it inside the video: the file has both tracks, the original and the dimmed one.\n"
        "• Move it to a file next to the video: the video keeps only the dimmed track, so your player doesn't "
        "list two tracks that look the same. The original isn't lost; it becomes a normal subtitle file."),
    "overwriteEmbedded": ("What Overwrite does when the original is inside the video.",
        "Overwriting a subtitle file is simple: the file is replaced. An original inside the video is different, "
        "because replacing it means writing the whole video file again.\n\n"
        "• Write an external file: the video isn't touched. You get a dimmed file next to it.\n"
        "• Replace the track inside the video: the dimmed track takes the place of the original, which goes to "
        "the backups. The video file is written again, so Plex analyses it again.\n\n"
        "MP4 and other videos that aren't MKV always get an external file."),
    "legacyTitles": ("Track titles from before that count as dimmed.",
        "Tracks inside a video with one of these titles are treated as Dimmarr's own, so they are replaced when "
        "the file is dimmed again. Add titles you used before, or the one another tool gave its tracks."),
    "minCues": ("Skip subtitles with fewer lines than this.",
        "A subtitle with only a handful of lines is nearly always a forced subtitle or a broken download."),
    "encodings": ("How to read subtitle files that aren't UTF-8.",
        "You normally don't need to touch this. Older subtitle files use an encoding that depends on the "
        "language, and Dimmarr picks it from the subtitle's language by itself: cp1251 for Russian, cp1254 for "
        "Turkish, cp1256 for Arabic and so on.\n\n"
        "If a subtitle still comes out with wrong letters, add its encoding here. These are tried first, in "
        "order. What Dimmarr writes is always UTF-8."),

    # ---------------------------------------------------------------- dimming
    "darkNits": ("Scenes this dark or darker get the darkest color.",
        "Dimmarr measures how much light the picture gives off while a line is on screen, in nits. A night scene "
        "is usually under 0.5 nits and a daylight scene well over 10.\n\n"
        "Raise this if dark scenes still feel too bright. It works the same for SDR, HDR10, HLG and Dolby Vision."),
    "brightNits": ("Scenes this bright or brighter get the brightest color.",
        "Between Dark Scene and Bright Scene the color changes gradually. Lower this if subtitles in normal "
        "scenes look too gray."),
    "darkColor": ("The gray a line gets in the darkest scenes.",
        "Pick a gray you can still read comfortably on your screen. Darker is easier on the eyes in a dark room "
        "and harder to read. The preview below shows the whole range.\n\n"
        "It is always a gray: dimming changes how bright a line is, not its color."),
    "brightColor": ("The gray, or white, a line gets in bright scenes.",
        "With white, bright scenes look exactly as they did before Dimmarr. Like the darkest color it is always "
        "a gray: dimming changes how bright a line is, not its color."),
    "curve": ("How the color goes from darkest to brightest.",
        "• Logarithmic follows the way eyes see brightness. This is the one to use.\n"
        "• Linear spreads the colors evenly in nits, which leaves most lines either dark or bright.\n"
        "• Gamma is Logarithmic with a bend you set yourself."),
    "gamma": ("The bend of the Gamma curve.",
        "Above 1, lines stay dark for longer as the scene gets brighter. Below 1, they brighten sooner."),
    "bold": ("Make dimmed lines bold.",
        "Thicker letters are easier to read when they are darker. The size and font still come from your player."),
    "keepItalics": ("Keep italic text italic.",
        "Songs and off-screen voices are often in italics. Turn this off if you'd rather have none."),
    "stripColors": ("Remove colors the original subtitle already has.",
        "Some subtitles color their own lines, and that color would win over Dimmarr's. Everything else, such as "
        "italics or the position of a line, stays."),
    "smoothStep": ("How much two lines right after each other may differ.",
        "When the picture cuts quickly between dark and bright, lines that follow each other closely would jump "
        "between gray and white. This limits the jump (on a scale from 0 to 255). 0 means no limit."),
    "smoothGap": ("How close two lines must be for the Flicker Limit.",
        "Lines with less than this many seconds between them count as right after each other."),
    "timingTolerance": ("For subtitles that are a little early or late.",
        "A subtitle that isn't perfectly in sync can reach into the next shot. If that shot is much brighter, a "
        "line dimmed for the dark shot is hard to read there.\n\n"
        "With a tolerance, Dimmarr also looks this many seconds before and after each line and, if the scene "
        "there is brighter, uses the brighter color. 0 turns this off. Half a second is a good value if your "
        "subtitles are often slightly off."),
    "assFont": ("Font for ASS subtitles.", "Your player needs to have this font. If it doesn't, it uses its own."),
    "assSize": ("Text size for ASS subtitles.", "Measured for a 1080p picture; players scale it for other sizes."),
    "assOutline": ("Thickness of the black edge around the letters.", "In pixels on a 1080p picture. 0 means no edge."),
    "assShadow": ("How far the shadow sits from the letters.", "In pixels on a 1080p picture. 0 means no shadow."),
    "assMarginV": ("Space between the subtitle and the bottom of the picture.", "In pixels on a 1080p picture."),

    # ---------------------------------------------------------------- processing
    "gpu": ("What reads the video to measure its brightness.",
        "To know how bright each scene is, Dimmarr has to play through the whole video once, very fast. A "
        "graphics card does that many times faster than the processor.\n\n"
        "• Automatic: an NVIDIA card if Dimmarr can see one, else Intel or AMD graphics, else the processor.\n"
        "• NVIDIA: the card has to be passed to the container (see the README).\n"
        "• VAAPI: Intel and AMD graphics; /dev/dri has to be passed to the container.\n"
        "• CPU only: works everywhere, slowest.\n\n"
        "If the graphics card can't read a certain video, Dimmarr uses the processor for that one. The first "
        "time it meets a new kind of video, it also measures a few seconds both ways and only trusts the "
        "graphics card if the results agree.\n\n"
        "EXPERIMENTAL: Intel and AMD graphics (VAAPI). They have not been tried on real hardware yet; the check "
        "above is the safety net. If measuring fails or subtitles come out oddly bright or dark, choose CPU only "
        "and please open an issue."),
    "vaapiDevice": ("The graphics device VAAPI uses.", "This is almost always /dev/dri/renderD128."),
    "decoders": ("With a graphics card: parts of a video measured at once.",
        "A long video is split into this many parts, and the parts are measured side by side. Many graphics cards "
        "can read several videos at once, and then measuring gets almost that many times faster. If yours can't, "
        "a higher number doesn't help, but it doesn't hurt either.\n\n"
        "Each part needs some memory on the graphics card, about half a gigabyte for a 4K video. Lower this if "
        "Plex transcodes on the same card run short. 1 measures the video in one piece.\n\n"
        "Without a graphics card this isn't used: the processor measures one piece at a time."),
    "measureMode": ("How carefully the brightness is measured.",
        "• Thorough: Dimmarr looks at four frames of every second. This is exact, and fast with a graphics card. "
        "On a processor alone, a 4K movie can take half an hour or much longer.\n\n"
        "• Quick: Dimmarr only looks at the key frames, the full pictures a video stores every few seconds. That "
        "is around ten times less work. Most lines get the right color; a line at a jump between a dark and a "
        "bright scene can be off.\n\n"
        "• Balanced: like Quick, and then a closer look at just the places where a subtitle line sits at such a "
        "jump. Nearly as exact as Thorough for a fraction of the work.\n\n"
        "• Automatic: Thorough with a graphics card, Balanced without one.\n\n"
        "If you switch between Thorough and the others, videos are measured again the next time they are "
        "dimmed."),
    "workers": ("How many files bulk work handles at the same time.",
        "Bulk work is Mass Apply and what a library scan finds. New downloads never wait behind it: they have a "
        "worker of their own, and bulk work doesn't start its next file until the download is done.\n\n"
        "More workers finish sooner and load the server, the disks and Plex more. Takes effect after a restart."),
    "lowPriority": ("Let everything else on the server go first.",
        "Bulk work only uses the processor and the disks when nothing else wants them, so a Plex stream is never "
        "slowed down. New downloads run at normal speed."),
    "waitForPlex": ("Give Plex, Jellyfin or Emby time to analyse a file.",
        "When a video file is written again, your media server analyses it again: loudness, intro and credits, "
        "thumbnails. That is heavy work. Bulk work waits until the server is done before it starts the next "
        "file. This needs the Plex, Jellyfin or Emby connection.\n\n"
        "Files that weren't rewritten (an external file, or an overwritten subtitle file) don't need the wait."),
    "waitMax": ("Stop waiting after this long.", "Bulk work carries on even if the media server is still busy."),
    "activeHours": ("Do bulk work only during certain hours.",
        "For example at night. A file that is being worked on when the time is up is finished first. New "
        "downloads are always handled right away."),
    "activeFrom": ("Bulk work starts at this time.", "In 24-hour time. A range over midnight, like 23:00 to 07:00, works."),
    "activeTo": ("Bulk work stops at this time.", "In 24-hour time."),
    "pauseWhilePlaying": ("Stop bulk work while someone is watching.",
        "Keeps the server quiet during a movie. Whatever you choose here, Dimmarr never changes a file that is "
        "being played; it tries again later. Both need the Plex, Jellyfin or Emby connection, which tells "
        "Dimmarr what is playing."),
    "order": ("Which files bulk work starts with.", "Newest first is handy: the things you just added are done first."),
    "sampleFps": ("How many frames per second are measured.",
        "4 is plenty, because a subtitle line stays on screen for seconds. More is slower and rarely changes a "
        "color."),
    "sampleWidth": ("How small frames are made before measuring.",
        "Brightness doesn't need detail, so frames are shrunk first. 480 is plenty; smaller is a little faster."),

    # ---------------------------------------------------------------- general
    "bindAddress": ("The network address Dimmarr listens on.",
        "* means every address of this machine. Takes effect after a restart."),
    "port": ("The port of this web page.",
        "Takes effect after a restart. If your Docker setup has a ports line, change that line instead."),
    "urlBase": ("For a reverse proxy that serves Dimmarr under a path.",
        "For example /dimmarr if you open Dimmarr at https://example.com/dimmarr. Takes effect after a restart."),
    "authMethod": ("Ask for a username and password.",
        "None: anyone who can reach this address can use Dimmarr. That is fine at home, and not fine if the "
        "address can be reached from the internet.\n\n"
        "Login page: you sign in with the username and password below."),
    "authRequired": ("Who has to sign in.",
        "For everyone: always ask.\n"
        "Not for devices on my home network: only ask visitors from outside, and anyone who opens Dimmarr under a "
        "public address such as dimmarr.example.com.\n\n"
        "Behind a reverse proxy every visitor looks like a device at home, so use 'For everyone' there."),
    "username": ("The name you sign in with.", "Used with the login page."),
    "password": ("The password you sign in with.",
        "Dimmarr doesn't store the password itself, only a scrambled form that can't be turned back. Leave the "
        "stars alone to keep the current password."),
    "apiKey": ("The password other apps use to talk to Dimmarr.",
        "Sonarr and Radarr send it along with their webhooks. If you make a new key, the old one stops working: "
        "open Connections and press Add to Sonarr / Radarr again to update them."),
    "logLevel": ("How much Dimmarr writes down.",
        "Info is right for everyday use. Debug records every step and is useful when something goes wrong and "
        "you want to report it."),
    "logRetention": ("How long log files are kept.", "Older log files are deleted."),
    "historyRetention": ("How long the History page remembers.", "Older entries are deleted."),
    "updateCheck": ("Tell me when there is a new version.",
        "Dimmarr asks GitHub once a day. It never updates by itself; you'll see the new version under "
        "System → Updates."),
    "githubRepo": ("Where Dimmarr looks for new versions.", "The GitHub project, written as owner/name."),

    # ---------------------------------------------------------------- ui
    "theme": ("Light or dark.", "You can also switch with the button at the top right."),
    "libraryView": ("Show Series and Movies as posters or as a list.", "The list shows more numbers at a glance."),
    "showAdvanced": ("Show the settings that rarely need changing.", "They are hidden to keep these pages short."),

    # ---------------------------------------------------------------- connections
    "*.enabled": ("Use this connection.", "Turn it off to keep the details without using them."),
    "*.url": ("The address of the app.",
        "The address Dimmarr can reach it at, for example http://192.168.1.10:8989. If the app has a URL base, "
        "add it at the end."),
    "*.verifySsl": ("Check that the https certificate is valid.",
        "Only turn this off for a certificate you made yourself, on your own network."),
    "*.pathMappings": ("Only if the app sees your files under another path.",
        "Apps in different containers can see the same files under different paths. If this app calls a folder "
        "/tv and Dimmarr sees it as /data/tv, add that pair here. If both use the same paths, leave this empty."),
    "notify.service": ("Where the messages go.",
        "• Discord: in your server, open a channel's settings → Integrations → Webhooks, make one and copy its "
        "address.\n"
        "• ntfy: the address of your topic, like https://ntfy.sh/my-secret-topic.\n"
        "• Other: Dimmarr sends a small JSON message (app, title, message) to the address. Many tools can "
        "receive that."),
    "notify.url": ("The address messages are sent to.", "Treat it like a password: anyone who has it can post there."),
    "notify.onFailed": ("Tell me when a file fails.",
        "If many files fail in a row, you get one message with the list, not one per file."),
    "notify.onHealth": ("Tell me when a connection breaks or comes back.",
        "For example when Sonarr can't be reached any more."),
    "notify.onUpdate": ("Tell me about new versions.", "Once per version."),
    "plex.others": ("The subtitle choice of family and friends.",
        "EXPERIMENTAL. This changes what other people see, and it has only been tried on one server so far. "
        "Look at one or two videos from a shared account after you turn it on.\n\n"
        "Plex keeps a separate subtitle choice for every account. The setting above is about your own account; "
        "this one is about the accounts you share your server with.\n\n"
        "• Leave their subtitle choice alone: Dimmarr doesn't touch it. Plex decides which of the two subtitles "
        "of a language they get. (When Plex has to read a video again, Dimmarr puts back the language they had.)\n"
        "• Keep them on the original subtitle: for people who watch in a bright room. Where Plex has picked the "
        "dimmed subtitle for someone, Dimmarr moves them to the original in the same language. This needs an "
        "original to go back to, so it doesn't fit the Overwrite output. When you choose this, Dimmarr goes "
        "through the dimmed videos of your library once; after that it looks at every video it dims.\n"
        "• Switch them to the dimmed subtitle too: only where someone had a subtitle in that language "
        "selected.\n\n"
        "Dimmarr never turns subtitles on for anyone, and it never changes the language. To do this, it asks "
        "plex.tv who your server is shared with, using your token."),
    "sonarr.apiKey": ("Sonarr's API key.", "You'll find it in Sonarr under Settings → General → Security."),
    "radarr.apiKey": ("Radarr's API key.", "You'll find it in Radarr under Settings → General → Security."),
    "bazarr.apiKey": ("Bazarr's API key.", "You'll find it in Bazarr under Settings → General → Security."),
    "bazarr.pollSeconds": ("How often Dimmarr asks Bazarr what it downloaded.",
        "Every subtitle Bazarr downloads or upgrades is dimmed, wherever Bazarr saved it. You don't have to "
        "change anything in Bazarr."),
    "jellyfin.apiKey": ("An API key from Jellyfin.", "In Jellyfin: Dashboard → API Keys → the + button."),
    "emby.apiKey": ("An API key from Emby.", "In Emby: Settings → API Keys → New API Key."),
    "jellyfin.refresh": ("Tell Jellyfin when a file changed.",
        "Jellyfin then looks at just that movie or episode about a minute later, so the dimmed subtitle shows up "
        "without waiting for the next library scan."),
    "emby.refresh": ("Tell Emby when a file changed.",
        "Emby then looks at just that movie or episode, so the dimmed subtitle shows up right away."),
    "plex.token": ("Your Plex token.",
        "In Plex Web, open any movie or episode, choose ⋯ → Get Info → View XML, and look at the end of the "
        "address: the part after X-Plex-Token= is your token. Dimmarr selects subtitles for the account this "
        "token belongs to."),
    "plex.refresh": ("Tell Plex when a file changed.",
        "Plex then looks at just that movie or episode, so the dimmed subtitle shows up right away instead of "
        "after the next library scan.\n\n"
        "Plex sometimes keeps the old list of subtitles and shows the dimmed one as another language. Dimmarr looks "
        "for that a few times after dimming and has Plex read the video again if needed."),
    "plex.downloads": ("Dim the subtitles you download in Plex itself.",
        "When you search for a subtitle in Plex (in the player, or under ⋯ → Search for Subtitles), Plex keeps it "
        "in its own folder, where Dimmarr can't see it. With this on, Dimmarr asks Plex for it, saves it next to "
        "the video the way Bazarr would (Movie.tr.srt), and dims it.\n\n"
        "Only in the languages Dimmarr dims by itself, and only where the video has no subtitle of that language yet. "
        "Dimmarr looks at what you're watching every two minutes and at the whole library every six hours. "
        "Nothing is added next to a video while it's being watched: that happens right after you stop.\n\n"
        "Plex then lists the subtitle twice: its own copy and the file."),
    "plex.select": ("Switch your subtitle in Plex to the dimmed one.",
        "Plex remembers the subtitle you picked for each movie and show, so a new dimmed subtitle wouldn't be "
        "used by itself. Dimmarr can switch it for you, for the account the token belongs to. It only does that "
        "after the dimmed subtitle was written and checked.\n\n"
        "• Automatically: the dimmed version of the language you had selected. If you hadn't selected one, the "
        "dimmed subtitle in your first preferred language.\n"
        "• Only if I had that language selected.\n"
        "• Never."),
}

def apply(sections, connections):
    """put the texts above into the settings schema the UI draws"""
    for sec in sections:
        for f in sec["fields"]:
            f["help"], f["details"] = DOCS[f["key"]]
    for kind, c in connections.items():
        for f in c["fields"]:
            f["help"], f["details"] = DOCS.get(f"{kind}.{f['key']}") or DOCS[f"*.{f['key']}"]
