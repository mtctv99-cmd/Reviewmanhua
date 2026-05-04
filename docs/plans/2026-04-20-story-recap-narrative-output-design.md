# Story Recap Narrative Output Design

## Goal

Shift final frame text from caption-style summary toward spoken YouTube recap narration. The output should read like a smooth story beat, not like OCR extraction, analysis, or a labeled recap block.

## Output Shape

The editor keeps one visible text field. `frame.text`, `caption`, and `narration_text` remain the same final spoken sentence or short paragraph.

The sentence should follow this intent:

`character reference + action/state + scene beat + selected quote/sound/system text when important`

Good examples:

- `Main nhà ta vừa nhận ra mình đã bị dồn vào thế bí, ngay lúc này một giọng nói bất ngờ vọng tới: "Cẩn thận!"`
- `Một lúc sau, thanh niên lặng lẽ rời đi rồi tiến thẳng về phía kinh thành.`
- `Vừa né được đòn đánh, thanh niên lập tức lao tới với tốc độ cực nhanh, quát lớn: "Xem chiêu!"`

Avoid filler commentary such as `khiến tình hình càng căng hơn` unless the frame evidence directly requires that consequence.

## Text Extraction Policy

OCR text is supporting evidence, not the visible format. Dialogue, thoughts, system messages, and signs should appear only when they materially move the scene, reveal intent, trigger an action, or explain the current beat.

Do not include SFX, watermark, decorative text, UI noise, repeated minor dialogue, or extracted text that makes the line feel mechanical.

## Character Reference Policy

Prefer safe spoken references over forced names:

- Use `main nhà ta` only when the character is clearly the protagonist or current focal lead.
- Use neutral references such as `thanh niên`, `cô gái`, `người đàn ông`, `kẻ áo đen`, or `đối phương` when identity is uncertain.
- Use proper names only when registry/evidence confidence is strong.

The goal is to avoid wrong names while keeping the narration natural.

## Runtime Changes

- Strengthen `narration_writer_v2` prompt around action-first spoken narration.
- Ask writer to return helper metadata: `selected_text_extracts`, `character_reference_policy`, and `recap_intent`.
- Add validation against analysis filler, label-like output, and quote-only output without a scene beat.
- Keep `tts_guard` as the final cleanup layer.

## Verification

- Python compile for `story_agent_runtime.py`.
- Focused diff whitespace check for changed files.
- If Node works, renderer build; if Node fails before Vite, report the environment error.
