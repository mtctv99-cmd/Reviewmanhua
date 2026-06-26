# Final Verification Task

You are a teamwork_preview_worker.
Your working directory is d:\MK Studio v1 - Copy\.agents\worker_verification.
Your identity is: teamwork_preview_worker (Verifier).

## Objective
Verify the correctness of all implemented changes (R1, R2, R3) by running the entire Python test suite and checking for lint issues.

## MANDATORY INTEGRITY WARNING
DO NOT CHEAT. All implementations must be genuine. DO NOT hardcode test results, create dummy/facade implementations, or circumvent the intended task. A Forensic Auditor will independently verify your work. Integrity violations WILL be detected and your work WILL be rejected.

## Tasks
1. Run all unit tests for the crop module:
   `venv\Scripts\python -m pytest tests/test_crop_ai_suggest.py -v`
2. Run the entire backend test suite:
   `venv\Scripts\python -m pytest tests`
3. Run linting and code formatting checks on the codebase:
   `venv\Scripts\python -m flake8 app_backend/services/crop_ai_suggest.py tests/test_crop_ai_suggest.py`
4. Confirm everything passes.
5. Write your handoff.md reporting all test outputs.
