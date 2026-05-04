# UI Design: Batch Writer Settings

## Tổng quan thay đổi

### Hiện tại:
- AI Settings có nhiều field không cần thiết
- Không có cách chọn số frames xử lý 1 lần
- User phải vào settings để thay đổi

### Đề xuất:
- **Bỏ** frame settings khỏi AI Settings Modal
- **Thêm** dropdown "Frames per batch" vào các nút batch run
- **Backend** lưu `writer_batch_size` vào settings
- **Mặc định**: 25 frames (an toàn)

---

## 1. Backend Changes

### 1.1. Settings.py - Thêm writer_batch_size

```python
# app_backend/core/settings.py

@staticmethod
def _default_ai_settings() -> dict:
    return {
        "provider": "openai_compatible",
        "provider_name": "OpenAI Compatible",
        "base_url": "https://api.openai.com/v1",
        "api_key": "",
        "transport_override": "",
        "preset": "agent",
        "auto_fallback": True,
        "fallback_model": "",
        "reviewer_max_chars": 180,
        "writer_batch_size": 25,  # ← NEW: 25/50/75/100
        "memory_rag": {
            "enabled": True,
            "mode": "story",
            "top_k": 5,
            "prefer_recent_frames": True,
        },
        # BỎ: "frames_per_request": 1,  # ← XÓA field này
        "prompt_versions": {...},
        "models": {...},
    }

@staticmethod
def get_writer_batch_size() -> int:
    """Get writer batch size (25/50/75/100)."""
    ai_settings = Settings.get_ai_settings()
    try:
        size = int(ai_settings.get("writer_batch_size", 25))
    except (TypeError, ValueError):
        size = 25
    
    # Clamp to valid values
    if size <= 25:
        return 25
    elif size <= 50:
        return 50
    elif size <= 75:
        return 75
    else:
        return 100

@staticmethod
def set_writer_batch_size(size: int):
    """Set writer batch size."""
    # Validate
    valid_sizes = {25, 50, 75, 100}
    if size not in valid_sizes:
        raise ValueError(f"Invalid batch size: {size}. Must be one of {valid_sizes}")
    
    ai_settings = Settings.get_ai_settings()
    ai_settings["writer_batch_size"] = size
    Settings.set_ai_settings(ai_settings)
```

### 1.2. API Route - Get/Set batch size

```python
# app_backend/api/routes/settings.py

@router.get("/writer-batch-size")
async def get_writer_batch_size():
    """Get current writer batch size."""
    return {"ok": True, "data": {"batch_size": Settings.get_writer_batch_size()}}

@router.post("/writer-batch-size")
async def set_writer_batch_size(request: Request):
    """Set writer batch size."""
    body = await request.json()
    size = body.get("batch_size")
    
    if not isinstance(size, int) or size not in {25, 50, 75, 100}:
        return {
            "ok": False,
            "error": "batch_size must be 25, 50, 75, or 100",
        }
    
    try:
        Settings.set_writer_batch_size(size)
        return {"ok": True, "data": {"batch_size": size}}
    except Exception as e:
        return {"ok": False, "error": str(e)}
```

---

## 2. Frontend Changes

### 2.1. Bỏ frame settings khỏi AI Settings Modal

**File**: `app_desktop/src/pages/editor/EditorAISettingsModal.tsx`

**Xóa**:
- Không còn field "frames_per_request"
- Không còn section về frame processing

**Giữ lại**:
- Provider settings
- Model selection
- Memory RAG (top_k)
- Reviewer max chars
- Fallback model

### 2.2. Thêm Batch Size Selector Component

**File mới**: `app_desktop/src/features/editor/BatchSizeSelector.tsx`

```tsx
import { useState } from "react";
import { Button } from "../../components/ui";

type BatchSize = 25 | 50 | 75 | 100;

const BATCH_SIZE_OPTIONS: Array<{ value: BatchSize; label: string; description: string }> = [
  { value: 25, label: "25 frames", description: "An toàn, chất lượng cao" },
  { value: 50, label: "50 frames", description: "Cân bằng tốc độ/chất lượng" },
  { value: 75, label: "75 frames", description: "Nhanh, cần model tốt" },
  { value: 100, label: "100 frames", description: "Tối đa, chỉ cho model mạnh" },
];

type BatchSizeSelectorProps = {
  currentSize: BatchSize;
  onSelect: (size: BatchSize) => void;
  disabled?: boolean;
};

export function BatchSizeSelector({ currentSize, onSelect, disabled }: BatchSizeSelectorProps) {
  const [isOpen, setIsOpen] = useState(false);

  return (
    <div className="batch-size-selector">
      <button
        type="button"
        className="batch-size-trigger"
        onClick={() => setIsOpen(!isOpen)}
        disabled={disabled}
        aria-label="Chọn số frames xử lý 1 lần"
      >
        <span className="batch-size-label">{currentSize} frames/batch</span>
        <svg className="batch-size-icon" width="12" height="12" viewBox="0 0 12 12">
          <path d="M2 4l4 4 4-4" stroke="currentColor" strokeWidth="1.5" fill="none" />
        </svg>
      </button>

      {isOpen && (
        <div className="batch-size-dropdown">
          {BATCH_SIZE_OPTIONS.map((option) => (
            <button
              key={option.value}
              type="button"
              className={`batch-size-option ${currentSize === option.value ? "active" : ""}`}
              onClick={() => {
                onSelect(option.value);
                setIsOpen(false);
              }}
            >
              <div className="batch-size-option-label">{option.label}</div>
              <div className="batch-size-option-desc">{option.description}</div>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
```

**CSS**: `app_desktop/src/features/editor/BatchSizeSelector.css`

```css
.batch-size-selector {
  position: relative;
  display: inline-block;
}

.batch-size-trigger {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 6px 12px;
  background: var(--bg-secondary);
  border: 1px solid var(--border-primary);
  border-radius: 6px;
  font-size: var(--text-sm);
  color: var(--text-primary);
  cursor: pointer;
  transition: all 0.15s ease;
}

.batch-size-trigger:hover:not(:disabled) {
  background: var(--bg-tertiary);
  border-color: var(--border-hover);
}

.batch-size-trigger:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.batch-size-label {
  font-weight: 500;
  white-space: nowrap;
}

.batch-size-icon {
  opacity: 0.6;
  transition: transform 0.2s ease;
}

.batch-size-trigger:hover .batch-size-icon {
  opacity: 1;
}

.batch-size-dropdown {
  position: absolute;
  top: calc(100% + 4px);
  right: 0;
  min-width: 240px;
  background: var(--bg-primary);
  border: 1px solid var(--border-primary);
  border-radius: 8px;
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.15);
  z-index: 1000;
  overflow: hidden;
}

.batch-size-option {
  display: block;
  width: 100%;
  padding: 10px 14px;
  text-align: left;
  background: transparent;
  border: none;
  cursor: pointer;
  transition: background 0.15s ease;
}

.batch-size-option:hover {
  background: var(--bg-secondary);
}

.batch-size-option.active {
  background: var(--accent-bg);
}

.batch-size-option.active .batch-size-option-label {
  color: var(--accent-primary);
  font-weight: 600;
}

.batch-size-option-label {
  font-size: var(--text-base);
  font-weight: 500;
  color: var(--text-primary);
  margin-bottom: 2px;
}

.batch-size-option-desc {
  font-size: var(--text-xs);
  color: var(--text-tertiary);
  line-height: 1.3;
}
```

### 2.3. Tích hợp vào Ribbon Buttons

**File**: `app_desktop/src/pages/editor/EditorWorkspacePage.tsx`

```tsx
import { BatchSizeSelector } from "../../features/editor/BatchSizeSelector";

// ... trong component

const [writerBatchSize, setWriterBatchSize] = useState<25 | 50 | 75 | 100>(25);

// Load batch size khi mount
useEffect(() => {
  fetchJson<{ batch_size: number }>("/settings/writer-batch-size")
    .then((res) => {
      if (res.ok && res.data) {
        setWriterBatchSize(res.data.batch_size as 25 | 50 | 75 | 100);
      }
    })
    .catch(() => undefined);
}, []);

// Save batch size khi thay đổi
const handleBatchSizeChange = useCallback(async (size: 25 | 50 | 75 | 100) => {
  try {
    const res = await fetchJson("/settings/writer-batch-size", {
      method: "POST",
      body: JSON.stringify({ batch_size: size }),
    });
    if (res.ok) {
      setWriterBatchSize(size);
      showToast(`Đã đặt batch size: ${size} frames`, "success");
    }
  } catch (err) {
    showToast("Không thể lưu batch size", "error");
  }
}, []);

// Trong ribbon "home" tab
<div className="ribbon-group">
  <div className="ribbon-group-header">
    <span>Xử lý hàng loạt</span>
  </div>
  <div className="ribbon-group-content">
    <div className="ribbon-button-row">
      <Button
        variant="primary"
        onClick={handleRunAll}
        disabled={generatorBusy || frames.length === 0}
        loading={jobLaunchPending}
      >
        Run all
      </Button>
      <BatchSizeSelector
        currentSize={writerBatchSize}
        onSelect={handleBatchSizeChange}
        disabled={generatorBusy}
      />
    </div>
    <div className="ribbon-button-row">
      <Button
        variant="secondary"
        onClick={handleRunAllAndRender}
        disabled={generatorBusy || frames.length === 0}
        loading={jobLaunchPending}
      >
        Run all + Render
      </Button>
    </div>
  </div>
</div>
```

**CSS update**: `app_desktop/src/pages/editor/EditorWorkspacePage.css`

```css
.ribbon-button-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}

.ribbon-button-row:last-child {
  margin-bottom: 0;
}
```

---

## 3. UI Flow

### Khi user click "Run all":

```
1. User nhìn thấy:
   ┌─────────────────────────────────┐
   │ [Run all] [25 frames/batch ▼]  │
   │ [Run all + Render]              │
   └─────────────────────────────────┘

2. User click dropdown:
   ┌─────────────────────────────────┐
   │ [Run all] [25 frames/batch ▼]  │
   │           ┌──────────────────┐  │
   │           │ 25 frames        │  │ ← Active
   │           │ An toàn, chất    │  │
   │           │ lượng cao        │  │
   │           ├──────────────────┤  │
   │           │ 50 frames        │  │
   │           │ Cân bằng tốc độ │  │
   │           ├──────────────────┤  │
   │           │ 75 frames        │  │
   │           │ Nhanh, cần model │  │
   │           ├──────────────────┤  │
   │           │ 100 frames       │  │
   │           │ Tối đa, chỉ cho  │  │
   │           │ model mạnh       │  │
   │           └──────────────────┘  │
   └─────────────────────────────────┘

3. User chọn "50 frames":
   - Frontend gọi POST /settings/writer-batch-size
   - Backend lưu vào settings.json
   - UI update: [50 frames/batch ▼]
   - Toast: "Đã đặt batch size: 50 frames"

4. User click "Run all":
   - Backend đọc writer_batch_size từ settings
   - Chia frames thành chunks 50
   - Writer xử lý 50 frames/batch
```

---

## 4. Backend Integration

### 4.1. StoryAgentRuntime sử dụng batch size

```python
# app_backend/services/story_agent_runtime.py

async def _run_writer_phase_batch(
    self,
    *,
    vision_results: list[dict],
    ...
) -> list[dict]:
    """Writer phase với dynamic batch size từ settings."""
    
    # Lấy batch size từ settings
    from app_backend.core.settings import Settings
    batch_size = Settings.get_writer_batch_size()  # 25/50/75/100
    
    self.logger.info(
        "writer_phase_start total_frames=%s batch_size=%s",
        len(vision_results),
        batch_size,
    )
    
    # Chia thành chunks theo batch_size
    chunks = [
        vision_results[i:i+batch_size] 
        for i in range(0, len(vision_results), batch_size)
    ]
    
    all_results = []
    
    for chunk_idx, chunk in enumerate(chunks):
        self.logger.info(
            "writer_chunk_start chunk=%s/%s size=%s",
            chunk_idx + 1,
            len(chunks),
            len(chunk),
        )
        
        # Query RAG cho chunk này
        chunk_query = " ".join([
            v.get("page_visual_reading", {}).get("visual_summary", "")
            for v in chunk
        ])
        
        chapter_rag = self._retrieve_memory(
            story_id=story_runtime["story_id"],
            query_text=chunk_query,
            stage="batch_narrator",
            include_frame_vision=True,
            top_k=15,
        )
        
        # Batch write
        batch_result = await asyncio.to_thread(
            self._run_batch_narration_writer,
            frames_data=chunk,
            chapter_rag=chapter_rag,
            batch_size=len(chunk),  # Pass actual chunk size
            ...
        )
        
        # Handle missing frames
        if batch_result["missing_frames"]:
            for missing_idx in batch_result["missing_frames"]:
                # Retry riêng
                retry_result = await asyncio.to_thread(
                    self._run_story_narration_writer,
                    ...
                )
                # Update result
                ...
        
        all_results.extend(batch_result["results"])
    
    return all_results
```

---

## 5. Token Budget Warning

### Hiển thị warning khi chọn batch size lớn:

```tsx
// Trong BatchSizeSelector component

const getWarningForSize = (size: BatchSize, modelName: string): string | null => {
  const isWeakModel = !modelName.includes("gpt-4") && 
                      !modelName.includes("claude") && 
                      !modelName.includes("gemini");
  
  if (size === 100 && isWeakModel) {
    return "⚠️ 100 frames cần model mạnh (GPT-4o, Claude Opus, Gemini Pro)";
  }
  
  if (size === 75 && isWeakModel) {
    return "⚠️ 75 frames có thể giảm chất lượng với model yếu";
  }
  
  return null;
};

// Hiển thị warning dưới dropdown
{warning && (
  <div className="batch-size-warning">
    {warning}
  </div>
)}
```

---

## 6. Migration

### Khi user upgrade lên version mới:

```python
# app_backend/core/settings.py

@staticmethod
def migrate_old_settings():
    """Migrate old frames_per_request to writer_batch_size."""
    ai_settings = Settings.get_ai_settings()
    
    # Nếu có frames_per_request cũ
    if "frames_per_request" in ai_settings:
        old_value = ai_settings.pop("frames_per_request")
        
        # Không migrate vì logic khác nhau
        # Chỉ set default
        if "writer_batch_size" not in ai_settings:
            ai_settings["writer_batch_size"] = 25
        
        Settings.set_ai_settings(ai_settings)
        
        import logging
        logging.getLogger("MKStudio.Settings").info(
            "Migrated old frames_per_request=%s to writer_batch_size=25",
            old_value,
        )
```

---

## 7. Summary

### Changes:

1. **Backend**:
   - Thêm `writer_batch_size` vào settings (25/50/75/100)
   - Thêm API GET/POST `/settings/writer-batch-size`
   - Bỏ `frames_per_request` cũ
   - Writer phase đọc batch size từ settings

2. **Frontend**:
   - Bỏ frame settings khỏi AI Settings Modal
   - Thêm `BatchSizeSelector` component
   - Tích hợp vào ribbon buttons "Run all"
   - Hiển thị warning cho batch size lớn

3. **UX**:
   - User chọn batch size ngay trên ribbon
   - Không cần vào settings modal
   - Thấy rõ trade-off của từng mốc
   - Settings được lưu persistent

### Benefits:

✅ UI sạch hơn (bỏ field không cần thiết)  
✅ Dễ dùng hơn (dropdown ngay trên button)  
✅ Linh hoạt hơn (4 mốc: 25/50/75/100)  
✅ Rõ ràng hơn (description cho từng mốc)  
✅ An toàn hơn (warning cho batch size lớn)  
