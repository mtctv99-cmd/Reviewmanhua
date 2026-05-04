from app_backend.services.story_agent._retry_policy import (
    _attach_retry_metadata,
    _frame_error_should_retry,
    _is_provider_blocking_error,
    _provider_blocked_message,
    _result_provider_blocked,
)


def test_frame_error_should_retry_temporary_provider_error() -> None:
    assert _frame_error_should_retry(
        "Provider temporary error: 429 endpoint=/chat/completions | Provider request failed: 404"
    )


def test_frame_error_should_not_retry_invalid_json() -> None:
    assert not _frame_error_should_retry("narrator failed: 9router: invalid_json")


def test_provider_blocked_message_unsupported_model() -> None:
    message = _provider_blocked_message(
        "Provider request failed: 400 unsupported model not supported when using account"
    )

    assert "model/request" in message


def test_result_provider_blocked_checks_nested_pipeline_state() -> None:
    assert _result_provider_blocked(
        {
            "error": "",
            "error_code": "",
            "pipeline_state": {
                "status": "failed",
                "error": "Provider temporary error: 429 endpoint=/chat/completions",
                "provider_blocked": True,
            },
        }
    )


def test_attach_retry_metadata_updates_result_and_pipeline_state() -> None:
    calls = []
    result = {
        "status": "failed",
        "pipeline_state": {"status": "failed"},
    }

    updated = _attach_retry_metadata(
        mark_frame_state=lambda row_index, state: calls.append((row_index, dict(state))),
        row_index=3,
        result=result,
        attempt=2,
        max_attempts=4,
        max_retries=3,
        retry_errors=["boom"],
    )

    assert updated["attempt"] == 2
    assert updated["retry_attempt"] == 1
    assert updated["retry_errors"] == ["boom"]
    assert updated["pipeline_state"]["max_attempts"] == 4
    assert calls[-1][0] == 3


def test_is_provider_blocking_error_for_unauthorized() -> None:
    assert _is_provider_blocking_error("Provider request failed: 401 unauthorized")
