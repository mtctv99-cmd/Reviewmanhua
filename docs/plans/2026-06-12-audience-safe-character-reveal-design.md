
# 2026-06-12 - Audience-safe character reveal design

## Problem
Narra biết ID nhân vật nội bộ từ Story Brain/Registry nhưng narration không nên gọi tên thật trước khi khán giả được reveal. Ví dụ chap đầu biết Khương Thái Hằng là ai, nhưng output nên gọi là "thanh niên" cho đến chapter reveal.

## Chosen approach
Use chapter-based reveal timeline.

## Data contract
- CharacterRecord.revealed_at_chapter: chapter nhân vật được phép gọi tên công khai.
- CharacterCard.revealed_at_chapter: runtime mirror từ Story Brain.
- Project current chapter comes from pipeline.current_chapter, pipeline.chapter_index, story.current_chapter, or story.chapter_index; fallback 1.

## Runtime behavior
- Before reveal (current_chapter < revealed_at_chapter): registry entry is forced to usage_rule=describe_only, character_reference_lock="".
- At/after reveal: old confidence rule remains (confidence >= 0.75 -> can_name, else neutral_ref).

## Result
Vision can still use registry internally for identity. Writer/Critic receive audience-safe CharLocks, so true names are blocked until reveal chapter.

