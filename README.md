# Instagram Downloader - Backend (Render)

Flask + yt-dlp API that extracts Instagram video download links.

## Endpoints

| Method | Path               | Description                                                        |
| ------ | ------------------ | ------------------------------------------------------------------ |
| GET    | `/health`          | Health check.                                                      |
| GET    | `/api/instagram`   | `?url=<instagram_url>` → JSON with `video_url`, `title`, thumbnail. |
| GET    | `/api/proxy`       | `?url=<video_url>` → streams the video through Render (fallback).   |

Example:
```
GET https://<your-api>.onrender.com/api/instagram?url=https://www.instagram.com/reel/ABC123/
```

Response:
```json
{
  "success": true,
  "title": "Some reel",
  "video_url": "https://scontent-xxx.cdninstagram.com/.../video.mp4",
  "thumbnail": "https://.../thumbnail.jpg",
  "duration": 29.4,
  "uploader": "someuser",
  "height": 1080,
  "ext": "mp4"
}
```

## Prerequisites

- Instagram session cookies (`cookies.txt`) — Instagram requires a logged-in session to serve videos.
- A GitHub repo to push this folder to (Render deploys from Git).

## Deploying on Render (free tier)

1. Push `backend/` contents to a GitHub repository.
2. On [render.com](https://render.com) → **New → Web Service** → connect the repo.
3. Settings:
   - **Runtime**: Python 3
   - **Build command**: `pip install -r requirements.txt`
   - **Start command**: `gunicorn app:app --bind 0.0.0.0:$PORT --timeout 120 --workers 1`
   - **Health check path**: `/health`
4. Add an environment variable:
   - `ALLOWED_ORIGIN` = your Hostinger domain, e.g. `https://yourdomain.com`
     (or `*` while testing).
5. Deploy. The service URL will be `https://<name>.onrender.com`.

## Updating cookies.txt (important)

1. Log in to instagram.com in Firefox/Chrome.
2. Export with the **"Get cookies.txt LOCALLY"** extension.
3. Make sure it contains a `sessionid` line.
4. Replace `cookies.txt`, commit, and push — Render auto-redeploys.

Instagram sessions expire quickly. When downloads fail with "login/session expired",
refresh the cookies and redeploy.

## Free tier notes

- The service **sleeps after 15 minutes** of inactivity; the first request after sleep
  takes ~30–60 s (cold start). The frontend shows a spinner for this.
- Bandwidth is limited to ~100 GB/month — prefer the direct `video_url` download and
  use `/api/proxy` only when hotlink protection blocks the direct link.
- No persistent disk: nothing is stored; we only extract the CDN URL.