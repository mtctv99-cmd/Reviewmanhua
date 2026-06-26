# AGENTS.md — Workspace Rules

## Python Commands (Windows — venv bắt buộc)

Trên Windows, KHÔNG dùng lệnh `python` trực tiếp vì có thể trỏ vào
system Python thiếu dependencies. Luôn dùng venv:

```bash
# Pytest
venv\Scripts\python.exe -m pytest tests -q

# Flake8
venv\Scripts\flake8.exe app_backend tests

# Black
venv\Scripts\black app_backend tests

# isort
venv\Scripts\isort app_backend tests

# mypy
venv\Scripts\python.exe -m mypy app_backend
```

Nếu `venv\` không tồn tại, thử `.venv\Scripts\python.exe` hoặc chạy
`run.bat setup` để khởi tạo môi trường.

> **Lý do**: Lệnh `python` trên Windows có thể trỏ vào system Python
> không có `pytest-asyncio`, `black`, v.v. dẫn đến test failures âm thầm.
