"""
dashboard/app.py
Optional FastAPI web dashboard to view the 30-video queue, inspect errors,
edit titles, and approve/reject videos in the browser.
"""

from dataclasses import asdict
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from core.config import ROOT
from core.queue import VideoQueue

STATIC_HTML = ROOT / "dashboard" / "static" / "index.html"


class TitleUpdate(BaseModel):
    title: str


def create_app(db_path: Optional[Path] = None) -> FastAPI:
    api = FastAPI(title="Shorts Bot Queue Dashboard")
    queue = VideoQueue(db_path=db_path)

    @api.get("/", response_class=HTMLResponse)
    def index():
        if not STATIC_HTML.exists():
            return HTMLResponse("<h1>Dashboard HTML missing</h1>", status_code=404)
        return HTMLResponse(STATIC_HTML.read_text(encoding="utf-8"))

    @api.get("/api/queue")
    def get_queue():
        videos = queue.list_videos()
        serialized = []
        for v in reversed(videos):
            item = asdict(v)
            item["status"] = v.status.value
            serialized.append(item)
        return {
            "stock": queue.stock_count(),
            "max_stock": queue.max_stock,
            "counts": queue.counts_by_status(),
            "videos": serialized,
        }

    @api.patch("/api/videos/{video_id}/title")
    def edit_title(video_id: int, payload: TitleUpdate):
        try:
            v = queue.update_title(video_id, payload.title)
            return {"id": v.id, "title": v.title}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @api.post("/api/videos/{video_id}/approve")
    def approve(video_id: int):
        try:
            v = queue.approve_video(video_id)
            return {"id": v.id, "status": v.status.value}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @api.post("/api/videos/{video_id}/reject")
    def reject(video_id: int):
        try:
            v = queue.reject_video(video_id)
            return {"id": v.id, "status": v.status.value}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    return api


app = create_app()
