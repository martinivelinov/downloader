# Downloader

<img src="docs/icon.png" width="64" align="left" alt="Downloader icon"> Paste a link. Get the file.
Downloader works out what you pasted and saves it as audio, video or photos. By Marti corp.

![Downloader window](docs/screenshot.png)

[**Download for Windows**](https://github.com/martinivelinov/downloader/releases/latest) ·
[Website](https://martinivelinov.github.io/downloader/)

## Features

- **Audio**: MP3, M4A, FLAC or Opus, tagged, with the original album cover and clean titles.
- **Video**: MP4, MKV or WebM, up to 4K when the source has it.
- **Photo**: originals, or converted to JPG, PNG or WebP.
- Whole playlists and albums, one by one, with progress on every track.
- Modern dark look, or a plain grey Classic UI.
- Keeps yt-dlp up to date automatically.

## Supported links

Spotify (playlist, album, track), YouTube (video, playlist), TikTok, Instagram, Facebook, Pinterest and Pornhub (adults only).

Spotify songs are matched on YouTube and saved with the Spotify cover. The Spotify playlist must be public.

## Install

Download `Setup.exe` from the [latest release](https://github.com/martinivelinov/downloader/releases/latest), run it as administrator and follow the steps. It installs the program, adds shortcuts and sets up yt-dlp if you don't have it. `Downloader.exe` is a portable version that needs yt-dlp already installed.

The program is not code-signed yet, so Windows SmartScreen may show a warning. Choose **More info**, then **Run anyway**.

## Run from source

Needs Python 3.13, [yt-dlp](https://github.com/yt-dlp/yt-dlp) and [ffmpeg](https://ffmpeg.org/) on your PATH.

```powershell
pip install pillow gallery-dl
python music_dl.py
```

## Build the exes

```powershell
pip install pyinstaller pillow gallery-dl
powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
```

This writes `Downloader.exe` and the installer `Setup.exe` next to the script.

## Files

| File | What it is |
| --- | --- |
| `music_dl.py` | The app |
| `installer.py` | The Setup / uninstall wizard |
| `build_exe.ps1` | Builds both exes |
| `docs/` | The website (GitHub Pages) |

## Legal

Only download things you own or have permission to save. You are responsible for what you download and for following each site's terms. Not affiliated with Spotify, YouTube, TikTok, Instagram, Facebook, Pinterest or Pornhub.

© Marti corp.
