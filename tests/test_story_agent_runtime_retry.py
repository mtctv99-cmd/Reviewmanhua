import importlib.util
import logging
import sys
import types
from pathlib import Path


def _load_story_agent_runtime():
    class AIProviderError(Exception):
        def __init__(self, message, error_code=None, retryable=False):
            super().__init__(message)
            self.error_code = error_code
            self.retryable = retryable

    stub_modules = {
        "app_backend": types.ModuleType("app_backend"),
        "app_backend.adapters": types.ModuleType("app_backend.adapters"),
        "app_backend.adapters.ai": types.ModuleType("app_backend.adapters.ai"),
        "app_backend.adapters.ai.openai_compatible_adapter": types.ModuleType(
            "app_backend.adapters.ai.openai_compatible_adapter"
        ),
        "app_backend.core": types.ModuleType("app_backend.core"),
        "app_backend.core.project_manager": types.ModuleType("app_backend.core.project_manager"),
        "app_backend.core.story_context_service": types.ModuleType(
            "app_backend.core.story_context_service"
        ),
        "app_backend.core.ports": types.ModuleType("app_backend.core.ports"),
        "app_backend.core.ports.ai_ports": types.ModuleType("app_backend.core.ports.ai_ports"),
    }
    stub_modules["app_backend.adapters.ai.openai_compatible_adapter"].AIProviderError = (
        AIProviderError
    )
    stub_modules["app_backend.adapters.ai.openai_compatible_adapter"].OpenAICompatibleClient = (
        object
    )
    stub_modules["app_backend.core.project_manager"].ProjectManager = object
    stub_modules["app_backend.core.story_context_service"].StoryContextService = object
    stub_modules["app_backend.core.ports.ai_ports"].EmbeddingModelPort = object
    previous_modules = {name: sys.modules.get(name) for name in stub_modules}
    sys.modules.update(stub_modules)
    try:
        path = Path(__file__).resolve().parents[1] / "app_backend/services/story_agent_runtime.py"
        spec = importlib.util.spec_from_file_location("story_agent_runtime_under_test", path)
        module = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(module)
        return module.StoryAgentRuntime
    finally:
        for name, previous in previous_modules.items():
            if previous is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = previous


def test_process_single_frame_retries_failed_result(monkeypatch):
    StoryAgentRuntime = _load_story_agent_runtime()
    runtime = object.__new__(StoryAgentRuntime)
    runtime.runtime = {"frame_error_retry_attempts": 3}
    runtime.logger = logging.getLogger("test.story_agent_runtime_retry")
    states = []

    def mark_frame_state(row_index, state):
        states.append((row_index, dict(state)))

    attempts = {"count": 0}
    force_values = []

    def process_single_frame(**kwargs):
        attempts["count"] += 1
        force_values.append(kwargs.get("force"))
        if attempts["count"] < 4:
            error = f"boom-{attempts['count']}"
            return {
                "row_index": 0,
                "status": "failed",
                "caption": "",
                "text": "",
                "error": error,
                "pipeline_state": {"status": "failed", "error": error},
                "used_skills": [],
            }
        return {
            "row_index": 0,
            "status": "completed",
            "caption": "ok",
            "text": "ok",
            "pipeline_state": {"status": "completed", "caption": "ok"},
            "used_skills": ["story_narration_writer"],
        }

    monkeypatch.setattr(runtime, "_mark_frame_state", mark_frame_state)
    monkeypatch.setattr(runtime, "_process_single_frame", process_single_frame)

    result = runtime._process_single_frame_with_retry(
        row_index=0,
        rows=[("image.png", "", "")],
        story_runtime={"story_id": "s1", "story_name": "Story", "project_uid": "p1"},
        force=False,
    )

    assert attempts["count"] == 4
    assert result["status"] == "completed"
    assert result["attempt"] == 4
    assert result["max_attempts"] == 4
    assert result["retry_attempt"] == 3
    assert result["max_retry_attempts"] == 3
    assert result["retry_errors"] == ["boom-1", "boom-2", "boom-3"]
    assert result["pipeline_state"]["attempt"] == 4
    assert result["pipeline_state"]["retry_attempt"] == 3
    assert force_values == [False, True, True, True]
    assert any(state.get("status") == "retrying" for _row, state in states)


def test_process_single_frame_retries_needs_review_final_check(monkeypatch):
    StoryAgentRuntime = _load_story_agent_runtime()
    runtime = object.__new__(StoryAgentRuntime)
    runtime.runtime = {"frame_error_retry_attempts": 2}
    runtime.logger = logging.getLogger("test.story_agent_runtime_retry")
    states = []
    attempts = {"count": 0}

    def mark_frame_state(row_index, state):
        states.append((row_index, dict(state)))

    def process_single_frame(**_kwargs):
        attempts["count"] += 1
        if attempts["count"] == 1:
            return {
                "row_index": 0,
                "status": "needs_review",
                "caption": "bad",
                "text": "bad",
                "error": "final_check_failed",
                "pipeline_state": {"status": "needs_review", "error": "final_check_failed"},
                "used_skills": ["final_check"],
            }
        return {
            "row_index": 0,
            "status": "completed",
            "caption": "ok",
            "text": "ok",
            "pipeline_state": {"status": "completed", "caption": "ok"},
            "used_skills": ["story_narration_writer"],
        }

    monkeypatch.setattr(runtime, "_mark_frame_state", mark_frame_state)
    monkeypatch.setattr(runtime, "_process_single_frame", process_single_frame)

    result = runtime._process_single_frame_with_retry(
        row_index=0,
        rows=[("image.png", "", "")],
        story_runtime={"story_id": "s1", "story_name": "Story", "project_uid": "p1"},
        force=False,
    )

    assert attempts["count"] == 2
    assert result["status"] == "completed"
    assert result["retry_errors"] == ["final_check_failed"]
    assert any(state.get("status") == "retrying" for _row, state in states)


def test_process_single_frame_retries_rate_limit_after_wait(monkeypatch):
    StoryAgentRuntime = _load_story_agent_runtime()
    assert StoryAgentRuntime._frame_error_should_retry(
        "Provider temporary error: 429 endpoint=/chat/completions | "
        "Provider request failed: 404 endpoint=/models/gh/gpt-5-mini:generateContent"
    )
    runtime = object.__new__(StoryAgentRuntime)
    runtime.runtime = {
        "frame_error_retry_attempts": 3,
        "provider_retry_wait_sec": 0,
        "provider_retry_max_wait_sec": 0,
    }
    runtime.logger = logging.getLogger("test.story_agent_runtime_retry")

    attempts = {"count": 0}

    def mark_frame_state(_row_index, _state):
        return None

    def process_single_frame(**_kwargs):
        attempts["count"] += 1
        if attempts["count"] < 4:
            error = "Provider temporary error: 429 endpoint=/chat/completions"
            return {
                "row_index": 0,
                "status": "failed",
                "caption": "",
                "text": "",
                "error": error,
                "pipeline_state": {"status": "failed", "error": error},
                "used_skills": [],
            }
        return {
            "row_index": 0,
            "status": "completed",
            "caption": "ok",
            "text": "ok",
            "pipeline_state": {"status": "completed", "caption": "ok"},
            "used_skills": ["story_narration_writer"],
        }

    monkeypatch.setattr(runtime, "_mark_frame_state", mark_frame_state)
    monkeypatch.setattr(runtime, "_process_single_frame", process_single_frame)

    result = runtime._process_single_frame_with_retry(
        row_index=0,
        rows=[("image.png", "", "")],
        story_runtime={"story_id": "s1", "story_name": "Story", "project_uid": "p1"},
        force=False,
    )

    assert attempts["count"] == 4
    assert result["status"] == "completed"
    assert result["attempt"] == 4
    assert result["retry_attempt"] == 3
    assert result["retry_errors"] == [
        "Provider temporary error: 429 endpoint=/chat/completions",
        "Provider temporary error: 429 endpoint=/chat/completions",
        "Provider temporary error: 429 endpoint=/chat/completions",
    ]


def test_process_single_frame_does_not_retry_permanent_provider_error(monkeypatch):
    StoryAgentRuntime = _load_story_agent_runtime()
    assert not StoryAgentRuntime._frame_error_should_retry(
        "Provider request failed: 404 endpoint=/models/gh/gpt-5-mini:generateContent"
    )
    runtime = object.__new__(StoryAgentRuntime)
    runtime.runtime = {"provider_retry_wait_sec": 0, "provider_retry_max_wait_sec": 0}
    runtime.logger = logging.getLogger("test.story_agent_runtime_retry")

    attempts = {"count": 0}

    def mark_frame_state(_row_index, _state):
        return None

    def process_single_frame(**_kwargs):
        attempts["count"] += 1
        error = "Provider request failed: 404 endpoint=/models/gh/gpt-5-mini:generateContent"
        return {
            "row_index": 0,
            "status": "failed",
            "caption": "",
            "text": "",
            "error": error,
            "error_code": "http_404",
            "pipeline_state": {"status": "failed", "error": error, "error_code": "http_404"},
            "used_skills": [],
        }

    monkeypatch.setattr(runtime, "_mark_frame_state", mark_frame_state)
    monkeypatch.setattr(runtime, "_process_single_frame", process_single_frame)

    result = runtime._process_single_frame_with_retry(
        row_index=0,
        rows=[("image.png", "", "")],
        story_runtime={"story_id": "s1", "story_name": "Story", "project_uid": "p1"},
        force=False,
    )

    assert attempts["count"] == 1
    assert result["status"] == "failed"
    assert result["provider_blocked"] is True
    assert result["attempt"] == 1
    assert result["retry_errors"] == [
        "Provider request failed: 404 endpoint=/models/gh/gpt-5-mini:generateContent"
    ]


def test_process_single_frame_does_not_retry_unsupported_model_400(monkeypatch):
    StoryAgentRuntime = _load_story_agent_runtime()
    error = (
        "Provider request failed: 400 endpoint=/chat/completions "
        '{"error":{"message":"[codex/gpt-5.1-codex] [400]: '
        "The 'gpt-5.1-codex' model is not supported when using Codex "
        'with a ChatGPT account"}} model=cx/gpt-5.1-codex'
    )
    assert not StoryAgentRuntime._frame_error_should_retry(error)
    runtime = object.__new__(StoryAgentRuntime)
    runtime.runtime = {"provider_retry_wait_sec": 0, "provider_retry_max_wait_sec": 0}
    runtime.logger = logging.getLogger("test.story_agent_runtime_retry")

    attempts = {"count": 0}

    def mark_frame_state(_row_index, _state):
        return None

    def process_single_frame(**_kwargs):
        attempts["count"] += 1
        return {
            "row_index": 32,
            "status": "failed",
            "caption": "",
            "text": "",
            "error": error,
            "error_code": "http_400",
            "pipeline_state": {"status": "failed", "error": error, "error_code": "http_400"},
            "used_skills": [],
        }

    monkeypatch.setattr(runtime, "_mark_frame_state", mark_frame_state)
    monkeypatch.setattr(runtime, "_process_single_frame", process_single_frame)

    result = runtime._process_single_frame_with_retry(
        row_index=32,
        rows=[("image.png", "", "")],
        story_runtime={"story_id": "s1", "story_name": "Story", "project_uid": "p1"},
        force=False,
    )

    assert attempts["count"] == 1
    assert result["status"] == "failed"
    assert result["provider_blocked"] is True
    assert "model/request" in result["provider_blocked_message"]
    assert result["attempt"] == 1
    assert result["retry_errors"] == [error]


def test_batch_stops_after_provider_blocking_error(monkeypatch):
    StoryAgentRuntime = _load_story_agent_runtime()
    runtime = object.__new__(StoryAgentRuntime)
    runtime.runtime = {}
    runtime.logger = logging.getLogger("test.story_agent_runtime_retry")

    class FakeProjectManager:
        def get_project_data(self):
            return [
                ("frame-0.png", "", ""),
                ("frame-1.png", "", ""),
                ("frame-2.png", "", ""),
            ]

        def get_pipeline_settings(self):
            return {"agent_runtime_state": {"ok": True}}

    calls = {"count": 0}
    finalize_calls = {"count": 0}
    progress_events = []

    def process_single_frame_with_retry(**kwargs):
        calls["count"] += 1
        error = "Provider temporary error: 429 endpoint=/chat/completions"
        return {
            "row_index": kwargs["row_index"],
            "status": "failed",
            "caption": "",
            "text": "",
            "error": error,
            "provider_blocked": True,
            "provider_blocked_message": "Provider AI đang bị giới hạn lượt gọi/quota.",
            "pipeline_state": {
                "status": "failed",
                "error": error,
                "provider_blocked": True,
            },
            "used_skills": [],
        }

    runtime.project_manager = FakeProjectManager()
    monkeypatch.setattr(
        runtime,
        "_ensure_story_binding",
        lambda: {"story_id": "s1", "story_name": "Story", "project_uid": "p1"},
    )
    monkeypatch.setattr(runtime, "_ensure_character_registry", lambda **_kwargs: {})
    monkeypatch.setattr(
        runtime, "_process_single_frame_with_retry", process_single_frame_with_retry
    )
    monkeypatch.setattr(runtime, "_load_working_state", lambda: {})
    monkeypatch.setattr(
        runtime,
        "_finalize_chapter_script",
        lambda _state: finalize_calls.__setitem__("count", finalize_calls["count"] + 1),
    )

    result = runtime.run_batch(
        force=False,
        progress_callback=lambda message, percent, detail=None: progress_events.append(
            (message, percent, detail)
        ),
    )

    assert calls["count"] == 1
    assert result["status"] == "failed"
    assert result["provider_blocked"] is True
    assert result["summary"]["failed"] == 1
    assert result["summary"]["cancelled"] == 2
    assert result["summary"]["provider_blocked"] is True
    assert finalize_calls["count"] == 0
    assert progress_events[-1][2]["stage"] == "provider_blocked"


def test_batch_ignores_legacy_registry_provider_block(monkeypatch):
    StoryAgentRuntime = _load_story_agent_runtime()
    runtime = object.__new__(StoryAgentRuntime)
    runtime.runtime = {}
    runtime.logger = logging.getLogger("test.story_agent_runtime_retry")

    class FakeProjectManager:
        def get_project_data(self):
            return [("frame-0.png", "", ""), ("frame-1.png", "", "")]

        def get_pipeline_settings(self):
            return {"agent_runtime_state": {}}

    calls = {"frames": 0}
    finalize_calls = {"count": 0}
    progress_events = []

    runtime.project_manager = FakeProjectManager()
    monkeypatch.setattr(
        runtime,
        "_ensure_story_binding",
        lambda: {"story_id": "s1", "story_name": "Story", "project_uid": "p1"},
    )
    monkeypatch.setattr(
        runtime,
        "_ensure_character_registry",
        lambda **_kwargs: {
            "error_code": "http_429",
            "notes": "Provider temporary error: 429 endpoint=/chat/completions",
            "provider_blocked": True,
            "provider_blocked_message": "Provider AI đang bị giới hạn lượt gọi/quota.",
        },
    )
    monkeypatch.setattr(
        runtime,
        "_process_single_frame_with_retry",
        lambda **kwargs: (
            calls.__setitem__("frames", calls["frames"] + 1)
            or {
                "row_index": kwargs["row_index"],
                "status": "completed",
                "caption": "ok",
                "text": "ok",
                "pipeline_state": {"status": "completed", "caption": "ok"},
                "used_skills": ["story_narration_writer"],
            }
        ),
    )
    monkeypatch.setattr(runtime, "_load_working_state", lambda: {})
    monkeypatch.setattr(
        runtime,
        "_finalize_chapter_script",
        lambda _state: finalize_calls.__setitem__("count", finalize_calls["count"] + 1),
    )

    result = runtime.run_batch(
        force=False,
        progress_callback=lambda message, percent, detail=None: progress_events.append(
            (message, percent, detail)
        ),
    )

    assert calls["frames"] == 2
    assert result["status"] == "completed"
    assert result["provider_blocked"] is False
    assert result["summary"]["completed"] == 2
    assert result["summary"]["cancelled"] == 0
    assert finalize_calls["count"] == 0
    assert progress_events[-1][2]["phase"] == "running"


def test_batch_stops_after_frame_failure_and_autosaves(monkeypatch):
    StoryAgentRuntime = _load_story_agent_runtime()
    runtime = object.__new__(StoryAgentRuntime)
    runtime.runtime = {}
    runtime.logger = logging.getLogger("test.story_agent_runtime_retry")

    class FakeProjectManager:
        file_path = "story.mk"

        def __init__(self):
            self.save_count = 0

        def get_project_data(self):
            return [
                ("frame-0.png", "", ""),
                ("frame-1.png", "", ""),
                ("frame-2.png", "", ""),
            ]

        def get_pipeline_settings(self):
            return {"agent_runtime_state": {}}

        def save_project(self):
            self.save_count += 1

    project_manager = FakeProjectManager()
    calls = {"count": 0}
    finalize_calls = {"count": 0}
    progress_events = []

    def process_single_frame_with_retry(**kwargs):
        calls["count"] += 1
        return {
            "row_index": kwargs["row_index"],
            "status": "failed",
            "caption": "",
            "text": "",
            "error": "temporary model failure",
            "retry_attempt": 5,
            "max_retry_attempts": 5,
            "pipeline_state": {
                "status": "failed",
                "error": "temporary model failure",
            },
            "used_skills": [],
        }

    runtime.project_manager = project_manager
    monkeypatch.setattr(
        runtime,
        "_ensure_story_binding",
        lambda: {"story_id": "s1", "story_name": "Story", "project_uid": "p1"},
    )
    monkeypatch.setattr(
        runtime,
        "_process_single_frame_with_retry",
        process_single_frame_with_retry,
    )
    monkeypatch.setattr(runtime, "_load_working_state", lambda: {})
    monkeypatch.setattr(
        runtime,
        "_finalize_chapter_script",
        lambda _state: finalize_calls.__setitem__("count", finalize_calls["count"] + 1),
    )

    result = runtime.run_batch(
        force=False,
        progress_callback=lambda message, percent, detail=None: progress_events.append(
            (message, percent, detail)
        ),
    )

    assert calls["count"] == 1
    assert project_manager.save_count == 1
    assert result["status"] == "failed"
    assert result["provider_blocked"] is False
    assert result["summary"]["failed"] == 1
    assert result["summary"]["cancelled"] == 2
    assert "Frame 1 lỗi sau 5/5 lần retry" in result["error"]
    assert finalize_calls["count"] == 0
    assert progress_events[-1][2]["stage"] == "frame_failed"


def test_batch_treats_error_status_as_failure(monkeypatch):
    StoryAgentRuntime = _load_story_agent_runtime()
    runtime = object.__new__(StoryAgentRuntime)
    runtime.runtime = {}
    runtime.logger = logging.getLogger("test.story_agent_runtime_retry")

    class FakeProjectManager:
        def get_project_data(self):
            return [("missing.png", "", ""), ("frame-1.png", "", "")]

        def get_pipeline_settings(self):
            return {"agent_runtime_state": {}}

    calls = {"count": 0}
    progress_events = []

    def process_single_frame_with_retry(**kwargs):
        calls["count"] += 1
        return {
            "row_index": kwargs["row_index"],
            "status": "error",
            "caption": "",
            "text": "",
            "error": "image_not_found: missing.png",
            "retry_attempt": 1,
            "max_retry_attempts": 1,
            "pipeline_state": {
                "status": "error",
                "error": "image_not_found: missing.png",
            },
            "used_skills": [],
        }

    runtime.project_manager = FakeProjectManager()
    monkeypatch.setattr(
        runtime,
        "_ensure_story_binding",
        lambda: {"story_id": "s1", "story_name": "Story", "project_uid": "p1"},
    )
    monkeypatch.setattr(
        runtime, "_process_single_frame_with_retry", process_single_frame_with_retry
    )
    monkeypatch.setattr(runtime, "_load_working_state", lambda: {})
    monkeypatch.setattr(runtime, "_finalize_chapter_script", lambda _state: None)

    result = runtime.run_batch(
        force=False,
        progress_callback=lambda message, percent, detail=None: progress_events.append(
            (message, percent, detail)
        ),
    )

    assert calls["count"] == 1
    assert result["status"] == "failed"
    assert result["summary"]["failed"] == 1
    assert result["summary"]["cancelled"] == 1
    assert "Frame 1 lỗi sau 1/1 lần retry" in result["error"]
    assert progress_events[-1][2]["stage"] == "frame_error"


def test_character_registry_waits_between_temporary_provider_retries(monkeypatch):
    StoryAgentRuntime = _load_story_agent_runtime()
    chat_globals = StoryAgentRuntime._chat_json.__globals__["shared_chat_json"].__globals__
    AIProviderError = chat_globals["AIProviderError"]
    runtime = object.__new__(StoryAgentRuntime)
    runtime.runtime = {
        "provider_retry_wait_sec": 7,
        "provider_retry_max_wait_sec": 7,
        "quality_retry_attempts": 3,
    }
    runtime.logger = logging.getLogger("test.story_agent_runtime_retry")
    progress_events = []
    saved = []
    sleeps = []
    calls = {"chat": 0}

    def chat_json(**_kwargs):
        calls["chat"] += 1
        raise AIProviderError(
            "narrator failed: gh/gpt-5-mini: upstream http_500 transient",
            error_code="http_500",
            retryable=True,
        )

    monkeypatch.setattr(runtime, "_load_character_registry", lambda: {})
    monkeypatch.setattr(
        runtime, "_save_character_registry", lambda registry: saved.append(registry)
    )
    monkeypatch.setattr(runtime, "_save_character_registry_memory", lambda **_kwargs: None)
    monkeypatch.setattr(runtime, "_chat_json", chat_json)
    monkeypatch.setattr(
        runtime,
        "_sleep_for_provider_retry",
        lambda seconds, cancel_check=None: sleeps.append(seconds) or False,
    )

    result = runtime._ensure_character_registry(
        rows=[("frame-0.png", "", ""), ("frame-1.png", "", "")],
        story_runtime={"story_id": "s1", "story_name": "Story", "project_uid": "p1"},
        force=True,
        progress_callback=lambda message, percent, detail=None: progress_events.append(
            (message, percent, detail)
        ),
    )

    assert calls["chat"] == 3
    assert sleeps == [7, 7]
    assert result["error_code"] == "character_registry_skipped"
    assert result["attempt"] == 3
    assert saved[-1]["error_code"] == "character_registry_skipped"
    assert [
        event[2]["stage"]
        for event in progress_events
        if isinstance(event[2], dict)
        and event[2].get("stage") == "character_registry_retry_waiting"
    ] == ["character_registry_retry_waiting", "character_registry_retry_waiting"]


def test_character_registry_stops_immediately_on_provider_block(monkeypatch):
    StoryAgentRuntime = _load_story_agent_runtime()
    chat_globals = StoryAgentRuntime._chat_json.__globals__["shared_chat_json"].__globals__
    AIProviderError = chat_globals["AIProviderError"]
    runtime = object.__new__(StoryAgentRuntime)
    runtime.runtime = {"quality_retry_attempts": 3}
    runtime.logger = logging.getLogger("test.story_agent_runtime_retry")
    saved = []
    sleeps = []
    calls = {"chat": 0}

    def chat_json(**_kwargs):
        calls["chat"] += 1
        raise AIProviderError(
            "narrator failed: ag/gemini-3-flash: Provider temporary error: "
            "429 endpoint=/chat/completions",
            error_code="http_429",
            retryable=True,
        )

    monkeypatch.setattr(runtime, "_load_character_registry", lambda: {})
    monkeypatch.setattr(
        runtime, "_save_character_registry", lambda registry: saved.append(registry)
    )
    monkeypatch.setattr(runtime, "_save_character_registry_memory", lambda **_kwargs: None)
    monkeypatch.setattr(runtime, "_chat_json", chat_json)
    monkeypatch.setattr(
        runtime,
        "_sleep_for_provider_retry",
        lambda seconds, cancel_check=None: sleeps.append(seconds) or False,
    )

    result = runtime._ensure_character_registry(
        rows=[("frame-0.png", "", ""), ("frame-1.png", "", "")],
        story_runtime={"story_id": "s1", "story_name": "Story", "project_uid": "p1"},
        force=True,
    )

    assert calls["chat"] == 1
    assert sleeps == []
    assert result["provider_blocked"] is True
    assert result["attempt"] == 1
    assert saved[-1]["provider_blocked"] is True


def test_story_json_parser_accepts_router_style_json():
    StoryAgentRuntime = _load_story_agent_runtime()
    chat_globals = StoryAgentRuntime._chat_json.__globals__["shared_chat_json"].__globals__
    json_loads_safe = chat_globals["_json_loads_safe"]

    assert json_loads_safe('```json\n{"ok": true}\n```', None)["ok"] is True
    assert json_loads_safe('{"ok": true}\n\nGhi chú ngoài JSON.', None)["ok"] is True
    assert json_loads_safe('{"text": "dòng một\ndòng hai"}', None)["text"] == ("dòng một\ndòng hai")


def test_chat_json_salvages_truncated_narration_without_retry():
    StoryAgentRuntime = _load_story_agent_runtime()
    runtime = object.__new__(StoryAgentRuntime)
    runtime.runtime = {}
    runtime.logger = logging.getLogger("test.story_agent_runtime_retry")
    runtime._tool_model = lambda _tool_name: "9router"
    runtime._fallback_candidates = lambda _tool_name: []
    runtime._ai_image_profiles = lambda: [(1536, 82)]
    runtime._build_chat_content = lambda *_args, **_kwargs: "payload"

    class FakeClient:
        def __init__(self):
            self.max_tokens = []

        def post_json(self, _endpoint, payload):
            self.max_tokens.append(payload["max_tokens"])
            return {
                "choices": [
                    {
                        "finish_reason": "max_tokens",
                        "message": {
                            "content": (
                                '{"narration_text": "Main nhà ta bật dậy giữa khói bụi.", '
                                '"composition_mode": "narration_only"'
                            )
                        },
                    }
                ]
            }

    runtime.client = FakeClient()

    result = runtime._chat_json(
        tool_name="narrator",
        system="Trả JSON",
        user_payload={"row": 0},
        max_tokens=950,
    )

    assert result["narration_text"] == "Main nhà ta bật dậy giữa khói bụi."
    assert result["_partial_json_salvage"] is True
    assert runtime.client.max_tokens == [950]


def test_chat_json_retries_truncated_router_json():
    StoryAgentRuntime = _load_story_agent_runtime()
    runtime = object.__new__(StoryAgentRuntime)
    runtime.runtime = {}
    runtime.logger = logging.getLogger("test.story_agent_runtime_retry")
    runtime._tool_model = lambda _tool_name: "9router"
    runtime._fallback_candidates = lambda _tool_name: []
    runtime._ai_image_profiles = lambda: [(1536, 82)]
    runtime._build_chat_content = lambda *_args, **_kwargs: "payload"

    class FakeClient:
        def __init__(self):
            self.max_tokens = []

        def post_json(self, _endpoint, payload):
            self.max_tokens.append(payload["max_tokens"])
            if len(self.max_tokens) == 1:
                return {
                    "choices": [
                        {
                            "finish_reason": "length",
                            "message": {"content": '{"unknown_payload": "thiếu đoạn kết'},
                        }
                    ]
                }
            return {
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": '{"visual_reading": "đã đủ", "confidence": 0.9}'},
                    }
                ]
            }

    runtime.client = FakeClient()

    result = runtime._chat_json(
        tool_name="narrator",
        system="Trả JSON",
        user_payload={"row": 0},
        max_tokens=900,
    )

    assert result["visual_reading"] == "đã đủ"
    assert runtime.client.max_tokens == [900, 1900]


def test_invalid_json_does_not_retry_whole_frame():
    StoryAgentRuntime = _load_story_agent_runtime()

    assert not StoryAgentRuntime._frame_error_should_retry("narrator failed: 9router: invalid_json")


def test_default_frame_retry_budget_allows_five_retries():
    StoryAgentRuntime = _load_story_agent_runtime()
    runtime = object.__new__(StoryAgentRuntime)

    runtime.runtime = {}
    assert runtime._max_frame_error_retries() == 5

    runtime.runtime = {"frame_error_retry_attempts": 0}
    assert runtime._max_frame_error_retries() == 0

    runtime.runtime = {"frame_error_retry_attempts": 9}
    assert runtime._max_frame_error_retries() == 5


def test_process_single_frame_honors_cancel_before_ai_stages(monkeypatch):
    StoryAgentRuntime = _load_story_agent_runtime()
    runtime = object.__new__(StoryAgentRuntime)
    runtime.runtime = {}
    runtime.logger = logging.getLogger("test.story_agent_runtime_retry")
    states = []

    class FakeProjectManager:
        def get_frame_pipeline_state_by_row(self, _row_index):
            return {}

    runtime.project_manager = FakeProjectManager()
    monkeypatch.setattr(
        runtime, "_mark_frame_state", lambda row, state: states.append((row, state))
    )
    monkeypatch.setattr(runtime, "_load_working_state", lambda: {})
    monkeypatch.setattr(runtime, "_load_context_window_size", lambda: 3)
    monkeypatch.setattr(runtime, "_build_session_window", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(runtime, "_build_recent_narrations", lambda *_args, **_kwargs: [])

    result = runtime._process_single_frame_with_retry(
        row_index=0,
        rows=[("frame-0.png", "", "")],
        story_runtime={"story_id": "s1", "story_name": "Story", "project_uid": "p1"},
        force=True,
        character_registry={},
        cancel_check=lambda: True,
    )

    assert result["status"] == "cancelled"
    assert result["pipeline_state"]["stage"] in ("vision", "comic_ocr_vision")
    assert states[-1][1]["status"] == "cancelled"


def test_process_single_frame_completes_without_legacy_story_text_payload(monkeypatch):
    StoryAgentRuntime = _load_story_agent_runtime()
    runtime = object.__new__(StoryAgentRuntime)
    runtime.runtime = {}
    runtime.logger = logging.getLogger("test.story_agent_runtime_retry")
    runtime.PIPELINE_VERSION = "unified-test"

    class FakeProjectManager:
        def __init__(self):
            self.rows = [("frame-0.png", "", "Đã lưu caption")]

        def get_project_data(self):
            return self.rows

    runtime.project_manager = FakeProjectManager()
    marked_states = []

    monkeypatch.setattr(
        runtime, "_mark_frame_state", lambda row, state: marked_states.append((row, state))
    )
    monkeypatch.setattr(runtime, "_progress_stage", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        runtime,
        "_run_comic_ocr_vision",
        lambda **_kwargs: {
            "visual_summary": "Nhân vật khựng lại giữa căn phòng tối.",
            "ocr_blocks": [
                {
                    "raw_text": "Có ai ở đó?",
                    "translated_text": "Có ai ở đó?",
                    "type": "dialogue",
                    "confidence": 0.9,
                    "order": 1,
                }
            ],
            "ocr_quotes": ["Có ai ở đó?"],
            "flags": ["OCR_OK"],
        },
    )
    monkeypatch.setattr(runtime, "_image_signature", lambda _path: "sig-frame-0")
    monkeypatch.setattr(runtime, "_set_vision_cache", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(runtime, "_is_fast_preset", lambda: True)
    monkeypatch.setattr(
        runtime,
        "_build_context_packet",
        lambda **_kwargs: {
            "frame_role": "dialogue",
            "continuity_state_update": {"last_event": "nhân vật khựng lại"},
            "character_constraints": [],
            "resolved_characters": [],
        },
    )
    monkeypatch.setattr(
        runtime,
        "_run_writer_with_context",
        lambda **_kwargs: {
            "text_tts": "Nhân vật khựng lại giữa căn phòng tối. Một giọng nói vang lên: “Có ai ở đó?” Không gian im lặng khiến mọi thứ căng hơn.",
            "used_ocr_quotes": ["Có ai ở đó?"],
            "used_character_refs": {},
            "flags": [],
        },
    )
    monkeypatch.setattr(
        runtime,
        "_run_final_check",
        lambda **_kwargs: {"valid": True, "errors": [], "flags": []},
    )
    monkeypatch.setattr(
        runtime,
        "_update_row_text",
        lambda row, text: runtime.project_manager.rows.__setitem__(row, ("frame-0.png", "", text)),
    )

    result = runtime._process_single_frame(
        row_index=0,
        rows=[("frame-0.png", "", "")],
        story_runtime={
            "story_id": "s1",
            "story_name": "Story",
            "project_uid": "p1",
            "story_context": "",
        },
        force=True,
        character_registry={},
    )

    assert result["status"] == "completed"
    assert not result["text"].startswith("[F1]")
    assert "OCR:" not in result["text"]
    assert "Kể:" not in result["text"]
    assert "Nối:" not in result["text"]
    assert "“Có ai ở đó?”" in result["text"]
    assert "story_text_payload" not in result["pipeline_state"]
    assert result["pipeline_state"]["text_tts"] == result["text"]
    assert result["pipeline_state"]["summary_payload"]["speech_type"] == "quote"
    assert result["pipeline_state"]["writer_packet"]["used_ocr_quotes"] == ["Có ai ở đó?"]
    assert marked_states[-1][1]["status"] == "completed"


def test_non_human_focus_cannot_start_as_main():
    StoryAgentRuntime = _load_story_agent_runtime()
    enriched = {
        "focus_entity": {
            "label": "con quái khổng lồ",
            "entity_type": "monster",
            "is_human_character": False,
        },
        "characters_present": [],
    }

    assert StoryAgentRuntime._non_human_focus_called_as_human(
        "Main nhà ta bất ngờ lao ra giữa luồng sáng.", enriched
    )
    assert not StoryAgentRuntime._non_human_focus_called_as_human(
        "Con quái khổng lồ bất ngờ hiện ra giữa luồng sáng.", enriched
    )


def test_page_visual_reader_downgrades_low_confidence_main():
    StoryAgentRuntime = _load_story_agent_runtime()
    runtime = object.__new__(StoryAgentRuntime)
    reading = runtime._normalize_page_visual_reading(
        {
            "visual_reading": "Một con quái đang hiện ra trong bóng tối.",
            "visual_entities": [
                {
                    "label": "con quái",
                    "entity_type": "monster",
                    "is_human_character": False,
                    "is_main_candidate": False,
                }
            ],
            "story_interpretation": {
                "main_visible": True,
                "main_confidence": 0.4,
            },
        }
    )

    assert reading["story_interpretation"]["main_visible"] is False
    assert (
        "main_visible_downgraded_low_confidence" in reading["story_interpretation"]["do_not_assume"]
    )
    assert (
        "main_visible_downgraded_no_human_entity"
        in reading["story_interpretation"]["do_not_assume"]
    )
    assert runtime._validate_page_visual_reading(reading) == []


def test_page_visual_reader_uses_human_candidate_confidence_for_main():
    StoryAgentRuntime = _load_story_agent_runtime()
    runtime = object.__new__(StoryAgentRuntime)
    reading = runtime._normalize_page_visual_reading(
        {
            "visual_reading": "Một thanh niên đứng giữa khung hình.",
            "visual_entities": [
                {
                    "label": "thanh niên",
                    "entity_type": "human",
                    "is_human_character": True,
                    "is_main_candidate": True,
                    "confidence": 0.86,
                }
            ],
            "story_interpretation": {
                "main_visible": True,
            },
        }
    )

    assert reading["story_interpretation"]["main_visible"] is True
    assert reading["story_interpretation"]["main_confidence"] == 0.86
    assert runtime._validate_page_visual_reading(reading) == []


def test_text_weight_drives_binding_and_narration_plan():
    StoryAgentRuntime = _load_story_agent_runtime()
    runtime = object.__new__(StoryAgentRuntime)

    registry = {"characters": [{"char_id": "main", "alias_safe": "thanh niên"}]}
    blocks = runtime._normalize_classified_text_blocks(
        {
            "classified_text_blocks": [
                {
                    "block_id": "t1",
                    "raw_text": "小心",
                    "translated_text": "Cẩn thận!",
                    "story_role": "dialogue",
                    "block_type": "speech_bubble",
                    "speaker_char_id": "main",
                    "speaker_confidence": "low",
                    "narrative_weight": 5,
                    "emotional_tone": "shocked",
                    "is_plot_critical": True,
                    "keep_as_quote": True,
                }
            ]
        },
        registry,
    )
    evidence = runtime._normalize_frame_evidence_packet(
        {
            "visual_summary": "Thanh niên khựng lại trước luồng sát khí.",
            "scene": "trong rừng tối",
            "key_event": "một đòn đánh bất ngờ ập tới",
            "focus_entity": {"label": "thanh niên", "entity_type": "human"},
            "characters_present": [{"char_id": "main", "match_confidence": 0.9}],
            "confidence": 0.9,
            "frame_weight": "critical",
        },
        registry=registry,
        classified_text_blocks=blocks,
        page_visual_reading={"story_interpretation": {"do_not_assume": []}},
    )
    enriched, next_state = runtime._run_continuity_resolver(
        evidence=evidence,
        working_state={"tension_level": 7},
        registry=registry,
        recent_narrations=[],
    )

    assert evidence["text_binding"]["must_use"] == ["t1"]
    assert evidence["text_usage_strategy"]["force_quote"] is True
    assert enriched["primary_dialogue"]["translated_text"] == "Cẩn thận!"
    assert enriched["narration_plan"]["must_use_text_ids"] == ["t1"]
    assert any(
        step.get("step") == "text_insert" for step in enriched["narration_plan"]["structure"]
    )
    assert next_state["frames_since_dialogue"] == 0


def test_narration_cleanup_replaces_meta_protagonist_reference():
    StoryAgentRuntime = _load_story_agent_runtime()
    runtime = object.__new__(StoryAgentRuntime)

    packet = runtime._normalize_story_narration_packet(
        {
            "narration_text": "Nhân vật chính vừa nhận ra lối thoát đã bị phong kín",
            "chapter_line": "main nhà ta lập tức quay người né đòn",
            "episodic_fact": "nam chính bị ép vào góc tường",
        },
        {"suggested_composition": "narration_only"},
    )

    joined = " ".join(
        [
            packet["narration_text"],
            packet["chapter_line"],
            packet["episodic_fact"],
        ]
    ).lower()
    assert "nhân vật chính" not in joined
    assert "nam chính" not in joined
    assert "main nhà ta" in joined


def test_story_agent_runtime_uses_unified_pipeline_name():
    StoryAgentRuntime = _load_story_agent_runtime()

    value = StoryAgentRuntime.PIPELINE_VERSION.lower()
    assert "unified" in value
    for forbidden in ("legacy", "v1", "v2", "pass1", "pass2", "pass3", "seven-stage"):
        assert forbidden not in value
