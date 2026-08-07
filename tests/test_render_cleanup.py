"""Dọn file trung gian sau khi có video final."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from app_backend.services.render_video_service import RenderVideoService


class _FakeSignal:
    def emit(self):
        pass


class _FakeManager:
    def __init__(self):
        self.frames = {
            "0": {"text": "xin chào", "tts": {"audio_path": "tts/frame_00000.mp3"}, "sync": {"segment_path": "x"}},
            "1": {"text": "hai", "tts": None, "sync": None},
        }
        self.saved = False
        self.data_changed = _FakeSignal()

    def get_project_data(self):
        return [["a"], ["b"]]

    def get_frame_pipeline_state_by_row(self, index):
        return dict(self.frames.get(str(index), {}) or {})

    def update_frame_pipeline_state(self, row_index, payload, **kwargs):
        self.frames[str(row_index)].update(payload)

    def save_project(self):
        self.saved = True


def _service(manager) -> RenderVideoService:
    svc = RenderVideoService.__new__(RenderVideoService)
    svc._ps = SimpleNamespace(manager=manager)
    return svc


def _build_project(root: Path) -> Path:
    (root / "render_work" / "batch_1").mkdir(parents=True)
    (root / "render_work" / "seg_00000.mp4").write_bytes(b"x" * 1024)
    (root / "render_work" / "batch_1" / "part.mp4").write_bytes(b"y" * 512)
    (root / "tts").mkdir()
    (root / "tts" / "frame_00000.mp3").write_bytes(b"z" * 256)
    (root / "tts" / "frame_00000.mp3.json").write_text("{}")
    (root / "draft_frames").mkdir()
    (root / "draft_frames" / "static_a_1.jpg").write_bytes(b"j")
    (root / "render").mkdir()
    out = root / "render" / "final.mp4"
    out.write_bytes(b"v" * 4096)
    return out


def test_cleanup_xoa_trung_gian_giu_text_va_video(tmp_path: Path):
    out = _build_project(tmp_path)
    manager = _FakeManager()
    res = _service(manager)._cleanup_after_final_video(tmp_path, out)

    assert not (tmp_path / "render_work").exists()
    assert not (tmp_path / "tts" / "frame_00000.mp3").exists()
    assert not (tmp_path / "tts" / "frame_00000.mp3.json").exists()
    # Giữ lại: video final, frame tĩnh, và text trong project.
    assert out.is_file()
    assert (tmp_path / "draft_frames" / "static_a_1.jpg").is_file()
    assert manager.frames["0"]["text"] == "xin chào"
    assert manager.frames["0"]["tts"] is None
    assert manager.frames["0"]["sync"] is None
    assert manager.saved is True
    assert res["removed_files"] >= 4


def test_cleanup_bo_qua_khi_video_final_khong_hop_le(tmp_path: Path):
    out = _build_project(tmp_path)
    out.unlink()
    manager = _FakeManager()
    res = _service(manager)._cleanup_after_final_video(tmp_path, out)

    assert res == {"skipped": True, "reason": "output_missing"}
    assert (tmp_path / "render_work" / "seg_00000.mp4").is_file()
    assert (tmp_path / "tts" / "frame_00000.mp3").is_file()
    assert manager.saved is False
