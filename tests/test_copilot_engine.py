import os
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app_backend.copilot_engine.browser_service import (
    CopilotBrowserError,
    CopilotBrowserService,
    CopilotLoginRequired,
    clean_response,
)
from app_backend.copilot_engine.client import BuiltinCopilotClient, BuiltinCopilotClientPool
from app_backend.copilot_engine.server import create_app
from app_backend.copilot_engine.service import (
    CopilotEngine,
    compose_messages_prompt,
    prepare_messages_for_copilot,
)


class FakeCopilotEngine(CopilotEngine):
    def __init__(self):
        super().__init__()
        self.prompts = []
        self.models = []

    def _sync_send_to_copilot(self, prompt: str, model: str, *, attachment_paths=None) -> str:
        self.prompts.append(prompt)
        self.models.append(model)
        return "ok-from-copilot"


def test_copilot_models_endpoint():
    client = TestClient(create_app())
    response = client.get("/v1/models")
    assert response.status_code == 200
    model_ids = {item["id"] for item in response.json()["data"]}
    assert model_ids == {"copilot"}


def test_compose_messages_prompt_uses_full_messages():
    prompt = compose_messages_prompt(
        [
            {"role": "system", "content": "B\u1ea1n l\u00e0 writer."},
            {"role": "user", "content": "Context c\u0169"},
            {"role": "assistant", "content": "\u0110\u00e3 hi\u1ec3u"},
            {"role": "user", "content": "Vi\u1ebft \u0111o\u1ea1n m\u1edbi"},
        ]
    )
    assert "System instructions" in prompt
    assert "B\u1ea1n l\u00e0 writer." in prompt
    assert "Context c\u0169" in prompt
    assert "\u0110\u00e3 hi\u1ec3u" in prompt
    assert "Vi\u1ebft \u0111o\u1ea1n m\u1edbi" in prompt


def test_prepare_messages_extracts_image_url_to_attachment():
    prepared = prepare_messages_for_copilot(
        [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "\u0110\u1ecdc \u1ea3nh n\u00e0y"},
                    {
                        "type": "image_url",
                        "image_url": {"url": "data:image/png;base64,iVBORw0KGgo="},
                    },
                ],
            }
        ]
    )
    try:
        assert "\u0110\u1ecdc \u1ea3nh n\u00e0y" in prepared["prompt"]
        assert "[image_url]" not in prepared["prompt"]
        assert len(prepared["attachment_paths"]) == 1
    finally:
        for path in prepared["attachment_paths"]:
            os.unlink(path)


def test_prepare_messages_extracts_file_url_to_attachment():
    prepared = prepare_messages_for_copilot(
        [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "\u0110\u1ecdc file n\u00e0y"},
                    {
                        "type": "file_url",
                        "file_url": {"url": "data:text/plain;base64,SGVsbG8="},
                    },
                ],
            }
        ]
    )
    try:
        assert "\u0110\u1ecdc file n\u00e0y" in prepared["prompt"]
        assert len(prepared["attachment_paths"]) == 1
        assert prepared["attachment_paths"][0].endswith(".txt")
    finally:
        for path in prepared["attachment_paths"]:
            os.unlink(path)


def test_copilot_chat_completions_uses_full_prompt():
    engine = FakeCopilotEngine()
    client = TestClient(create_app(engine))
    response = client.post(
        "/v1/chat/completions",
        json={
            "model": "copilot",
            "messages": [
                {"role": "system", "content": "System A"},
                {"role": "user", "content": "First context"},
                {"role": "assistant", "content": "Assistant context"},
                {"role": "user", "content": "Final request"},
            ],
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["model"] == "copilot"
    assert body["choices"][0]["message"]["content"] == "ok-from-copilot"
    assert engine.models == ["copilot"]
    assert "System A" in engine.prompts[0]
    assert "First context" in engine.prompts[0]
    assert "Assistant context" in engine.prompts[0]
    assert "Final request" in engine.prompts[0]


def test_copilot_chat_completions_rejects_unknown_model():
    client = TestClient(create_app())
    response = client.post(
        "/v1/chat/completions",
        json={"model": "other", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert response.status_code == 400
    assert "kh\u00f4ng h\u1ed7 tr\u1ee3" in response.json()["detail"]


def test_copilot_chat_completions_rejects_oversized_prompt():
    client = TestClient(create_app())
    response = client.post(
        "/v1/chat/completions",
        json={"model": "copilot", "messages": [{"role": "user", "content": "x" * 60001}]},
    )
    assert response.status_code == 400
    assert "v\u01b0\u1ee3t qu\u00e1" in response.json()["detail"]


def test_clean_response_removes_copilot_artifacts():
    text = clean_response("Copilot said:\nCopilot\nN\u1ed9i dung [1]\n")
    assert text == "N\u1ed9i dung"


def test_builtin_copilot_client_routes_stage_pool_to_dedicated_client(monkeypatch):
    import app_backend.copilot_engine.client as client_module

    class FakeStageClient:
        profile_dir = "stage-profile"

        def post_json(self, endpoint, payload):
            return {"endpoint": endpoint, "profile": self.profile_dir, "payload": payload}

    captured = {}

    def fake_stage_pool_client(stage_pool, **kwargs):
        captured["stage_pool"] = stage_pool
        captured["kwargs"] = kwargs
        return FakeStageClient()

    monkeypatch.setattr(client_module, "_stage_pool_client", fake_stage_pool_client)
    client = BuiltinCopilotClient(timeout_sec=5, login_email="a", login_password="b")

    result = client.post_json(
        "/chat/completions",
        {
            "_mk_stage_pool": {
                "stage": "writer",
                "pool_key": "narration:writer",
                "browser_visible": False,
            },
            "messages": [],
        },
    )

    assert result["profile"] == "stage-profile"
    assert result["payload"] == {"messages": []}
    assert captured["stage_pool"]["pool_key"] == "narration:writer"
    assert captured["kwargs"]["login_email"] == "a"


def test_builtin_copilot_pool_allows_large_pool_size():
    pool = BuiltinCopilotClientPool(pool_size=10)
    try:
        assert pool.pool_size == 10
        assert len(pool._clients) == 10
    finally:
        pool.close()


def test_builtin_copilot_pool_acquire_release_waits_for_available_client():
    pool = BuiltinCopilotClientPool(pool_size=1, timeout_sec=5)
    calls = []

    def slow_post(endpoint, payload):
        calls.append(payload["id"])
        time.sleep(0.05)
        return {"choices": [{"message": {"content": payload["id"]}}]}

    pool._clients[0].post_json = slow_post
    results = []

    def run_request(request_id):
        result = pool.post_json("/chat/completions", {"id": request_id})
        results.append(result["choices"][0]["message"]["content"])

    try:
        threads = [threading.Thread(target=run_request, args=(str(index),)) for index in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    finally:
        pool.close()

    assert sorted(calls) == ["0", "1"]
    assert sorted(results) == ["0", "1"]


def test_wait_for_response_ignores_non_json_interim_text_for_json_prompt(monkeypatch):
    service = CopilotBrowserService(headless=False)
    states = iter(
        [
            {"last_bot_text": "Lining things up", "is_generating": True},
            {"last_bot_text": "Lining things up", "is_generating": False},
            {"last_bot_text": '{"caption":"ok"}', "is_generating": False},
            {"last_bot_text": '{"caption":"ok"}', "is_generating": False},
        ]
    )
    ticks = [0.0]

    def fake_state(_prompt=""):
        try:
            return next(states)
        except StopIteration:
            return {"last_bot_text": '{"caption":"ok"}', "is_generating": False}

    monkeypatch.setattr(service, "_conversation_state", fake_state)

    def fake_sleep(seconds):
        ticks[0] += seconds

    monkeypatch.setattr("app_backend.copilot_engine.browser_service.time.sleep", fake_sleep)
    monkeypatch.setattr("app_backend.copilot_engine.browser_service.time.time", lambda: ticks[0])

    response = service._wait_for_response("Return a JSON object", "", 30)
    assert response == '{"caption":"ok"}'


def test_wait_for_response_accepts_json_inside_markdown(monkeypatch):
    service = CopilotBrowserService(headless=False)
    states = iter(
        [
            {"last_bot_text": '```json\n{"caption":"ok"}\n```', "is_generating": False},
            {"last_bot_text": '```json\n{"caption":"ok"}\n```', "is_generating": False},
        ]
    )
    ticks = [0.0]

    def fake_state(_prompt=""):
        try:
            return next(states)
        except StopIteration:
            return {"last_bot_text": '```json\n{"caption":"ok"}\n```', "is_generating": False}

    monkeypatch.setattr(service, "_conversation_state", fake_state)
    monkeypatch.setattr(
        "app_backend.copilot_engine.browser_service.time.sleep",
        lambda s: ticks.__setitem__(0, ticks[0] + s),
    )
    monkeypatch.setattr("app_backend.copilot_engine.browser_service.time.time", lambda: ticks[0])

    response = service._wait_for_response("Return a JSON object", "", 30)
    assert response == '```json\n{"caption":"ok"}\n```'


def test_wait_for_response_times_out_when_browser_has_no_progress(monkeypatch):
    service = CopilotBrowserService(headless=False)
    ticks = [0.0]

    monkeypatch.setattr(service, "_conversation_state", lambda _prompt="": {})
    monkeypatch.setattr(service, "_scroll_to_bottom", lambda: None)
    monkeypatch.setattr(
        "app_backend.copilot_engine.browser_service.time.sleep",
        lambda seconds: ticks.__setitem__(0, ticks[0] + seconds),
    )
    monkeypatch.setattr("app_backend.copilot_engine.browser_service.time.time", lambda: ticks[0])

    with pytest.raises(CopilotBrowserError, match="treo"):
        service._wait_for_response("prompt", "", 300)

    assert ticks[0] < 90


def test_attach_file_raises_when_upload_control_missing():
    class _Page:
        def query_selector(self, selector: str):
            return None

        def expect_file_chooser(self, timeout=3000):
            raise RuntimeError("no chooser")

    service = CopilotBrowserService(headless=False)
    service._page = _Page()

    with pytest.raises(CopilotBrowserError, match="upload file"):
        service._attach_file("missing.png")


def test_copilot_wait_for_chat_ready_attempts_auto_login_without_login_url(monkeypatch):
    class _Page:
        url = "https://m365.cloud.microsoft/chat/"

    service = CopilotBrowserService(headless=True)
    service._page = _Page()
    attempts = {"count": 0}

    def fake_find(_selectors):
        return object() if attempts["count"] >= 1 else None

    def fake_login():
        attempts["count"] += 1
        return True

    monkeypatch.setattr(service, "_find_first_visible", fake_find)
    monkeypatch.setattr(service, "_try_auto_login", fake_login)
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)

    service._wait_for_chat_ready()

    assert attempts["count"] == 1


def test_copilot_wait_for_chat_ready_does_not_fail_fast_on_login_url(monkeypatch):
    class _Page:
        url = "https://login.microsoftonline.com/common/oauth2/v2.0/authorize"

    service = CopilotBrowserService(headless=True)
    service._page = _Page()
    ticks = [0.0]
    attempts = {"count": 0}

    monkeypatch.setattr(service, "_find_first_visible", lambda _selectors: None)
    monkeypatch.setattr(
        service,
        "_try_auto_login",
        lambda: attempts.__setitem__("count", attempts["count"] + 1) or False,
    )
    monkeypatch.setattr(
        "app_backend.copilot_engine.browser_service.time.time",
        lambda: ticks[0],
    )
    monkeypatch.setattr(
        "app_backend.copilot_engine.browser_service.time.sleep",
        lambda seconds: ticks.__setitem__(0, ticks[0] + seconds),
    )

    with pytest.raises(CopilotLoginRequired):
        service._wait_for_chat_ready()

    assert attempts["count"] == 45
    assert ticks[0] == 45.0


def test_browser_service_resets_profile_once_after_login_required(monkeypatch, tmp_path):
    monkeypatch.setenv("TEMP", str(tmp_path))
    profile_dir = tmp_path / "mk-studio-copilot" / "copilot-profile"
    profile_dir.mkdir(parents=True)
    (profile_dir / "stale.txt").write_text("stale", encoding="utf-8")
    service = CopilotBrowserService(user_data_dir=str(profile_dir), headless=True)
    launches = {"count": 0}

    def fake_launch_context():
        launches["count"] += 1
        Path(service.user_data_dir).mkdir(parents=True, exist_ok=True)
        service._page = object()

    def fake_wait_for_chat_ready():
        if launches["count"] == 1:
            raise CopilotLoginRequired("profile kẹt")

    monkeypatch.setattr(service, "_launch_context", fake_launch_context)
    monkeypatch.setattr(service, "_navigate_to_copilot", lambda: None)
    monkeypatch.setattr(service, "_wait_for_chat_ready", fake_wait_for_chat_ready)
    monkeypatch.setattr(service, "_recover_page", lambda: None)
    monkeypatch.setattr(service, "stop", lambda: None)

    service._start_locked()

    assert launches["count"] == 2
    assert not (profile_dir / "stale.txt").exists()
    assert service.ready is True


def test_browser_service_retries_profile_reset_when_windows_keeps_lock(monkeypatch, tmp_path):
    monkeypatch.setenv("TEMP", str(tmp_path))
    profile_dir = tmp_path / "mk-studio-copilot" / "copilot-profile"
    profile_dir.mkdir(parents=True)
    service = CopilotBrowserService(user_data_dir=str(profile_dir), headless=True)
    calls = {"count": 0}

    def flaky_rmtree(path, onerror=None):
        calls["count"] += 1
        if calls["count"] == 1:
            raise PermissionError("locked")
        assert onerror is not None
        profile_dir.rmdir()

    monkeypatch.setattr("app_backend.copilot_engine.browser_service.shutil.rmtree", flaky_rmtree)
    monkeypatch.setattr("app_backend.copilot_engine.browser_service.time.sleep", lambda _seconds: None)
    monkeypatch.setattr(service, "stop", lambda: None)

    assert service._reset_profile_after_login_failure() is True
    assert calls["count"] == 2


def test_browser_service_allows_narration_pipeline_profile_reset(tmp_path):
    profile_dir = tmp_path / ".narration_pipeline" / "profiles" / "summary" / "acc_1234"
    profile_dir.mkdir(parents=True)
    service = CopilotBrowserService(user_data_dir=str(profile_dir), headless=True)

    assert service._profile_reset_allowed(profile_dir) is True


def test_browser_service_refuses_unscoped_profile_reset(tmp_path):
    profile_dir = tmp_path / "unrelated-profile"
    profile_dir.mkdir()
    service = CopilotBrowserService(user_data_dir=str(profile_dir), headless=True)

    assert service._profile_reset_allowed(profile_dir) is False


def test_browser_service_auto_login_fills_email_then_password(monkeypatch):
    filled: list[str] = []

    class _Element:
        def __init__(self, name: str):
            self.name = name

        def fill(self, value: str):
            filled.append(f"{self.name}:{value}")

        def click(self):
            filled.append(f"click:{self.name}")

        def is_visible(self):
            return True

    class _Locator:
        def inner_text(self, timeout=1000):
            return ""

    class _Page:
        def locator(self, selector: str):
            return _Locator()

        def wait_for_load_state(self, *_args, **_kwargs):
            return None

    service = CopilotBrowserService(headless=False)
    service.login_email = "user@example.com"
    service.login_password = "secret"
    service._page = _Page()
    elements = {
        "email": _Element("email"),
        "password": _Element("password"),
        "next": _Element("next"),
    }

    def fake_find(selectors):
        joined = " ".join(selectors)
        if "loginfmt" in joined:
            return elements.pop("email", None)
        if "passwd" in joined:
            return elements.pop("password", None)
        if "idSIButton9" in joined:
            return elements["next"]
        return None

    monkeypatch.setattr(service, "_find_first_visible", fake_find)

    assert service._try_auto_login() is True
    assert filled == ["email:user@example.com", "click:next", "password:secret", "click:next"]
