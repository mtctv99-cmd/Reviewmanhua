import pytest
from app_backend.narration.tools.critic_tool import CriticTool
from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.models import DirectorPlan, Evidence


class MockCriticRouter:
    def complete(self, messages, profile):
        # Verify DirectorPlan block xuất hiện trong prompt
        user_msg = messages[-1].text
        assert "DIRECTOR PLAN" in user_msg, "Critic không nhận được DIRECTOR PLAN"
        assert "climax" in user_msg, "story_function không xuất hiện trong prompt"

        class Result:
            text = '{"score": 4.0, "issues": ["lệch chỉ đạo: Director yêu cầu climax nhưng viết như setup"]}'

        return Result()


@pytest.mark.asyncio
async def test_critic_receives_director_plan_in_prompt():
    router = MockCriticRouter()
    tool = CriticTool(
        router,
        CallProfile(call_site="critic"),
        CallProfile(call_site="repair"),
        threshold=7.0,
    )

    ev = Evidence(
        frame_index=1,
        visual_event="Lâm Động vung kiếm",
        ocr_typed=[{"type": "dialogue", "text": "Chết đi!"}],
    )
    dp = DirectorPlan(
        story_function="climax",
        beat="Lâm Động đấm mạnh vào mặt",
        must_mention=["vung kiếm"],
        must_keep_ocr=["Chết đi!"],
        writer_intent="câu ngắn, dồn dập, giữ nguyên thoại",
    )

    # Text không khớp Director Plan — nên bị chấm thấp
    text = "Lâm Động đứng đó yên lặng nhìn lên bầu trời xa xăm."
    report = await tool.review(1, text, evidence=ev, ocr_text="Chết đi!", director_plan=dp)

    assert report.score < 7.0
    assert any(
        "chỉ đạo" in i.lower() or "lệch" in i.lower() or "climax" in i.lower()
        for i in report.issues
    ), f"Expected director plan violation in issues, got: {report.issues}"
