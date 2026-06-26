import tempfile
from pathlib import Path

from app_backend.narration.visual_history import append_visual_event, load_visual_history_by_budget


def test_visual_history_csv_flow():
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)

        # Test ghi nhận sự kiện
        append_visual_event(tmp_path, 1, "Visual event 1", ["Main", "Phụ"], "rage")
        append_visual_event(tmp_path, 2, "Visual event 2", "Quái vật", "shock")

        csv_file = tmp_path / "visual_history.csv"
        assert csv_file.exists()

        # Đọc dữ liệu với budget thoải mái
        history = load_visual_history_by_budget(tmp_path, max_tokens=1000)
        assert len(history) == 2
        assert "F1: Visual event 1 (Nhân vật: Main, Phụ) (Cảm xúc: rage)" in history
        assert "F2: Visual event 2 (Nhân vật: Quái vật) (Cảm xúc: shock)" in history

        # Đọc với budget cực kỳ giới hạn (chỉ chứa đủ dòng cuối)
        short_history = load_visual_history_by_budget(tmp_path, max_tokens=35)
        assert len(short_history) == 1
        assert "F2: Visual event 2" in short_history[0]

        # Test truncate về frame index 2 (chỉ giữ frame 1)
        from app_backend.narration.visual_history import truncate_visual_history

        truncate_visual_history(tmp_path, 2)
        history_after = load_visual_history_by_budget(tmp_path, max_tokens=1000)
        assert len(history_after) == 1
        assert "F1: Visual event 1" in history_after[0]

        # Test truncate toàn bộ (chạy từ frame 0)
        truncate_visual_history(tmp_path, 0)
        history_empty = load_visual_history_by_budget(tmp_path, max_tokens=1000)
        assert len(history_empty) == 0


def test_visual_history_batch_flow():
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        from app_backend.narration.visual_history import append_visual_events_batch

        events = [
            {
                "frame_index": 1,
                "visual_event": "Event 1",
                "characters": ["Hero"],
                "emotion": "happy",
            },
            {
                "frame_index": 2,
                "visual_event": "Event 2",
                "characters": "Villain",
                "emotion": "angry",
            },
        ]
        append_visual_events_batch(tmp_path, events)

        csv_file = tmp_path / "visual_history.csv"
        assert csv_file.exists()

        history = load_visual_history_by_budget(tmp_path, max_tokens=1000)
        assert len(history) == 2
        assert "F1: Event 1 (Nhân vật: Hero) (Cảm xúc: happy)" in history
        assert "F2: Event 2 (Nhân vật: Villain) (Cảm xúc: angry)" in history
