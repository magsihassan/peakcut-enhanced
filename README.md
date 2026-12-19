# PeakCut Enhanced

Turn long videos, live streams and gaming streams into captioned vertical clips, ready to post. Free and open
source: it runs on your own computer or server, with your own AI key.

Paste a YouTube, Twitch or Kick link, or upload a file. PeakCut Enhanced finds the moments worth clipping, cuts
them to 9:16, adds word-by-word captions and a heading, and can post them to your connected accounts. Then you can
polish each clip in a full editor: sound effects on a big timeline, professional thumbnails, gameplay under the
clip, and more.

## Contents

- [What it does](#what-it-does)
- [The clip editor](#the-clip-editor)
- [Quick start](#quick-start)
- [Choose your AI](#choose-your-ai)
- [Settings](#settings)
- [Where your videos and clips are kept](#where-your-videos-and-clips-are-kept)
- [Updating](#updating)
- [Running it on a server](#running-it-on-a-server)
- [How it is built](#how-it-is-built)
- [Tests](#tests)
- [Security](#security)
- [Using it responsibly](#using-it-responsibly)
- [Licence](#licence)

## What it does

- **Clips from any video.** It turns the speech into text on your own machine, asks the AI which moments would hold
  a stranger's attention, and makes each one into a vertical clip with captions in one of seven styles (see
  [Text and captions](#the-clip-editor)).
- **YouTube's "Most replayed".** On YouTube videos that have the Most replayed graph, PeakCut Enhanced reads it and
  tells the AI which parts viewers went back to watch again, the strongest sign of a great moment. Those clips get
  a **Most replayed** badge, and the graph is drawn above the Trim strip in the editor, so you can stretch a clip to
  where viewers rewatched. With no AI, the most replayed parts are clipped first.
- **Twitch and Kick clips into shorts.** Paste a clip link, or upload a clip you downloaded, and the whole clip
  becomes one short: the streamer's webcam on top, the game below, a heading between them and word-by-word
  captions. Choose **Just download** under **Options, What to make** to keep a clip exactly as it is.
- **Gaming streams.** It recognises 23 games by name (GTA VI, Fortnite, Minecraft, Valorant and more) and looks for
  the moments that matter in them: a play, a death, a jump scare, a glitch, or the streamer's reaction. It finds
  the streamer's webcam by itself and adds the game's hashtags. See [GAMING.md](GAMING.md).
- **Six layouts.** Full frame with blurred fill, zoomed in, fill the screen, gameplay with the facecam in the corner,
  facecam on top with gameplay below, and **IRL + gameplay**. That last one plays the clip in the top half and a
  gameplay video of your own (Subway Surfers, parkour…) in the bottom half, with its sound off.
- **Live clipping.** It records a live stream and clips the highlights while the stream is still running, using
  loudness, chat activity and what is said.
- **Hindi and Urdu in Roman letters.** Hindi and Urdu speech is captioned in Roman letters, the way people type it
  in chats ("yaar kya hai").
- **Workspaces per creator.** Each creator you clip has their own channels, clip settings, posting rules and
  activity log.
- **Posting.** Connect YouTube, Instagram and TikTok, then queue finished clips or post them automatically, with
  spacing and daily limits. The one-time setup is in
  [DEPLOY.md](DEPLOY.md#connecting-youtube-instagram-and-tiktok). The overview page shows the **best times to
  post**, worked out from your own clips' views.
- **Top quality.** A clip can keep the full sharpness of its original: the best download there is (up to 4K), its
  own frame rate (60 fps stays 60) and a finer encode. This is on by itself for Twitch and Kick clip links. Making a
  clip this way takes two to three times longer.
- **Your own AI.** Gemini, OpenAI, Grok, Groq, OpenRouter, Claude, a model on your own machine through Ollama, or
  any service that speaks the OpenAI chat format. With no AI at all it still works: clips are then picked from
  YouTube's Most replayed graph (when there is one) and by how loud the moments are.
- **No sign-in on your own computer.** It opens straight into the dashboard. On a shared server you can turn
  accounts on, with email or Google sign-in and an admin dashboard.

## The clip editor

Open any finished clip to change it, then press **Save and re-make**. New features show a small orange **New**
tag until you first use them.

**Sound effects.** This opens a separate large window with the clip, a full-width timeline and a list of sounds.

- There are 47 sound effects, in six groups: Hits, Funny, Moves, Game, Alerts and Drama. They include boom, air
  horn, sad trombone, record scratch, ka-ching, crickets, level up and dun dun dunnn. PeakCut Enhanced makes every
  one of them itself, so there is nothing to license and nothing that can be copyright-claimed.
- Add your own sound files under **Yours**: mp3, wav, ogg or m4a, up to 15 seconds each.
- Drag a sound onto the timeline, or press **+** to put it where the orange line is. Zoom in to place it exactly,
  drag it to move it, and set how loud each one is.
- Press **Play** to hear the sounds with the clip before anything is re-made.

**Thumbnail maker.** You'll find it under **Post it**.

- It picks the strongest moments of the clip, judging how sharp, bright, colourful and loud each one is. You can
  also choose any moment yourself, and click the person the thumbnail is about.
- There are six styles: Big words, Banner, Spotlight, Framed, Before and after, and Clean. Each comes in two
  shapes: wide for YouTube (1280 × 720), and tall for Shorts, TikTok and Reels (1080 × 1920).
- Big outlined words, with any word in a colour. You can add an emoji sticker and an arrow pointing at the person.
  The AI can suggest the words.
- Press **Download thumbnail** to save it.

**Gameplay under the clip** (the IRL + gameplay layout):

- Pick which gameplay video plays and drag a window along it to choose which part.
- **Gameplay speed** plays it at 0.5× to 2×. Only the gameplay changes; the clip and its sound stay as they are.
- Drag and zoom the picture on top to choose what shows. **Follow the person** makes the frame glide along with
  whoever is in the middle of it.

**Text and captions**

- Seven caption styles: Bounce, Hype and Clean, plus **Karaoke** (each word fills with colour as it is said),
  **Pop-in** (words pop in one at a time as they are said), **Typewriter** (letters appear as if typed) and
  **Keywords only** (just the word that matters in each line, big).
- **Speaker colours** (in Pro editing, Text): each person's words in their own colour, for podcasts, duos and
  interviews. It tells voices apart on your own machine, with two small models (about 33 MB) downloaded the first
  time you use it.
- **Fix caption words** lets you type over anything misheard. You can also find and replace, and put an emoji on
  any word.
- **Live look** shows the heading and captions drawn on the clip as you type. Drag either one up or down.
- **Ideas** next to the heading gives you three headings written by the AI.
- **Reaction stickers**: LOL, NO WAY, SHEESH and others, each with an emoji and a pop sound.

**Cutting**

- The **Trim** strip shows pictures of the video with its sound wave underneath, so you can see loud and quiet parts.
  Drag the start and end of the clip there.
- **Cut out a part** skips a stretch in the middle; you can add as many as you like.
- **Preview** makes a quick, smaller draft of your changes before you re-make the clip.

**Pro editing.** Each of these is off unless you switch it on, for one clip or for all of them under **Options**:

- emoji on key words, a quick zoom on the loudest moments, and cutting out dead air
- hiding jump cuts, slow motion on the big moment, and shake and flash on impact
- captions that react to the voice, speaker colours, and callouts like WAIT FOR IT
- built-in sound effects and voice clean-up
- censored swearing: always starred in the captions (f***), and you choose what happens to the sound: a beep over
  the word, silence, a muffle (as if behind a wall), or nothing (captions only)
- a cold open (the best line first, which you can move on the Trim strip)
- a seamless loop, a progress bar, an end card, and a colour look (Vibrant, Cinematic, Auto fix)

**Also in the editor**

- **Blur something.** Drag a box over a face, a sign or a phone number; the blur follows what it covers.
- **Earlier versions.** Re-making a clip keeps the last three versions, to play or go back to.

## Quick start

**1. Install Python and ffmpeg.** You need Python 3.10 or newer and `ffmpeg`.

- Windows: `winget install Gyan.FFmpeg`
- Mac: `brew install ffmpeg`
- Linux: `sudo apt install ffmpeg`

PeakCut Enhanced finds ffmpeg by itself, and the dashboard tells you if it is missing.

**2. Choose a folder.** Put PeakCut Enhanced in a short folder that stays put: `C:\peakcut` on Windows, or
`~/peakcut` on a Mac or Linux.

- Don't use a temporary folder or an AI assistant's workspace, because those get cleaned up.
- On Windows, a folder buried deep stops the speech model from loading, because Windows can't open files whose
  full path is over 260 characters.

If an AI assistant installs it for you, it should ask you where to put it first ([AGENTS.md](AGENTS.md) tells it to).

**3. Install it.** On Windows:

```bash
git clone https://github.com/magsihassan/peakcut-enhanced.git C:\peakcut
cd C:\peakcut
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

On a Mac or Linux:

```bash
git clone https://github.com/magsihassan/peakcut-enhanced.git ~/peakcut
cd ~/peakcut
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

**4. Start it.** On Windows, double-click `start.bat`. Anywhere, you can run this inside the activated `.venv`:

```bash
python -m studio.server
```

The first start downloads the speech model by itself (about 480 MB, once). To download it ahead of time, run
`python -m studio.fetch_model`.

**5. Open it.** Go to http://127.0.0.1:8765. There is no sign-in; it opens straight into the dashboard. Go to
**Settings, AI**, choose your AI service, paste your key and press **Save and test** (see
[Choose your AI](#choose-your-ai)).

## Choose your AI

PeakCut Enhanced needs a chat model that can answer in JSON. The easy way to set it up is in the dashboard, under
**Settings, AI**:

1. Pick the service and paste your key.
2. Press **Find models** to choose from the service's own list.
3. Press **Save and test**.

The key is kept in the data folder on your machine and is never shown again.

You can also put the same three settings in a `.env` file; what is saved in the dashboard wins:

```ini
PEAKCUT_AI_PROVIDER=gemini
PEAKCUT_AI_MODELS=gemini-2.5-flash
PEAKCUT_AI_KEY=your-key-here
```

| `PEAKCUT_AI_PROVIDER` | Service | Where to get a key |
|---|---|---|
| `gemini` | Google Gemini | https://aistudio.google.com/apikey |
| `openai` | OpenAI | https://platform.openai.com/api-keys |
| `xai` | Grok (xAI) | https://console.x.ai |
| `groq` | Groq | https://console.groq.com/keys |
| `openrouter` | OpenRouter (many models, one key) | https://openrouter.ai/keys |
| `anthropic` | Claude | https://console.anthropic.com |
| `ollama` | A model on your own machine, no key | https://ollama.com |
| `custom` | Any OpenAI-compatible address: also set `PEAKCUT_AI_BASE_URL` | |

- `PEAKCUT_AI_MODELS` is the model's id exactly as the service names it. Model names change often, so check the
  service's current list. You can give several ids separated by commas: they are tried in order, as fallbacks.
- A fast, inexpensive model is the right choice. A one-hour video takes about four requests.
- You pay the AI service directly for what you use. The **AI usage** page shows the requests and tokens each video
  took.
- Turning speech into text does not use the AI service. It runs on your own machine, so your audio never leaves it.

## Settings

Everything is set through environment variables, normally in a `.env` file in the PeakCut Enhanced folder.
[`.env.example`](.env.example) lists every setting with a short explanation. The ones that matter first:

| Setting | What it is for |
|---|---|
| `PEAKCUT_AI_PROVIDER`, `PEAKCUT_AI_MODELS`, `PEAKCUT_AI_KEY` | The AI that picks clips and writes headings (or set it in the dashboard) |
| `PEAKCUT_ACCOUNTS` | `1` makes everyone sign in. Use it on any server other people can reach |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | Optional: Sign in with Google, and connecting YouTube |
| `PEAKCUT_SMTP_*`, `PEAKCUT_MAIL_FROM` | Optional: confirmation and password emails |
| `PEAKCUT_DATA` | Where videos, clips and the database are kept (default `./data`) |
| `PEAKCUT_PORT` | The port it listens on (default `8765`) |

Git ignores `.env`, the `secrets/` folder and all your videos and clips. Keep keys there, never in the code.

**Admins.** This only matters with accounts switched on (`PEAKCUT_ACCOUNTS=1`). Without them, you are the owner and
can do everything.

- An account is an admin only when the database says so. No email address is special in the code, and no web
  request can change who is an admin.
- Give or take away admin rights on the machine that runs PeakCut Enhanced:

```bash
python -m studio.admin grant you@example.com
python -m studio.admin revoke you@example.com
python -m studio.admin list
```

The admin dashboard is at `/admin`. To everyone else it answers "not found".

## Where your videos and clips are kept

Everything is kept in one folder: videos, clips, recordings, creators, gameplay videos, your own sound effects,
settings and the speech model. By default that is the `data` folder inside PeakCut Enhanced.

- **Settings, Storage** shows the folder and how much room its drive has, and opens it in one click.
- You can move it to another drive there: choose the new folder, and everything moves the next time PeakCut
  Enhanced starts.
- When the drive is nearly full, it tells you and stops taking new videos until there is room.

`PEAKCUT_DATA` in `.env` still works, and takes priority over the folder chosen in **Settings, Storage**.

## Updating

In the PeakCut Enhanced folder, with `.venv` activated:

```bash
git pull
pip install -r requirements.txt
```

Then restart it. Your `.env`, keys, videos and clips are not touched. With Docker:
`git pull && docker compose up -d --build`.

## Running it on a server

[DEPLOY.md](DEPLOY.md) walks through one server with Docker: the app, PostgreSQL, and Caddy for HTTPS. It also
covers a server that already runs other sites, Cloudflare, and speech to text on a graphics card.

```bash
docker compose up -d --build
```

Turn accounts on (`PEAKCUT_ACCOUNTS=1`) on any server other people can reach.

How it behaves when many people use it:

- Each person's videos wait in their own line, and the lines take turns, so one person can't hold everyone up.
- The server watches its own processor, memory and disk. New videos and recordings start only while there is room,
  and continue the moment room frees up.
- The page asks the server one small question every few seconds. When nothing has changed, the answer comes
  straight from memory.
- There are no limits on upload size, video length, recordings, creators or storage unless you set them in `.env`.

## How it is built

| Part | What it is |
|---|---|
| `studio/` | The server: FastAPI, the clip pipeline, live recording, accounts |
| `studio/ai.py` | The only file that talks to an AI service. Add a provider here |
| `studio/render.py` | Cutting, layouts and captions |
| `studio/sfx.py` | The sound effects, and people's own sound files |
| `studio/thumbs.py` | The thumbnail maker |
| `web/` | The pages: plain HTML, CSS and JavaScript, no build step |
| `tests/` | Tests that run against a throwaway copy of the app |
| `deploy/`, `Dockerfile`, `docker-compose.yml` | One-server deployment with PostgreSQL and automatic HTTPS |

Video work is done with `ffmpeg` and `yt-dlp`, and pictures with Pillow. Speech is turned into text with
`sherpa-onnx` and the Parakeet model. Accounts are kept in a database: SQLite on your own computer, PostgreSQL on a
server. Videos and clips are kept in each person's own folder. [AGENTS.md](AGENTS.md) is a short map of the code
for contributors and AI coding assistants.

## Tests

```bash
python tests/run.py
```

This starts a throwaway copy of the app on a spare port, with an empty data folder. It runs every test against
that copy, then removes it. It needs no keys and never touches your real videos or settings.

## Security

- With sign-in off, it listens on this computer only (`127.0.0.1`), refuses changes sent by other websites, and
  only answers to its own address. Don't put it on the internet that way: turn accounts on.
- Passwords are stored only as salted scrypt hashes. Sessions are random tokens that are stored hashed, and the
  cookies are HTTP-only.
- Every request works out who is asking from the session, never from what the request says, so people only reach
  their own videos and clips.
- Only known video sites are fetched. Text from videos is treated as data when it is shown to the AI, so it can't
  give the AI instructions.
- Found a security problem? Please report it privately through the repository's **Security** tab, not in a public
  issue.

## Using it responsibly

Clip videos you made, or have permission to use. You are responsible for the rights to what you download, clip
and post, including any sound files you add. You are also responsible for following the terms of the sites you
download from and post to.

## Licence

[MIT](LICENSE).

- The caption fonts in `studio/fonts/` (Anton, Archivo Black, Poppins) are under the SIL Open Font License; the
  licence texts are in the same folder.
- The emoji pictures in `studio/emoji/` are from Noto Emoji by Google, under the Apache License 2.0 (see the note
  in that folder).
