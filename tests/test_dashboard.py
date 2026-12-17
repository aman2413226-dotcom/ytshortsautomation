"""
tests/test_dashboard.py
Tests for Step 9: all 3 rotating templates load cleanly, and the FastAPI
dashboard matches the SQLite database (view queue, edit title, approve/reject).
"""

from fastapi.testclient import TestClient

from core.models import VideoStatus
from core.queue import VideoQueue
from dashboard.app import create_app
from edit.renderer import load_template


def test_all_three_templates_load():
    for name in ("weekly_releases", "coming_soon", "trending_top3"):
        tpl = load_template(name)
        assert tpl["name"] == name
        assert tpl["clip_count"] >= 1
        assert tpl["layout"]["width"] == 1080
        assert tpl["layout"]["height"] == 1920


def test_dashboard_queue_and_actions(tmp_path):
    db_file = tmp_path / "dash.sqlite"
    q = VideoQueue(db_path=db_file, max_stock=30)
    vid1 = q.enqueue_video(
        game_name="Hades II",
        template="coming_soon",
        status=VideoStatus.AWAITING_REVIEW,
        title="Hades II Preview",
    )
    vid2 = q.enqueue_video(
        game_name="Doom: The Dark Ages",
        template="trending_top3",
        status=VideoStatus.AWAITING_REVIEW,
        title="Doom Preview",
    )

    client = TestClient(create_app(db_path=db_file))

    # 1. HTML page serves cleanly
    home = client.get("/")
    assert home.status_code == 200
    assert "Shorts Bot" in home.text

    # 2. Queue endpoint matches DB
    res = client.get("/api/queue")
    assert res.status_code == 200
    data = res.json()
    assert data["stock"] == 2
    assert data["max_stock"] == 30
    assert len(data["videos"]) == 2

    # 3. Edit title in browser -> persisted in SQLite
    edit = client.patch(f"/api/videos/{vid1}/title", json={"title": "Hades II: Updated Title"})
    assert edit.status_code == 200
    assert q.get_video(vid1).title == "Hades II: Updated Title"

    # 4. Approve vid1 & reject vid2 -> persisted in SQLite
    assert client.post(f"/api/videos/{vid1}/approve").status_code == 200
    assert q.get_video(vid1).status == VideoStatus.APPROVED

    assert client.post(f"/api/videos/{vid2}/reject").status_code == 200
    assert q.get_video(vid2).status == VideoStatus.REJECTED
    assert q.stock_count() == 1
