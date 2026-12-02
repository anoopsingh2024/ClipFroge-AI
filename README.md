# ClipFroge-AI

## Short-video rendering

The highlight renderer fits the original video into a centered 9:16 portrait,
16:9 landscape, or 1:1 square canvas without stretching or cropping it. Any
unused canvas area is pure black (`#000000`); the renderer does not create a
blurred or duplicated background. The selected grade and effects are applied
to the source video before it is padded, so color adjustments cannot tint the
black canvas. Existing API clients continue to get 9:16 output by default.

The renderer uses a duration-aware eased zoom from the opening to the ending
keyframe rather than restarting the zoom periodically. Original voice volume
defaults to 20%; background music defaults to 8%, fades at the clip boundaries,
and is ducked under the original audio. The upload page exposes the output
format, voice/music levels, and licensed music selection/preview.
`CLIPFORGE_EFFECT_INTENSITY` accepts `low`, `medium` (default), or `high`.
Clip metadata retains the existing `selectedEffects` and `backgroundBlur`
fields for API compatibility; `backgroundBlur.enabled` is now `false`.

Individual MP4s and ZIP archives are streamed directly from the backend. On
browsers with the File System Access API, downloads stream to a chosen file and
show byte progress without buffering the complete output in browser memory.
Other browsers use the native streamed download flow; the browser's downloads
UI provides transfer progress.

YouTube/Facebook imports do not check for a `yt-dlp` update on every request.
Update `yt-dlp` as part of deployment maintenance, or temporarily set
`CLIPFORGE_YTDLP_AUTO_UPDATE=true` to enable the per-import update check.
When an import needs MP4 normalization, ClipForge tries a lossless stream-copy
remux first and only re-encodes if the source codecs are not MP4-compatible.

Automatic highlights are 30–60 seconds long. The selected black canvas is
reported as `backgroundStyle: "pure-black"` and `backgroundColors:
["#000000"]`; the old `backgroundBlur` response field remains for compatibility
and reports `enabled: false`.

The timeline interest graph also contributes directly to clip ranking. Local
graph peaks are detected by prominence, added as a scoring signal, and exposed
as `interestPeak`/`peakProminence` on timeline points. The upload timeline
highlights selected clip regions and graph peaks with a legend.

## Create an illustrated video from text

Open **Text to Video** in the home-page navigation to paste text or upload a
`.txt`/`.md` file. The local renderer creates a one-minute, six-scene cartoon
or documentary-style illustrated storyboard, offline system-voice narration,
one of the included CC0 music tracks, and synthesized transition sounds. It
does not generate AI footage or animated characters; the scene art is drawn
locally and the narration uses voices installed on the computer.

Install the updated backend Python requirements with
`backend\ai-venv\Scripts\pip install -r backend\ai_engine\requirements.txt`
from the repository root on Windows. Choose English or Hindi narration in the
page; Hindi requires a Hindi speech voice installed in Windows speech
settings. Generated video is written to `backend/outputs`.

## AI Movie Maker

Open **AI Movie Maker** from the home page to create a chronological 10- or
15-minute summary from a video you own or are authorized to process. MP4, MOV,
MKV, WebM, and AVI uploads are limited to 6 GiB and sent as resumable 8 MiB
chunks; select the same file again after a browser restart to resume. Source
uploads are stored on disk, never assembled in application memory. The
background worker makes a low-resolution proxy for scene/motion/face analysis,
transcribes the full source audio with Faster-Whisper, ranks dialogue and
visual events, and renders selected source segments through FFmpeg. Processing
time depends on video duration, resolution, model, and available CPU/GPU.

The job status survives API restarts; an interrupted encode is marked failed
and can be restarted from the retained uploaded source. Local upload/job data
is cleaned after 24 hours/7 days. Set `CLIPFORGE_MOVIE_MAKER_DIR` to a
persistent disk path in deployments that otherwise use ephemeral filesystems.
Uploads and output are served through unguessable UUID capability URLs because
the current ClipForge app has no user sign-in; keep those URLs private.

Copyright-safe mode can mute original audio or replace it with a catalog track
marked CC0/commercial-use approved in `backend/music/catalog.json`. Source
license information and attribution are included in completed job metadata.
Editing copyrighted material does not make it copyright-free or establish
permission to publish it. Do not upload DRM-protected files or material you
are not authorized to process. Verify third-party asset licenses before use.

### Windows PowerShell setup and run

Install Node.js 22, Python 3.12, and FFmpeg/FFprobe first. The default Windows
FFmpeg paths are `C:\ffmpeg\bin\ffmpeg.exe` and
`C:\ffmpeg\bin\ffprobe.exe`; set the variables below if yours differ. From the
repository root:

```powershell
cd backend
npm ci
py -3.12 -m venv ai-venv
.\ai-venv\Scripts\python.exe -m pip install --upgrade pip
.\ai-venv\Scripts\python.exe -m pip install -r ai_engine\requirements.txt
$env:CLIPFORGE_FFMPEG = "C:\ffmpeg\bin\ffmpeg.exe"
$env:CLIPFORGE_FFPROBE = "C:\ffmpeg\bin\ffprobe.exe"
$env:CLIPFORGE_PYTHON = (Join-Path $PWD "ai-venv\Scripts\python.exe")
npm run dev
```

In a second PowerShell window, from the repository root:

```powershell
cd frontend
npm ci
npm start -- --proxy-config proxy.conf.json
```

Open `http://localhost:4200`, choose **AI Movie Maker**, and select an
authorized source video. The first transcription of a video downloads the
configured Faster-Whisper model; subsequent jobs for the same upload reuse
the cached analysis.

## Public VPS deployment

The app needs a server reachable from the internet; `localhost` only works on
the computer running the app. A single Ubuntu 24.04 VPS can host the Angular
site, Express API, FFmpeg and Python AI engine. For video jobs, choose at least
8 GB RAM and 100 GB SSD; the first AI run downloads the Faster-Whisper model.

1. Create a VPS with a public IPv4 address. A domain is optional, but point its
   DNS `A` record to the server if you want HTTPS and a friendly shareable URL.
2. On the VPS, install Node.js 22, Python, FFmpeg, Nginx and Git:

   ```bash
   curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash -
   sudo apt update
   sudo apt install -y nodejs python3 python3-venv python3-pip ffmpeg nginx git
   ```

3. Clone this repository to `/opt/clipforge-ai`, then build both apps and
   install the Python AI dependencies:

   ```bash
   sudo git clone https://github.com/anoopsingh2024/ClipFroge-AI.git /opt/clipforge-ai
   cd /opt/clipforge-ai/backend
   npm ci
   npm run build
   python3 -m venv ai-venv
   ai-venv/bin/pip install -r ai_engine/requirements.txt
   cd ../frontend
   npm ci
   npm run build
   ```

   If the repository is private, clone using a server-side SSH deploy key; do
   not put a GitHub token in the clone URL.
4. Create writable media folders and publish the Angular build:

   ```bash
   sudo mkdir -p /var/www/clipforge/frontend/browser
   sudo cp -a /opt/clipforge-ai/frontend/dist/frontend/browser/. /var/www/clipforge/frontend/browser/
   sudo mkdir -p /opt/clipforge-ai/backend/uploads /opt/clipforge-ai/backend/outputs
   sudo chown -R www-data:www-data /opt/clipforge-ai/backend/uploads /opt/clipforge-ai/backend/outputs
   ```
5. Create the backend environment file and copy the template:

   ```bash
   sudo mkdir -p /etc/clipforge
   sudo cp /opt/clipforge-ai/backend/.env.example /etc/clipforge/backend.env
   ```

   Set `PUBLIC_BACKEND_URL` to your public domain (or
   `http://YOUR_SERVER_IP` without a domain), and verify FFmpeg, FFprobe, and
   Python paths. On Ubuntu these are `/usr/bin/ffmpeg`, `/usr/bin/ffprobe`,
   and `/opt/clipforge-ai/backend/ai-venv/bin/python`. Use
   `deploy/clipforge-backend.service.example` as the systemd service at
   `/etc/systemd/system/clipforge-backend.service`.
6. Copy `deploy/nginx-clipforge.conf.example` to
   `/etc/nginx/sites-available/clipforge`, replace
   `YOUR_DOMAIN_OR_PUBLIC_IP`, then enable it:

   ```bash
   sudo ln -s /etc/nginx/sites-available/clipforge /etc/nginx/sites-enabled/clipforge
   sudo nginx -t
   sudo systemctl enable --now clipforge-backend
   sudo systemctl reload nginx
   ```
7. Allow inbound ports 22 and 80 (and 443 for HTTPS) in the VPS firewall.
   Keep backend port 5000 closed to public inbound traffic; the app listens on
   `0.0.0.0` for reverse-proxy and container compatibility. For a domain,
   install Certbot with `sudo apt install -y certbot python3-certbot-nginx`,
   then run `sudo certbot --nginx -d YOUR_DOMAIN`.

The Nginx config permits resumable upload requests up to 16 MiB (Movie Maker
chunks are 8 MiB) and long-running video processing. The Movie Maker enforces
a 6 GiB total source limit independently of the per-request proxy limit.
After deployment, the URL `https://YOUR_DOMAIN` (or `http://YOUR_SERVER_IP`)
is reachable from other phones, laptops and networks. This is an open public
service with no sign-in; monitor server resources and costs.

## Docker deployment

The repository-root `Dockerfile` builds the backend and its FFmpeg/Python
runtime. For Render, leave **Root Directory** empty, set **Dockerfile Path**
to `./Dockerfile`, and set **Docker Build Context Directory** to `.`. The
backend allows the production Netlify site, matching Netlify deploy-preview
domains, and Angular localhost development origins. Other external origins are
rejected. Set `PUBLIC_BACKEND_URL=https://clipfroge-ai-1.onrender.com`. The
frontend production build uses that backend's `/api` endpoint; its development
build continues to use the local `/api` proxy. Render's local filesystem is
ephemeral, so uploaded and generated videos are not retained across restarts.

To import YouTube videos that require account verification, upload a valid
`cookies.txt` as a Render Secret File and set
`CLIPFORGE_YTDLP_COOKIES=/etc/secrets/cookies.txt` in the backend service
environment. The backend checks that this file is readable before passing it
to yt-dlp. Cookies are optional for public videos; never commit or share the
cookies file.

## Netlify frontend deployment

The root `netlify.toml` sets the frontend base directory to `frontend`, builds
with `npm run build`, and publishes `dist/frontend/browser`. Keep the Netlify
site's Base directory set to `frontend` (without leading whitespace) if it is
also configured in the Netlify dashboard.

## Hindi and English captions

Speech recognition uses Faster-Whisper's multilingual transcription mode with
language auto-detection, word timestamps, VAD, deterministic decoding, and a
beam size of 5. The default model is `small` instead of `tiny` to improve Hindi,
English, and mixed-language recognition. Set `CLIPFORGE_WHISPER_MODEL=medium`
in `backend/.env` for more accurate transcription when the machine has enough
memory and processing time; the model is downloaded the first time it runs.
Speech recognition cannot guarantee a completely error-free transcript, so
review captions before publishing when exact wording is important.

Available automatic grades include cinematic teal/orange, Hollywood warm,
dark cinematic, moody blue, film look, vintage cinema, dramatic contrast,
vibrant, natural, clean creator, travel, professional portrait, gaming
punchy, retro, dreamy glow, neon, black and white, sepia, soft glow, and
HDR-style.

## Automatic music library

The backend includes 60 original synthesized, royalty-safe MP3 tracks. Tracks
are selected automatically by the detected video mood:

- Motivational
- Cinematic
- Funny
- Calm

The Python renderer rotates through mood-matching catalog entries instead of
repeating the same track for every clip. Catalog tracks are validated with
FFprobe before use. The library is licensed as `CC0`/ClipForge original
synthesized material in `backend/music/catalog.json`.