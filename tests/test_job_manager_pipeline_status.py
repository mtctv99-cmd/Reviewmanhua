import importlib.util
import sys
import types
from pathlib import Path


def _load_job_manager_and_job():
    root = Path(__file__).resolve().parents[1]
    asyncio_stub = types.ModuleType("asyncio")

    class CancelledError(Exception):
        pass

    asyncio_stub.CancelledError = CancelledError
    asyncio_stub.get_running_loop = lambda: object()
    asyncio_stub.run_coroutine_threadsafe = lambda *_args, **_kwargs: None
    asyncio_stub.create_task = lambda coro: coro

    stub_modules = {
        "asyncio": asyncio_stub,
        "app_backend": types.ModuleType("app_backend"),
        "app_backend.events": types.ModuleType("app_backend.events"),
        "app_backend.events.hub": types.ModuleType("app_backend.events.hub"),
        "app_backend.jobs": types.ModuleType("app_backend.jobs"),
        "app_backend.services": types.ModuleType("app_backend.services"),
        "app_backend.services.project_service": types.ModuleType(
            "app_backend.services.project_service"
        ),
    }
    stub_modules["app_backend.events.hub"].EventHub = object
    stub_modules["app_backend.services.project_service"].ProjectService = object
    previous_modules = {name: sys.modules.get(name) for name in stub_modules}
    previous_models = sys.modules.get("app_backend.jobs.models")
    previous_manager = sys.modules.get("job_manager_under_test")
    sys.modules.update(stub_modules)
    try:
        models_path = root / "app_backend/jobs/models.py"
        models_spec = importlib.util.spec_from_file_location(
            "app_backend.jobs.models",
            models_path,
        )
        models_module = importlib.util.module_from_spec(models_spec)
        assert models_spec and models_spec.loader
        sys.modules["app_backend.jobs.models"] = models_module
        models_spec.loader.exec_module(models_module)

        manager_path = root / "app_backend/jobs/manager.py"
        manager_spec = importlib.util.spec_from_file_location(
            "job_manager_under_test",
            manager_path,
        )
        manager_module = importlib.util.module_from_spec(manager_spec)
        assert manager_spec and manager_spec.loader
        sys.modules["job_manager_under_test"] = manager_module
        manager_spec.loader.exec_module(manager_module)
        return manager_module.JobManager, models_module.Job
    finally:
        if previous_models is None:
            sys.modules.pop("app_backend.jobs.models", None)
        else:
            sys.modules["app_backend.jobs.models"] = previous_models
        if previous_manager is None:
            sys.modules.pop("job_manager_under_test", None)
        else:
            sys.modules["job_manager_under_test"] = previous_manager
        for name, previous in previous_modules.items():
            if previous is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = previous


def _run_sync(coro):
    try:
        value = coro.send(None)
    except StopIteration as exc:
        return exc.value
    while True:
        try:
            if hasattr(value, "send"):
                value = _run_sync(value)
            value = coro.send(value)
        except StopIteration as exc:
            return exc.value


def test_pipeline_job_failed_result_marks_job_failed():
    JobManager, Job = _load_job_manager_and_job()

    class FakeEventHub:
        def __init__(self):
            self.events = []

        async def publish(self, event_name, payload):
            self.events.append((event_name, payload))

    async def runner(**_kwargs):
        return {
            "status": "failed",
            "error": "Provider AI đang bị giới hạn lượt gọi/quota.",
            "provider_blocked": True,
        }

    async def run_case():
        event_hub = FakeEventHub()
        manager = JobManager(
            event_hub=event_hub,
            project_service=object(),
            pipeline_service=object(),
            render_video_service=object(),
        )
        job = Job(type="pipeline.run-batch", payload={})
        await manager._run_pipeline_job(
            job,
            log_label="job_run_batch",
            running_message="running",
            runner=runner,
            runner_kwargs={},
            cancelled_message_factory=lambda _result: "cancelled",
            success_message_factory=lambda _result: ("completed", None),
        )
        return job, event_hub.events

    job, events = _run_sync(run_case())

    assert job.status == "failed"
    assert job.error == "Provider AI đang bị giới hạn lượt gọi/quota."
    assert job.message == job.error
    assert job.result["provider_blocked"] is True
    assert events[-1][1]["status"] == "failed"
