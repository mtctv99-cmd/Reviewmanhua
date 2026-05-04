from app_backend.main import (
    _client_disconnect_exception_handler,
    _is_windows_client_disconnect,
)


def test_windows_client_disconnect_error_is_suppressed() -> None:
    exc = ConnectionResetError("reset")
    exc.winerror = 10054

    assert _is_windows_client_disconnect(exc) is True


def test_loop_exception_handler_delegates_non_disconnect_errors() -> None:
    calls = []

    def previous_handler(loop, context):
        calls.append((loop, context))

    handler = _client_disconnect_exception_handler(previous_handler)
    context = {"exception": RuntimeError("boom")}

    handler("loop", context)

    assert calls == [("loop", context)]
