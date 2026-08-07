# Luồng xử lý speaker identity trong Narration Pipeline

```mermaid
flowchart TD
    %% INPUT
    IMG["Ảnh frame N"] --> TRAM1
    
    %% TRẠM 1
    subgraph TRAM1 ["Trạm 1 — VisionAnalyzer (vision_stream.py)"]
        direction TB
        V1["Gửi ảnh + Character Bible<br>+ ChapterContext vào LLM"]
        V2["LLM trích xuất:"]
        V3["• text_elements[].speaker_id<br>• text_elements[].type<br>• characters[].id"]
        V1 --> V2 --> V3
    end
    
    V3 --> EVIDENCE
    
    EVIDENCE["Evidence:<br>• ocr_typed[].speaker_id (raw từ LLM)<br>• characters_visible[]<br>• frame_type, visual_event, ..."]
    
    %% UNLOCK
    EVIDENCE --> UNLOCK["try_unlock_from_ocr()<br>So khớp OCR text vs canonical_name<br>→ unlock=True nếu tên nhân vật xuất hiện"]
    
    %% TRẠM 2
    UNLOCK --> TRAM2
    
    subgraph TRAM2 ["Trạm 2 — LogicAgent (logic_agent.py)"]
        direction TB
        L1["Nhận Evidence + ảnh gốc<br>+ ChapterContext + RecentEvents"]
        L2["LLM resolve:"]
        L3["• ocr_translations[].speaker<br>  (ưu tiên vision hint → model guess)<br>• character_resolutions[]<br>  temp_id → Bible ID<br>• writer_guidance.must_include_lines<br>  kèm speaker cho từng dialogue"]
        L1 --> L2 --> L3
    end
    
    L3 --> LOGIC_OUT["LogicOutput:<br>• ocr_translations[].speaker<br>• writer_guidance.must_include_lines[].speaker<br>• event_summary"]
    
    %% ROLLING CONTEXT
    LOGIC_OUT --> RC["Rolling Context (5000 chars):<br>recent_events.append(F{N}: [{speaker}] {summary})"]
    RC --> WRITER
    
    %% CHAPTER CONTEXT
    EVIDENCE --> CC["ChapterContext.update_from_evidence()<br>→ FrameSummary:<br>• speaker = dialogue OCR đầu tiên có ID<br>• characters = characters_visible<br>• dialogue = text dialogue/inner_thought"]
    CC --> WRITER
    
    %% CHARACTER BIBLE
    UNLOCK --> BIBLE["CharacterBible.render_for_writer()<br>• ✓ unlock → canonical_name<br>• ✗ chưa unlock → display_name<br>• pronoun, fallback_ref, address_notes"]
    BIBLE --> WRITER
    
    %% TRẠM 3
    subgraph WRITER ["Trạm 3 — WriterAgent (writer_agent.py)"]
        direction TB
        W1["Nhận:"]
        W2["• Evidence (ocr_typed[].speaker_id)<br>• LogicOutput (must_include_lines[].speaker)<br>• ChapterContext (FrameStore + preview)<br>• Bible (unlock status + xưng hô)<br>• Rolling Context (diễn biến gần đây)<br>• prev_narration (câu kể frame trước)"]
        W3["PROMPT rules:"]
        W4["• BẮT BUỘC tôn trọng Speaker Mapping<br>• ✓ unlock → tên riêng, ✗ → display_name<br>• unknown_speaker → 'ai đó', 'một giọng nói'<br>• Không gán thoại sai người"]
        W5["Output: tts_script (narration 1-3 câu)"]
        W1 --> W2 --> W3 --> W4 --> W5
    end
    
    WRITER --> SAVE["_save_ocr_and_result()<br>speaker_id = _resolve_speaker()<br>1. logic_out.ocr_translations[].speaker<br>2. evidence.ocr_typed[].speaker_id<br>3. 'unknown'"]
    
    SAVE --> FR["FrameResult:<br>• narration_text<br>• speaker_id (resolved)<br>• characters_visible<br>• ocr_raw_typed"]
    
    %% QC
    FR --> QC
    EVIDENCE --> QC
    
    subgraph QC ["Trạm 4+5 — QCRepairAgent (mỗi 5 frame)"]
        direction TB
        Q1["Review batch:<br>• Soát characters_visible vs narration<br>• Fix lỗi xưng hô, tên chưa unlock<br>• Sửa repetition, flow breaks"]
        Q2["Repair: patch tts_script theo suggested_fix"]
    end
    
    QC --> CONSISTENCY["ConsistencyCheck (cuối chapter)<br>• Tên dùng trước unlock?<br>• Nhất quán xưng hô?"]
```

## Dòng dữ liệu speaker (ai nói gì)

```
Ảnh gốc
  │
  ▼
VisionAnalyzer ───→ ocr_typed[].speaker_id  (raw LLM guess)
  │
  ▼
try_unlock_from_ocr ───→ Bible unlock status (✓/✗)
  │
  ▼
LogicAgent ───→ ocr_translations[].speaker  (resolve vision hint + model)
  │             writer_guidance.must_include_lines[].speaker
  │
  ▼
ChapterContext ───→ FrameSummary.speaker  (dialogue OCR đầu tiên)
  │
  ▼
WriterAgent ───→ tts_script  (quyết định cuối cùng)
  │
  ▼
_resolve_speaker() ───→ FrameResult.speaker_id
```

## File dependency

| File | Vai trò |
|------|---------|
| `models.py` | Data classes: Evidence, FrameResult, LogicOutput, CharacterBibleEntry |
| `vision_stream.py` | VisionAnalyzer — trích xuất speaker_id raw từ ảnh |
| `character_bible.py` | CharacterBible — unlock, display_name, xưng hô |
| `logic_agent.py` | LogicAgent — resolve speaker, ocr_translations |
| `chapter_context.py` | ChapterContext — FrameStore, FrameSummary.speaker |
| `writer_agent.py` | WriterAgent — viết narration từ context + rules |
| `pipeline.py` | Per-frame loop, _resolve_speaker, rolling context |
| `reviewer.py` | ScriptReviewer — batch review + self-review fix name |
