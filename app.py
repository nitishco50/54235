import http.cookiejar
import os
import re
import time

import requests
from flask import Flask, jsonify, request, Response
from werkzeug.middleware.proxy_fix import ProxyFix

try:
    import yt_dlp
    HAS_YTDLP = True
except ImportError:
    HAS_YTDLP = False

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
COOKIE_FILE = os.path.join(BASE_DIR, "cookies.txt")
ALLOWED_ORIGIN = os.environ.get("ALLOWED_ORIGIN", "*")
INSTAGRAM_RE = re.compile(
    r"^https?://(?:www\.|m\.|mobile\.)?instagram\.com/(?:p|reel|reels|tv)/[A-Za-z0-9_\-]+"
)


def cors_headers():
    return {
        "Access-Control-Allow-Origin": ALLOWED_ORIGIN,
        "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type",
    }


def is_valid_instagram_url(url):
    url = url.strip()
    if "?" in url:
        url = url.split("?", 1)[0]
    if "#" in url:
        url = url.split("#", 1)[0]
    return bool(INSTAGRAM_RE.match(url))


def build_ydl_opts():
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "skip_download": True,
        "extract_flat": False,
        "format": "best",
        "socket_timeout": 30,
        "retries": 2,
        "no_color": True,
    }
    if os.path.exists(COOKIE_FILE):
        opts["cookiefile"] = COOKIE_FILE
    return opts


def extract_info(url):
    if not HAS_YTDLP:
        raise RuntimeError("yt-dlp is not installed on the server.")
    with yt_dlp.YoutubeDL(build_ydl_opts()) as ydl:
        return ydl.extract_info(url, download=False)


def has_audio(f):
    ac = f.get("acodec")
    return ac not in (None, "none")


def has_video(f):
    vc = f.get("vcodec")
    return vc not in (None, "none")


def sort_key(f):
    return (f.get("height") or 0, f.get("tbr") or 0, f.get("abr") or 0)


def pick_direct_url(info):
    formats = info.get("formats") or []
    formats = [f for f in formats if f.get("protocol") not in ("m3u8", "m3u8_native")]
    if not formats:
        formats = info.get("formats") or []

    # 1) Prefer formats that clearly contain BOTH audio and video.
    with_av = [f for f in formats if has_audio(f) and has_video(f)]
    if with_av:
        with_av.sort(key=sort_key, reverse=True)
        best = with_av[0]
        return best.get("url"), best.get("height"), best.get("ext")

    # 2) Fall back to "progressive" candidates whose codecs are unknown (null)
    #    — these are Instagram's combined mp4s. Never pick a video-only DASH stream.
    progressive = [
        f
        for f in formats
        if f.get("acodec") is None and f.get("vcodec") is None and f.get("url")
    ]
    if progressive:
        progressive.sort(key=sort_key, reverse=True)
        best = progressive[0]
        return best.get("url"), best.get("height"), best.get("ext")

    # 3) Last resort: the format yt-dlp selected itself.
    u = info.get("url")
    if u:
        return u, info.get("height"), info.get("ext")

    # 4) Any other available URL.
    for f in formats:
        u = f.get("url")
        if u:
            return u, f.get("height"), f.get("ext")
    return None, None, None


app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)


@app.after_request
def add_cors(response):
    response.headers["Access-Control-Allow-Origin"] = ALLOWED_ORIGIN
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type"
    return response


@app.route("/")
def home():
    return jsonify({"service": "instagram-downloader", "status": "ok"})


@app.route("/health")
def health():
    return jsonify({"status": "ok", "ytdlp": HAS_YTDLP})


@app.route("/api/instagram", methods=["GET", "OPTIONS"])
def instagram():
    if request.method == "OPTIONS":
        return ("", 204, cors_headers())

    url = (request.args.get("url") or "").strip()
    if not url:
        return jsonify({"success": False, "error": "Missing 'url' parameter."}), 400
    if not is_valid_instagram_url(url):
        return (
            jsonify(
                {
                    "success": False,
                    "error": "Invalid URL. Must be an instagram.com /p/, /reel/, /reels/ or /tv/ link.",
                }
            ),
            400,
        )

    if not os.path.exists(COOKIE_FILE):
        return (
            jsonify(
                {
                    "success": False,
                    "error": "No cookies.txt found on server. Upload your Instagram session cookies.",
                }
            ),
            500,
        )

    started = time.time()
    try:
        info = extract_info(url)
    except Exception as exc:  # noqa: BLE001
        msg = str(exc)
        if "login required" in msg.lower() or "not available" in msg.lower():
            return (
                jsonify(
                    {
                        "success": False,
                        "error": "Instagram blocked this request (login/session expired). Refresh cookies.txt.",
                    }
                ),
                401,
            )
        return (
            jsonify(
                {
                    "success": False,
                    "error": "Failed to fetch video. Please try again.",
                    "detail": msg[:300],
                }
            ),
            500,
        )

    direct_url, height, ext = pick_direct_url(info)
    if not direct_url:
        return (
            jsonify(
                {
                    "success": False,
                    "error": "No downloadable video found for this post (may be a photo or multi-image post).",
                }
            ),
            404,
        )

    title = info.get("title") or info.get("id") or "Instagram video"
    safe_title = re.sub(r"[^\w\-.\u0900-\u097F ]", "_", title).strip()[:60] or "instagram-video"
    return jsonify(
        {
            "success": True,
            "title": title,
            "video_url": direct_url,
            "filename": f"{safe_title}.mp4",
            "thumbnail": (info.get("thumbnail") or ""),
            "duration": info.get("duration"),
            "uploader": info.get("uploader"),
            "height": height,
            "ext": ext,
            "fetch_ms": int((time.time() - started) * 1000),
        }
    )


@app.route("/api/proxy", methods=["GET", "OPTIONS"])
def proxy():
    """Streams the video through Render, forcing a real file download."""
    if request.method == "OPTIONS":
        return ("", 204, cors_headers())

    url = (request.args.get("url") or "").strip()
    if not url.startswith("http"):
        return jsonify({"success": False, "error": "Invalid url parameter."}), 400

    filename = (request.args.get("filename") or "instagram-video.mp4")
    filename = re.sub(r"[^\w\-.\u0900-\u097F ]", "_", filename).strip()[:80] or "instagram-video.mp4"
    if not filename.lower().endswith(".mp4"):
        filename += ".mp4"

    headers = {"Referer": "https://www.instagram.com/", "User-Agent": "Mozilla/5.0"}
    range_hdr = request.headers.get("Range")
    if range_hdr:
        headers["Range"] = range_hdr

    cookies = None
    if os.path.exists(COOKIE_FILE):
        try:
            jar = http.cookiejar.MozillaCookieJar(COOKIE_FILE)
            jar.load(ignore_discard=True, ignore_expires=True)
            cookies = jar
        except Exception:  # noqa: BLE001
            cookies = None

    upstream = requests.get(
        url, headers=headers, cookies=cookies, stream=True, timeout=60
    )
    if upstream.status_code not in (200, 206):
        return (
            jsonify({"success": False, "error": f"Upstream returned {upstream.status_code}"}),
            upstream.status_code,
        )

    def generate():
        try:
            for chunk in upstream.iter_content(chunk_size=65536):
                if chunk:
                    yield chunk
        finally:
            upstream.close()

    resp = Response(
        generate(),
        status=upstream.status_code,
        content_type=upstream.headers.get("Content-Type", "video/mp4"),
        headers={
            **cors_headers(),
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )
    if upstream.headers.get("Content-Length"):
        resp.headers["Content-Length"] = upstream.headers["Content-Length"]
    if range_hdr and upstream.headers.get("Content-Range"):
        resp.headers["Content-Range"] = upstream.headers["Content-Range"]
    if range_hdr:
        resp.headers["Accept-Ranges"] = "bytes"
    return resp


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)