from app_backend.services.review_agent import EvidenceCritic, EvidenceLink, ScriptSegment


def test_evidence_critic_detects_forbidden_phrase_and_missing_evidence():
    critic = EvidenceCritic()
    segment = ScriptSegment(
        segment_id="seg-1",
        scene_id="scene-1",
        frames=[1, 2],
        text_tts="Trong frame này Lâm Phong bước vào đại sảnh. Cánh cửa đóng sầm.",
        evidence_links=[
            EvidenceLink(
                sentence_index=0,
                frame=1,
                reason="dựa trên scene outline",
            )
        ],
    )

    report = critic.review(segments=[segment])

    assert report.passed is False
    assert report.score == 0.0
    issue_types = [issue.type for issue in report.issues]
    assert "forbidden_phrase" in issue_types


def test_evidence_critic_fails_on_missing_evidence_links():
    critic = EvidenceCritic()
    segment = ScriptSegment(
        segment_id="seg-2",
        scene_id="scene-2",
        frames=[5],
        text_tts="Bí mật vẫn chưa được tiết lộ.",
        evidence_links=[],
    )

    report = critic.review(segments=[segment])

    assert report.passed is False
    assert report.score == 0.0
    issue_types = [issue.type for issue in report.issues]
    assert "missing_evidence" in issue_types


def test_evidence_critic_fails_on_fallback_text():
    critic = EvidenceCritic()
    segment = ScriptSegment(
        segment_id="seg-3",
        scene_id="scene-3",
        frames=[1],
        text_tts="Đang tiếp tục diễn biến của câu chuyện.",
        evidence_links=[
            EvidenceLink(sentence_index=0, frame=1, reason="test"),
        ],
    )

    report = critic.review(segments=[segment])

    assert report.passed is False
    issue_types = [issue.type for issue in report.issues]
    assert "fallback_text" in issue_types


def test_evidence_critic_passes_clean_script_with_evidence_links():
    critic = EvidenceCritic()
    segment = ScriptSegment(
        segment_id="seg-clean",
        scene_id="scene-clean",
        frames=[1, 2],
        text_tts="Mạch truyện chuyển sang chi tiết quan trọng tiếp theo. Đối thủ xuất hiện khiến không khí căng lên.",
        evidence_links=[
            EvidenceLink(sentence_index=0, frame=1, reason="scene outline"),
            EvidenceLink(sentence_index=1, frame=2, reason="scene outline"),
        ],
    )

    report = critic.review(segments=[segment])

    assert report.passed is True
    assert report.score >= 0.9
    assert all(issue.severity != "high" for issue in report.issues)
