# Editor And Story Runtime Refactor Execution Plan

> Current guidance: đây là execution plan cụ thể cho 2 hotspot lớn hiện tại: `app_desktop/src/pages/editor/EditorWorkspacePage.tsx` và `app_backend/services/story_agent_runtime.py`. Tài liệu này bám theo playbook trong `docs/plans/2026-04-23-task-execution-checklist-plan.md`.

## Goal

Biến 2 plan refactor trước đó thành checklist / task / verify list có thể dùng trực tiếp khi triển khai theo từng PR nhỏ, giảm rủi ro regression và tránh refactor quá tay trong một lượt.

## Scope

Bao gồm 2 mục:

1. refactor `EditorWorkspacePage.tsx` theo hướng page shell + hooks + view components
2. refactor `story_agent_runtime.py` theo hướng runtime facade + submodules chịu trách nhiệm rõ ràng

Không bao gồm:

- thêm feature mới
- đổi UX ngoài phạm vi cần thiết để giữ code chạy
- rewrite lớn trong một PR duy nhất

## Rules For This Execution Plan

- Mỗi PR chỉ nên xử lý một seam hoặc một nhóm seam nhỏ có liên quan chặt chẽ.
- Ưu tiên `move first, verify, then simplify`.
- Không đổi behavior cùng lúc với đổi cấu trúc nếu tránh được.
- Không bắt đầu bước tiếp theo nếu verify của bước trước chưa qua.
- Khi logic hoặc feature thay đổi, thêm note ngắn vào `docs/changes.md`.

## Track A: EditorWorkspacePage.tsx

### Checklist

- [ ] Tách types và pure helpers khỏi page file
- [ ] Tách autosave state machine thành hook
- [ ] Tách pipeline jobs / SSE / polling thành hook
- [ ] Tách workspace data loading và refresh logic
- [ ] Tách project actions: save / close / import / undo / redo / frame actions
- [ ] Tách AI settings state + actions + modal rendering
- [ ] Tách modal composition và page shell cuối cùng
- [ ] Chạy build và smoke check sau từng lát cắt
- [ ] Ghi báo cáo ngắn sau mỗi PR

### Task Group A1 - Extract types and pure helpers

#### Tasks

- [ ] Tạo `editorTypes.ts`
- [ ] Tạo `editorUtils.ts`
- [ ] Di chuyển toàn bộ type alias và pure helper không phụ thuộc React state
- [ ] Cập nhật import trong `EditorWorkspacePage.tsx`
- [ ] Đảm bảo page compile không đổi behavior

#### Verification

- [ ] Chạy trong `app_desktop/`: `npm run desktop:build`

#### Definition Of Done

- [ ] `EditorWorkspacePage.tsx` không còn chứa type block và helper block lớn không cần state
- [ ] build pass
- [ ] báo cáo ngắn nêu rõ helper nào đã được tách

### Task Group A2 - Extract autosave hook

#### Tasks

- [ ] Tạo `useFrameAutosave.ts`
- [ ] Di chuyển refs và state liên quan autosave vào hook
- [ ] Di chuyển các hàm: queue, debounce, invalidate draft, flush, ensure settled
- [ ] Trả API đủ dùng cho page: `handleFrameTextChange`, `invalidateFrameDraft`, `clearAllFrameDrafts`, `ensureAutosavesSettled`
- [ ] Cập nhật call sites trong page
- [ ] Thêm cleanup rõ ràng khi unmount

#### Verification

- [ ] `npm run desktop:build`
- [ ] Manual smoke:
- [ ] sửa text trong frame và chờ autosave
- [ ] save project sau khi có autosave pending
- [ ] chạy frame / batch khi frame có draft

#### Definition Of Done

- [ ] autosave logic không còn nằm trực tiếp trong page file
- [ ] autosave behavior giữ nguyên
- [ ] build pass
- [ ] smoke pass cho autosave path chính

### Task Group A3 - Extract pipeline jobs hook

#### Tasks

- [ ] Tạo `usePipelineJobs.ts`
- [ ] Di chuyển state liên quan `activeJobId`, `jobLaunchPending`, `stoppingJob`, `processingFrameIndices`, `renderVideoJob`, `errorFrameCount`
- [ ] Di chuyển polling fallback logic
- [ ] Di chuyển SSE tracking và local patching logic
- [ ] Di chuyển `handleRunBatch`, `handleRunFrame`, `handleCancelActiveJob`, `handleRenderVideo`
- [ ] Truyền dependencies vào hook thay vì đọc state lung tung từ page

#### Verification

- [ ] `npm run desktop:build`
- [ ] Manual smoke:
- [ ] chạy single frame
- [ ] chạy batch
- [ ] cancel batch
- [ ] render video
- [ ] kiểm tra status text, toast, focus frame, refresh frame

#### Definition Of Done

- [ ] page không còn ôm logic jobs/SSE/polling chính
- [ ] các flow run/cancel/render vẫn hoạt động
- [ ] build pass

### Task Group A4 - Extract workspace data hook

#### Tasks

- [ ] Tạo `useEditorWorkspaceData.ts`
- [ ] Di chuyển bootstrap load project / frames / tools
- [ ] Di chuyển `refreshWorkspaceState` và `refreshProjectSummary`
- [ ] Di chuyển clamp selected frame và cleanup aspect warnings
- [ ] Trả `selectedFrame` và state cần thiết cho page

#### Verification

- [ ] `npm run desktop:build`
- [ ] Manual smoke:
- [ ] mở editor với project có sẵn
- [ ] refresh sau import vẫn đúng
- [ ] chọn frame cuối rồi xóa/chèn không văng state

#### Definition Of Done

- [ ] page chủ yếu dùng hook để lấy `frames`, `project`, `tools`, `selectedFrame`
- [ ] load/refresh path không đổi behavior

### Task Group A5 - Extract project action hook

#### Tasks

- [ ] Tạo `useEditorProjectActions.ts`
- [ ] Di chuyển `handleImportFiles`
- [ ] Di chuyển `handleSaveProject`, `handleCloseProject`, `closeProject`, discard-close flow
- [ ] Di chuyển `handleUndo`, `handleRedo`
- [ ] Di chuyển frame actions: delete, clear all, insert
- [ ] Giữ nguyên behavior hiện tại khi autosave lỗi hoặc active job đang chạy

#### Verification

- [ ] `npm run desktop:build`
- [ ] Manual smoke:
- [ ] save project
- [ ] close project có path
- [ ] close draft project chưa có path
- [ ] undo / redo
- [ ] import images / videos / text
- [ ] delete / clear / insert frame

#### Definition Of Done

- [ ] project actions không còn nằm trực tiếp trong page file
- [ ] close/save semantics giữ nguyên

### Task Group A6 - Extract AI settings hook and modal component

#### Tasks

- [ ] Tạo `useEditorAISettings.ts`
- [ ] Tạo `EditorAISettingsModal.tsx`
- [ ] Di chuyển state AI settings, connect/save/test actions
- [ ] Di chuyển field-change handlers và transport/model helpers cần state
- [ ] Đảm bảo modal không đóng sai lúc saving/testing/connecting

#### Verification

- [ ] `npm run desktop:build`
- [ ] Manual smoke:
- [ ] mở modal AI settings
- [ ] connect provider
- [ ] save settings
- [ ] test settings
- [ ] đóng/mở lại modal

#### Definition Of Done

- [ ] page chỉ còn open/close wiring cho AI settings
- [ ] modal render và state flow được tách riêng

### Task Group A7 - Final shell split

#### Tasks

- [ ] Tạo `EditorWorkspaceView.tsx`
- [ ] Tạo `EditorWorkspaceModals.tsx`
- [ ] Chuyển phần lớn JSX sang view components
- [ ] Giữ `EditorWorkspacePage.tsx` là shell nối hooks với view/modals
- [ ] Rà lại props để tránh prop-drilling vô tổ chức

#### Verification

- [ ] `npm run desktop:build`
- [ ] Manual smoke toàn màn editor:
- [ ] mở editor
- [ ] sửa text
- [ ] chạy frame / batch
- [ ] mở các modal
- [ ] save / close project

#### Definition Of Done

- [ ] `EditorWorkspacePage.tsx` còn vai trò shell rõ ràng
- [ ] file giảm mạnh kích thước và coupling

## Track B: story_agent_runtime.py

### Checklist

- [ ] Chốt ranh giới: runtime chỉ giữ orchestration và public entrypoints
- [ ] Xóa duplication với `_state.py` và `_registry.py`
- [ ] Tách text/json cleanup helpers ra module riêng
- [ ] Tách unified vision + parser/validator sang module riêng
- [ ] Tách evidence + continuity logic
- [ ] Tách narration + validation + TTS guard
- [ ] Tách cache/persistence helpers nếu cần
- [ ] Thu gọn runtime về facade
- [ ] Chạy pytest theo subset phù hợp sau mỗi lát cắt
- [ ] Ghi báo cáo ngắn sau mỗi PR

### Task Group B1 - Remove duplicated state and registry logic

#### Tasks

- [ ] So khớp từng method trong `story_agent_runtime.py` với `_state.py` và `_registry.py`
- [ ] Chọn một source of truth cho từng method
- [ ] Chuyển runtime method còn trùng thành thin wrapper hoặc xóa hẳn
- [ ] Cập nhật call sites để đi qua implementation duy nhất
- [ ] Xóa logic trùng lặp còn sót

#### Verification

- [ ] `python -m pytest tests/test_story_agent_* -q`
- [ ] `python -m pytest tests/test_pipeline_route_contract.py -q`

#### Definition Of Done

- [ ] không còn hai bản logic tương tự cho working state / registry
- [ ] runtime không giữ logic thật nếu module con đã là source of truth

### Task Group B2 - Extract text and JSON cleanup helpers

#### Tasks

- [ ] Tạo `_json_utils.py`
- [ ] Tạo `_narration_cleanup.py` nếu cần tách riêng khỏi `_text_utils.py`
- [ ] Di chuyển JSON salvage / partial parse / string field extract helpers
- [ ] Di chuyển narration cleanup / story text cleanup helpers
- [ ] Cập nhật import ở runtime và submodules khác

#### Verification

- [ ] `python -m pytest tests/test_story_agent_* -q`
- [ ] nếu cần, thêm focused tests cho helper parse/cleanup mới

#### Definition Of Done

- [ ] đầu file `story_agent_runtime.py` không còn giữ hàng loạt helper parsing/cleanup
- [ ] helper có module rõ trách nhiệm

### Task Group B3 - Extract unified vision module

#### Tasks

- [ ] Tạo `_vision.py`
- [ ] Di chuyển normalize/validate logic của `page_visual_reading`
- [ ] Di chuyển normalize/validate logic của `classified_text_blocks`
- [ ] Di chuyển `_run_unified_vision_analyzer`
- [ ] Giữ `_run_page_visual_reader` và `_run_text_classifier` cùng domain hoặc đánh dấu là luồng đã thay thế rõ ràng

#### Verification

- [ ] `python -m pytest tests/test_story_agent_* -q`
- [ ] `python -m pytest tests -k "story_agent or pipeline" -q`

#### Definition Of Done

- [ ] toàn bộ vision parsing/validation sống ở module riêng
- [ ] runtime chỉ gọi sang module đó

### Task Group B4 - Extract evidence and continuity module

#### Tasks

- [ ] Tạo `_evidence.py`
- [ ] Di chuyển normalize/validate frame evidence packet
- [ ] Di chuyển text binding / usage strategy normalization
- [ ] Di chuyển `derive_frame_facts`, `derive_story_payload`, `derive_working_state_update`
- [ ] Di chuyển `recent_evidence_packets`
- [ ] Tách continuity resolver sang cùng domain hoặc module riêng nếu hợp lý

#### Verification

- [ ] `python -m pytest tests/test_story_agent_* -q`
- [ ] `python -m pytest tests -k "story_agent or jobs" -q`

#### Definition Of Done

- [ ] evidence domain không còn nằm lẫn trong runtime file chính
- [ ] frame processor vẫn chạy đúng flow cũ

### Task Group B5 - Extract narration and TTS guard modules

#### Tasks

- [ ] Tạo `_narration.py`
- [ ] Tạo `_tts_guard.py`
- [ ] Di chuyển narration validation helpers
- [ ] Di chuyển `_run_story_narration_writer`
- [ ] Di chuyển `_run_tts_guard_ai` và `_run_tts_guard`
- [ ] Giữ contract narration packet không đổi

#### Verification

- [ ] `python -m pytest tests/test_story_agent_* -q`
- [ ] `python -m pytest tests -k "story_agent or pipeline" -q`

#### Definition Of Done

- [ ] narration stage và tts guard được tách rõ domain
- [ ] output contract không đổi ngoài cleanup cấu trúc code

### Task Group B6 - Extract cache and persistence helpers

#### Tasks

- [ ] Tạo `_cache.py` nếu sau các bước trên runtime vẫn còn nhiều persistence detail
- [ ] Di chuyển `_mark_frame_state`, `_update_row_text`, cache load/save helpers
- [ ] Cập nhật `FrameProcessor` và runtime facade để dùng implementation mới

#### Verification

- [ ] `python -m pytest tests/test_story_agent_* -q`
- [ ] `python -m pytest tests/test_job_manager.py -q`

#### Definition Of Done

- [ ] runtime facade không còn ôm chi tiết cache/persistence nếu không cần
- [ ] save/load state của frame vẫn đúng

### Task Group B7 - Final runtime facade cleanup

#### Tasks

- [ ] Giữ lại trong runtime chỉ các phần thật sự là orchestration
- [ ] Rà lại imports và dependency direction giữa submodules
- [ ] Xóa wrapper dư thừa nếu đã không còn giá trị
- [ ] Đảm bảo `run_frame`, `run_batch`, `find_continue_review_start_index` vẫn là public entrypoints rõ ràng

#### Verification

- [ ] `python -m pytest tests/test_story_agent_* -q`
- [ ] `python -m pytest tests/test_pipeline_route_contract.py -q`
- [ ] `python -m pytest tests -k "story_agent or pipeline or jobs" -q`

#### Definition Of Done

- [ ] `story_agent_runtime.py` trở thành facade/orchestrator thật sự
- [ ] các responsibility lớn đã nằm ở submodule đúng domain

## Suggested PR Order

### Frontend / Editor

1. A1 - types + utils
2. A2 - autosave hook
3. A3 - pipeline jobs hook
4. A4 - workspace data hook
5. A5 - project actions hook
6. A6 - AI settings hook + modal
7. A7 - final shell split

### Backend / Story Agent

1. B1 - dedupe `_state` and `_registry`
2. B2 - text/json cleanup modules
3. B3 - `_vision.py`
4. B4 - `_evidence.py`
5. B5 - `_narration.py` + `_tts_guard.py`
6. B6 - `_cache.py` if still needed
7. B7 - final runtime cleanup

## Verification Matrix

### For every Editor PR

- [ ] `npm run desktop:build`
- [ ] manual smoke cho đúng flow vừa chạm

### For every Story Runtime PR

- [ ] `python -m pytest tests/test_story_agent_* -q`
- [ ] chạy thêm subset liên quan nếu chạm contract / jobs

### At major milestones

- [ ] `python -m isort app_backend tests`
- [ ] `python -m black app_backend tests`
- [ ] `python -m flake8 app_backend tests`
- [ ] `python -m mypy app_backend`
- [ ] `python -m pytest tests -q`
- [ ] `npm run desktop:build` trong `app_desktop/`

## Reporting Template For Each PR

```md
## Report

### Done
- ...

### Verification
- ...

### Result
- ...

### Remaining Risks
- ...

### Next Step
- ...
```

## Exit Criteria

Execution plan này được coi là hoàn tất khi:

- `EditorWorkspacePage.tsx` chủ yếu chỉ còn vai trò shell + wiring
- `story_agent_runtime.py` chủ yếu chỉ còn facade + orchestration
- mỗi lát cắt đều có verify rõ ràng
- không còn duplication lớn giữa runtime và submodules đã tách
