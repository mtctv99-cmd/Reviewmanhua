from app_backend.services.frame_sync import compute_frame_sync, text_hash, zoom_center_hash


def test_compute_frame_sync_marks_audio_stale_when_text_changes():
    sync = compute_frame_sync(
        text="Text mới",
        image_path="frame.png",
        video_reup_path="",
        pipeline_state={
            "tts": {"audio_path": "tts/frame.mp3", "source_hash": text_hash("Text cũ")}
        },
    )

    assert sync["text_hash"] == text_hash("Text mới")
    assert sync["audio_hash"] == text_hash("Text cũ")
    assert sync["audio_stale"] is True
    assert sync["video_stale"] is True
    assert sync["ready_to_render"] is False


def test_compute_frame_sync_reuses_valid_segment_when_inputs_match():
    old_sync = {
        "image_hash": "7601dee6d4d13de3",
        "render_hash": "render-a",
        "segment_path": "render_work/seg_00000.mp4",
        "segment_valid": True,
    }
    sync = compute_frame_sync(
        text="Xin chào",
        image_path="frame.png",
        video_reup_path="",
        pipeline_state={
            "tts": {"audio_path": "tts/frame.mp3", "source_hash": text_hash("Xin chào")},
            "sync": old_sync,
        },
        segment_exists=True,
        render_hash="render-a",
    )

    assert sync["audio_stale"] is False
    assert sync["video_stale"] is False
    assert sync["segment_valid"] is True


def test_compute_frame_sync_invalidates_segment_when_render_settings_change():
    sync = compute_frame_sync(
        text="Xin chào",
        image_path="frame.png",
        video_reup_path="",
        pipeline_state={
            "tts": {"audio_path": "tts/frame.mp3", "source_hash": text_hash("Xin chào")},
            "sync": {
                "image_hash": "old",
                "render_hash": "render-a",
                "segment_path": "render_work/seg_00000.mp4",
                "segment_valid": True,
            },
        },
        segment_exists=True,
        render_hash="render-b",
    )

    assert sync["video_stale"] is True
    assert sync["segment_valid"] is False


def test_zoom_center_changes_invalidates_segment():
    old_sync = {
        "image_hash": "7601dee6d4d13de3",
        "render_hash": "render-a",
        "zoom_center_hash": zoom_center_hash((0.5, 0.38)),
        "segment_path": "render_work/seg_00000.mp4",
        "segment_valid": True,
    }
    sync = compute_frame_sync(
        text="Xin chào",
        image_path="frame.png",
        video_reup_path="",
        pipeline_state={
            "tts": {"audio_path": "tts/frame.mp3", "source_hash": text_hash("Xin chào")},
            "sync": old_sync,
        },
        segment_exists=True,
        render_hash="render-a",
        zoom_center_hash=zoom_center_hash((0.5, 0.50)),  # changed!
    )
    assert sync["video_stale"] is True, "zoom center change should mark stale"
    assert sync["segment_valid"] is False


def test_zoom_center_no_change_keeps_segment_valid():
    old_sync = {
        "image_hash": "7601dee6d4d13de3",
        "render_hash": "render-a",
        "zoom_center_hash": zoom_center_hash((0.5, 0.38)),
        "segment_path": "render_work/seg_00000.mp4",
        "segment_valid": True,
    }
    sync = compute_frame_sync(
        text="Xin chào",
        image_path="frame.png",
        video_reup_path="",
        pipeline_state={
            "tts": {"audio_path": "tts/frame.mp3", "source_hash": text_hash("Xin chào")},
            "sync": old_sync,
        },
        segment_exists=True,
        render_hash="render-a",
        zoom_center_hash=zoom_center_hash((0.5, 0.38)),  # same as before
    )
    assert sync["video_stale"] is False
    assert sync["segment_valid"] is True


def test_zoom_center_none_does_not_invalidate():
    """First render (zoom_center_hash='') should not mark stale vs stored zoom_center_hash."""
    old_sync = {
        "image_hash": "7601dee6d4d13de3",
        "render_hash": "render-a",
        "zoom_center_hash": zoom_center_hash((0.5, 0.38)),
        "segment_path": "render_work/seg_00000.mp4",
        "segment_valid": True,
    }
    sync = compute_frame_sync(
        text="Xin chào",
        image_path="frame.png",
        video_reup_path="",
        pipeline_state={
            "tts": {"audio_path": "tts/frame.mp3", "source_hash": text_hash("Xin chào")},
            "sync": old_sync,
        },
        segment_exists=True,
        render_hash="render-a",
        zoom_center_hash="",  # not computed / draft mode
    )
    assert sync["video_stale"] is False, "empty zoom_center_hash should not invalidate"
    assert sync["segment_valid"] is True
