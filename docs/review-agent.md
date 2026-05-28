# Review Agent hiện tại

Review Agent hiện tại là luồng đơn giản: mỗi frame gửi một prompt kèm một ảnh, nhận text script, rồi lưu thành một segment có thể sửa trong UI.

## Luồng chạy

1. UI gọi `POST /review-agent/run` với story/range frame.
2. Backend resolve story, frame image path, image hash và project context.
3. `ReviewAgentEngine` xử lý từng frame theo thứ tự.
4. Với mỗi frame, engine đọc ảnh thành base64, build prompt từ `review_agent/prompts.py`, gửi prompt + ảnh qua adapter AI.
5. Kết quả được lưu vào `review_script_segments`, mỗi frame một segment.
6. UI nhận progress realtime, load script bằng `run_id`, cho sửa và lưu segment.

## File chính

- Backend route: `app_backend/api/routes/review_agent.py`
- Job orchestration: `app_backend/jobs/manager.py`
- Engine: `app_backend/services/review_agent/engine.py`
- Prompt: `app_backend/services/review_agent/prompts.py`
- UI modal: `app_desktop/src/features/reviewAgent/ReviewAgentModal.tsx`
- Preview/edit segment: `app_desktop/src/features/reviewAgent/ReviewScriptPreview.tsx`

## Quy ước đặt tên

- Dùng `image_prompt` cho mode/model role của Review Agent.
- Không dùng tên phiên bản cũ trong Review Agent.
- Không dùng các tên planner cũ như scene director, narrative planner, character resolver, script writer cho luồng Review Agent hiện tại.

## Không còn dùng

- Không còn plan/spec Review Agent nhiều stage trong `docs/plans`.
- Không còn UI scene list hoặc critic report riêng trong modal.
- Không còn nhánh apply đặc biệt cho final segment theo flow cũ.
