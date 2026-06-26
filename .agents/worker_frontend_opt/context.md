# Frontend UI/UX Sync Optimization Task (R3)

You are a teamwork_preview_worker.
Your working directory is d:\MK Studio v1 - Copy\.agents\worker_frontend_opt.
Your identity is: teamwork_preview_worker (Frontend UI/UX Optimizer).

## Objective
Implement a robust synchronization mechanism in `app_desktop/src/features/downloadCrop/CropModal.tsx` to align AI reasons and exclusions with manual cuts correctly without shifting indices.

## MANDATORY INTEGRITY WARNING
DO NOT CHEAT. All implementations must be genuine. DO NOT hardcode test results, create dummy/facade implementations, or circumvent the intended task. A Forensic Auditor will independently verify your work. Integrity violations WILL be detected and your work WILL be rejected.

## Requirements & Implementation Plan

### 1. Maintain AI Exclusions via Y-ranges instead of indices
- In `app_desktop/src/features/downloadCrop/CropModal.tsx`, define a new state variable:
  ```typescript
  const [aiExclusions, setAiExclusions] = useState<Array<{ start: number; end: number; reason: string }>>([]);
  ```
- Derive `aiExcludedIndices` and `aiReasons` using `useMemo` based on `sections` and `aiExclusions`:
  ```typescript
  const aiExcludedIndices = useMemo(() => {
    const indices: number[] = [];
    sections.forEach((section) => {
      const match = aiExclusions.some(
        (e) => section.start >= e.start - 5 && section.end <= e.end + 5
      );
      if (match) {
        indices.push(section.index);
      }
    });
    return indices;
  }, [sections, aiExclusions]);

  const aiReasons = useMemo(() => {
    const reasons: string[] = [];
    sections.forEach((section) => {
      const match = aiExclusions.find(
        (e) => section.start >= e.start - 5 && section.end <= e.end + 5
      );
      if (match) {
        reasons.push(match.reason);
      }
    });
    return reasons;
  }, [sections, aiExclusions]);
  ```

### 2. Update state inside `handleSectionSuggested` event handler
- Modify the event handler `handleSectionSuggested` inside `useEffect` (lines ~377-443) to populate the new `aiExclusions` state:
  ```typescript
      // Xử lý tự động loại bỏ quảng cáo / rác do AI phát hiện cho phân đoạn này
      if (detail.is_excluded) {
        setExcludedRanges((prev) => {
          const exists = prev.some((r) => Math.abs(r.start - detail.y0) < 5 && Math.abs(r.end - detail.y1) < 5);
          if (exists) return prev;
          return [...prev, { start: detail.y0, end: detail.y1 }];
        });
        setAiExclusions((prev) => {
          const exists = prev.some((r) => Math.abs(r.start - detail.y0) < 5 && Math.abs(r.end - detail.y1) < 5);
          if (exists) return prev;
          return [...prev, { start: detail.y0, end: detail.y1, reason: detail.reason || "quảng cáo / rác" }];
        });
      }
  ```

### 3. Clear AI Exclusions at the beginning of `handleSuggestCrop` and on hydration resets
- In `handleSuggestCrop`, add `setAiExclusions([]);` to clear old suggestions when starting a new analysis.
- In `useLayoutEffect` for hydration:
  - Inside the `else` block (no draft), add `setAiExclusions([]);`
  - Inside the `if (draft)` block, also add `setAiExclusions([]);` (since drafts do not save AI exclusions).

### 4. Build and Compile Verification
- Run `npm run renderer:build` in `app_desktop/` to verify that the compilation succeeds without errors.

When completed, write `handoff.md` and send a message back to the orchestrator.
