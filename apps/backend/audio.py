from pathlib import Path
from typing import Any

import yt_dlp


def download_audio(video_id: str, output_dir: Path) -> Path:
    """Download the best available audio track for a YouTube video into output_dir."""
    url = f"https://www.youtube.com/watch?v={video_id}"
    ydl_opts: dict[str, Any] = {
        "format": "bestaudio/best",
        "outtmpl": str(output_dir / "%(id)s.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
    }

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        if info is None:
            raise RuntimeError(f"yt-dlp returned no metadata for video {video_id}")

        requested_downloads = info.get("requested_downloads")
        if requested_downloads and requested_downloads[0].get("filepath"):
            audio_path = Path(requested_downloads[0]["filepath"])
        else:
            audio_path = Path(ydl.prepare_filename(info))

    if not audio_path.is_file():
        raise FileNotFoundError(
            f"Downloaded audio file not found at {audio_path} for video {video_id}"
        )

    return audio_path
