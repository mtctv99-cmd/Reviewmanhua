# Two-pass TTS final polish design

## Goal

MK Studio tao text tieng Viet de TTS doc thanh video recap manhwa. Batch pipeline can giu hai muc tieu cung luc:

- draft tung frame phai dung anh/OCR frame do;
- final text sau cung phai doc lien mach khi ghep thanh video.

Quy trinh moi giu pass 1 frame-grounded hien co, roi nang pass 2 thanh editor theo cum JSON.

## Spec

### Pass 1: Frame draft

Moi frame chay rieng:

1. Vision doc anh/OCR/classify text.
2. Build `frame_card` va `text_route`.
3. Writer tao `draft_narration_text` dung frame hien tai.
4. Validate grounding, luu draft, frame state va episodic fact.

Pass 1 uu tien dung anh hon do muot.

### Pass 2: Chunk final polish

Sau khi batch hoan tat khong loi, runtime gom cac frame completed thanh cum mac dinh 20 frame.

Moi cum gui AI mot JSON payload gom:

- `project_context`: story profile, manual notes, lore, identity sheet, project rules.
- `chunk_context`: scene brief cua cum, previous tail, next preview, tone/style, naming policy.
- `frames`: hard facts tung frame:
  - `frame_index`, `frame_number`;
  - `draft_text`;
  - `image_summary`, `scene`, `mood`;
  - OCR/text blocks can giu;
  - `text_route`, `must_keep`, `forbidden_text_ids`;
  - previous/next local context.

AI chi tra:

```json
{
  "frames": [
    {
      "frame_index": 0,
      "final_text": "text da polish nhung van dung frame"
    }
  ]
}
```

### Rules

- Khong doi su kien tung frame.
- Khong chuyen y frame nay sang frame khac.
- Khong them tinh tiet moi.
- Giu keyword bat buoc cua frame.
- Khong dung `nhan vat`, `nhan vat chinh`, `nam chinh`, `nu chinh`.
- Uu tien `main`, `main nha ta`, `han`, `han ta`, `thanh nien`, `co ta`, `ong ta`, `ong lao`, `doi phuong`.
- Moi `final_text` la 1 cau ngan/vua, hop TTS.
- Neu polish fail hoac validate fail, giu draft va danh dau `polish_status`.

## Tasks

1. Tao helpers trong `DirectorMixin` de build `chunk_context`, `frame_items`, previous/next context.
2. Nang prompt `_run_chapter_polish_editor` thanh editor TTS theo JSON, co project context va chunk context.
3. Nang `_polish_batch_results` dung helpers moi, validate output, update row text va pipeline state.
4. Them test hoi quy cho payload pass 2 va validator giu draft khi output sai.
5. Cap nhat `docs/changes.md` va `docs/current-logic-build.md`.

