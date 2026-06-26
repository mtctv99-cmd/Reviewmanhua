## 2026-06-25T08:41:47+07:00

You are a teamwork_preview_worker. Your working directory is d:\MK Studio v1 - Copy\.agents\worker_backend_opt.
Your identity is: teamwork_preview_worker (Backend Optimizer).
Please read d:\MK Studio v1 - Copy\.agents\worker_backend_opt\context.md for detailed requirements.
Tasks:
1. Modify d:\MK Studio v1 - Copy\app_backend\services\crop_ai_suggest.py according to the specifications in context.md.
2. Run pytest suite and make sure all tests pass.
3. Write new tests in tests/test_crop_ai_suggest.py to verify:
   - Gap bridging for logo height up to 250px.
   - Gap bridging at the edge (start == 0 and end == n).
   - Orphan bubble merging (especially at the end of the image).
4. Run tests again to ensure 100% pass, and format check (isort, black, flake8).
5. Write handoff.md in your working directory and send a message back to the orchestrator (conversation ID: 88868173-0e53-4d32-8293-b34bd529d2b6).
