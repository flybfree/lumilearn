import re
from urllib.parse import parse_qs, urlsplit


VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}
EMBED_HOSTS = {"youtube-nocookie.com", "www.youtube-nocookie.com"}


def parse_start(value):
    if re.fullmatch(r"[0-9]{1,9}", value):
        return int(value)
    match = re.fullmatch(r"(?:(\d{1,5})h)?(?:(\d{1,5})m)?(?:(\d{1,5})s)?", value, re.ASCII)
    if not match:
        return 0
    hours, minutes, seconds = (int(part or 0) for part in match.groups())
    return hours * 3600 + minutes * 60 + seconds


def parse_video(value):
    """Return a YouTube video ID and start time, or None for unsupported input."""
    value = value.strip()
    if VIDEO_ID.fullmatch(value):
        return value, 0
    if any(character.isspace() for character in value):
        return None
    try:
        url = urlsplit(value if "://" in value else f"https://{value}")
        host = url.hostname
        if url.scheme not in {"http", "https"} or url.username is not None or url.port is not None:
            return None
    except ValueError:
        return None

    query = parse_qs(url.query)
    if host in YOUTUBE_HOSTS and url.path == "/watch":
        video_id = query.get("v", [""])[0]
    else:
        path = re.fullmatch(r"/(?:(embed|shorts|live)/)?([A-Za-z0-9_-]{11})/?", url.path)
        if not path:
            return None
        kind, video_id = path.groups()
        if not (
            (host == "youtu.be" and kind is None)
            or (host in YOUTUBE_HOSTS and kind is not None)
            or (host in EMBED_HOSTS and kind == "embed")
        ):
            return None
    if not VIDEO_ID.fullmatch(video_id):
        return None
    start = query.get("start") or query.get("t") or parse_qs(url.fragment).get("t") or [""]
    return video_id, parse_start(start[0])
