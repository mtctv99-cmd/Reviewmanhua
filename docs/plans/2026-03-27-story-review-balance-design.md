# Story Review Balance Design

## Goal

Improve the final review caption quality in `StoryAgentRuntime` without giving up the current strengths of MK Studio:

- keep the structured `vision_facts -> text_filter_translate -> narrator` pipeline
- keep batch stability and reusable cached analysis
- make the final review feel more like a natural comic reviewer caption

## Chosen Direction

Use a hybrid approach:

- keep `vision_facts` and `text_filter_translate` as the factual and translation layers
- upgrade `narrator` to a stronger `caption kể chuyện` style inspired by the old desktop app
- keep the runtime in charge of attaching translated dialogue after the caption
- add versioned cache/output guards so style changes rerun only the parts that need rerun

## Quality Changes

- narrator prompt becomes explicitly `review-first`, not `OCR-first`
- caption should focus on one memorable beat of the frame
- caption should stay short, natural, rhythmic, and avoid repetitive mechanical openings
- translated story text remains available, but the final output should keep the caption dominant
- when dialogue is long, the attached story text should be trimmed so the caption does not get buried

## Speed Changes

- `Fast` preset keeps the current single-pass analysis behavior
- `Balanced` and `Best Quality` reuse the existing multi-step pipeline, but only the narrator voice changes
- cached `vision_facts` and `text_filter_translate` should become version-aware so prompt/model changes can invalidate old cached analysis cleanly
- final caption output should also become version-aware so old AI text can rerun automatically, while manual user edits remain untouched

## Safety Rules

- if a row already has text but does not look AI-generated, skip it
- if a row has AI-generated text and the output version is current, skip it
- if a row has AI-generated text from an older narrator/output version, rerun it automatically
- if the user manually edited the AI text, preserve the manual edit

## Implementation Scope

- `app_backend/services/story_agent_runtime.py`
  - narrator prompt/style update
  - dialogue attachment trimming
  - analysis/output version guards
- `tests/test_story_agent_runtime.py`
  - helper coverage for final caption composition and output freshness logic
- `docs/changes.md`
  - short changelog entry

## Success Criteria

- review output sounds closer to a storyteller caption than a dry OCR summary
- translated dialogue still appears when useful
- batch runs stay stable
- reruns happen only when image, relevant cached analysis, or narrator/output version actually changed
