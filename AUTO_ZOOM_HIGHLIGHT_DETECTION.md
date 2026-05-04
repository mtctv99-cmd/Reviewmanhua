# Auto-Detect Highlight Points for Zoom

**Date**: 2026-05-04  
**Idea**: Vision AI tự động detect tọa độ điểm highlight trong ảnh để làm zoom points

---

## Current Zoom Mechanism

### Manual Mode
```
User chọn tay từng điểm zoom trên ảnh
→ Click để đặt zoom point
→ Adjust size/position
→ Lưu coordinates
```

### Auto Mode (Hiện tại)
```
Tự động tạo zoom points dựa trên...?
(Cần kiểm tra implementation hiện tại)
```

---

## Proposed: AI-Powered Highlight Detection

### Concept
```
Vision AI phân tích ảnh
→ Detect "điểm nhấn" quan trọng (faces, objects, text, action)
→ Trả về bounding boxes với confidence scores
→ Convert thành zoom points tự động
```

### Example Output
```json
{
  "frame_index": 0,
  "highlights": [
    {
      "type": "face",
      "bbox": {"x": 120, "y": 80, "width": 150, "height": 180},
      "confidence": 0.95,
      "description": "Nhân vật chính, biểu cảm nghiêm trọng"
    },
    {
      "type": "action",
      "bbox": {"x": 300, "y": 200, "width": 200, "height": 150},
      "confidence": 0.88,
      "description": "Tay đang cầm vật thể phát sáng"
    },
    {
      "type": "text",
      "bbox": {"x": 50, "y": 400, "width": 180, "height": 40},
      "confidence": 0.92,
      "description": "Text bubble với nội dung quan trọng"
    }
  ]
}
```

---

## Technical Feasibility

### Option 1: Extend Vision Prompt (Easiest)

**Current Vision Prompt** (`_vision.py`):
```python
# Hiện tại chỉ yêu cầu mô tả visual
"Describe the visual elements in this comic panel..."
```

**Enhanced Vision Prompt**:
```python
"""
Analyze this comic panel and provide:

1. Visual description (as before)
2. **Highlight points** - Important visual elements with bounding boxes:
   - Faces/characters (especially with strong expressions)
   - Action moments (fighting, dramatic gestures)
   - Important objects (weapons, magical items, plot devices)
   - Text bubbles with key dialogue
   
For each highlight, provide:
- type: "face" | "action" | "object" | "text"
- bbox: {"x": int, "y": int, "width": int, "height": int}
- confidence: float (0-1)
- description: brief explanation why this is important

Return format:
{
  "page_visual_reading": {...},
  "highlights": [
    {
      "type": "face",
      "bbox": {"x": 120, "y": 80, "width": 150, "height": 180},
      "confidence": 0.95,
      "description": "Main character with shocked expression"
    },
    ...
  ]
}
"""
```

**Pros**:
- ✅ Dễ implement (chỉ update prompt)
- ✅ Không cần model mới
- ✅ GPT-4V/Claude có thể làm được

**Cons**:
- ⚠️ Accuracy phụ thuộc vào model
- ⚠️ Bounding box có thể không chính xác 100%

---

### Option 2: Dedicated Object Detection Model (Best Accuracy)

**Architecture**:
```
Comic Panel Image
  ↓
YOLOv8 / Faster R-CNN (fine-tuned on comic data)
  ↓
Bounding boxes + class labels
  ↓
Post-processing (filter by confidence, merge overlaps)
  ↓
Zoom points
```

**Pros**:
- ✅ Accuracy cao (90%+)
- ✅ Fast inference (<100ms per image)
- ✅ Consistent results

**Cons**:
- ❌ Cần train model riêng
- ❌ Cần dataset labeled (1000+ images)
- ❌ Phức tạp hơn

---

### Option 3: Hybrid Approach (Recommended)

**Flow**:
```
1. Vision AI (GPT-4V) → Semantic understanding + rough bounding boxes
2. Local refinement → Adjust bbox dựa trên image processing
3. Confidence filtering → Chỉ giữ highlights có confidence > 0.7
4. Convert to zoom points → Map bbox → zoom coordinates
```

**Implementation**:
```python
# Step 1: Vision AI returns highlights
vision_result = {
    "page_visual_reading": {...},
    "highlights": [
        {"type": "face", "bbox": {...}, "confidence": 0.95, ...},
        {"type": "action", "bbox": {...}, "confidence": 0.88, ...},
    ]
}

# Step 2: Refine bounding boxes (optional)
refined_highlights = refine_bounding_boxes(
    image=frame_image,
    highlights=vision_result["highlights"]
)

# Step 3: Filter by confidence
filtered_highlights = [
    h for h in refined_highlights 
    if h["confidence"] >= 0.7
]

# Step 4: Convert to zoom points
zoom_points = convert_highlights_to_zoom_points(
    highlights=filtered_highlights,
    image_size=(width, height),
    zoom_duration=2.0,  # seconds per zoom
)
```

**Pros**:
- ✅ Balance giữa accuracy và complexity
- ✅ Có thể improve dần (start với Option 1, add refinement sau)
- ✅ Flexible (user có thể adjust confidence threshold)

---

## Integration with Current Pipeline

### 1. Update Vision Phase

**File**: `app_backend/services/story_agent/_vision.py`

**Current**:
```python
def _run_vision_analysis(self, image_path: str, ...):
    # Call AI to analyze image
    result = self.client.chat_json(
        messages=[...],
        response_schema={
            "page_visual_reading": {...},
            "classified_text_blocks": [...]
        }
    )
    return result
```

**Enhanced**:
```python
def _run_vision_analysis(self, image_path: str, detect_highlights: bool = True, ...):
    # Update response schema
    response_schema = {
        "page_visual_reading": {...},
        "classified_text_blocks": [...],
    }
    
    if detect_highlights:
        response_schema["highlights"] = [
            {
                "type": "string",
                "bbox": {"x": "int", "y": "int", "width": "int", "height": "int"},
                "confidence": "float",
                "description": "string"
            }
        ]
    
    result = self.client.chat_json(
        messages=[...],
        response_schema=response_schema
    )
    return result
```

---

### 2. Save Highlights to Project Data

**Current project data structure**:
```python
[
    [image_path, narration_text],  # Frame 0
    [image_path, narration_text],  # Frame 1
    ...
]
```

**Enhanced**:
```python
[
    [image_path, narration_text, zoom_points],  # Frame 0
    [image_path, narration_text, zoom_points],  # Frame 1
    ...
]

# zoom_points format:
zoom_points = [
    {
        "x": 120,      # Center X
        "y": 80,       # Center Y
        "scale": 1.5,  # Zoom level
        "duration": 2.0,  # Seconds
        "source": "ai_detected",  # "manual" | "ai_detected" | "auto_generated"
        "type": "face",  # Optional: highlight type
    },
    ...
]
```

---

### 3. UI Integration

**Zoom Tool Window** (`app_desktop/src/features/editor/...`):

**Current**:
```
[Manual Mode] [Auto Mode]
  ↓              ↓
User clicks   Auto generate
```

**Enhanced**:
```
[Manual Mode] [AI Detect] [Auto Mode]
  ↓              ↓            ↓
User clicks   AI suggests   Auto generate
              zoom points
```

**AI Detect Mode UI**:
```typescript
interface ZoomPoint {
  x: number;
  y: number;
  scale: number;
  duration: number;
  source: 'manual' | 'ai_detected' | 'auto_generated';
  type?: 'face' | 'action' | 'object' | 'text';
  confidence?: number;
}

function AIDetectZoomMode() {
  const [detectedPoints, setDetectedPoints] = useState<ZoomPoint[]>([]);
  const [selectedPoints, setSelectedPoints] = useState<Set<number>>(new Set());
  
  const handleDetect = async () => {
    // Call backend to get AI-detected highlights
    const response = await fetchJson(`/projects/current/frames/${frameIndex}/detect-highlights`);
    setDetectedPoints(response.data.zoom_points);
  };
  
  const handleApply = () => {
    // Apply selected zoom points to frame
    const selected = detectedPoints.filter((_, i) => selectedPoints.has(i));
    applyZoomPoints(frameIndex, selected);
  };
  
  return (
    <div>
      <button onClick={handleDetect}>🔍 AI Detect Highlights</button>
      
      {detectedPoints.length > 0 && (
        <div className="detected-points">
          <h3>Detected {detectedPoints.length} highlights:</h3>
          {detectedPoints.map((point, i) => (
            <div key={i} className="point-item">
              <input
                type="checkbox"
                checked={selectedPoints.has(i)}
                onChange={(e) => {
                  const next = new Set(selectedPoints);
                  if (e.target.checked) next.add(i);
                  else next.delete(i);
                  setSelectedPoints(next);
                }}
              />
              <span className={`type-badge ${point.type}`}>{point.type}</span>
              <span className="confidence">{(point.confidence * 100).toFixed(0)}%</span>
              <span className="position">({point.x}, {point.y})</span>
            </div>
          ))}
          <button onClick={handleApply}>✅ Apply Selected ({selectedPoints.size})</button>
        </div>
      )}
    </div>
  );
}
```

---

## Implementation Plan

### Phase 1: Basic AI Detection (Week 1)
- [ ] Update vision prompt để yêu cầu highlights
- [ ] Update response schema để nhận highlights
- [ ] Convert highlights → zoom points
- [ ] Save zoom points to project data
- [ ] Test với 10-20 frames

**Estimated Time**: 4-6 hours

**Files to modify**:
- `app_backend/services/story_agent/_vision.py`
- `app_backend/core/project_manager.py` (save zoom points)
- `app_backend/api/routes/projects.py` (new endpoint)

---

### Phase 2: UI Integration (Week 2)
- [ ] Add "AI Detect" button to zoom tool
- [ ] Show detected highlights với preview
- [ ] Allow user select/deselect highlights
- [ ] Apply selected highlights as zoom points
- [ ] Visual feedback (bounding boxes overlay)

**Estimated Time**: 6-8 hours

**Files to modify**:
- `app_desktop/src/features/editor/...` (zoom tool components)
- `app_desktop/src/api/client.ts` (new API calls)

---

### Phase 3: Refinement (Week 3)
- [ ] Add confidence threshold slider
- [ ] Add highlight type filter (faces only, actions only, etc.)
- [ ] Improve bounding box accuracy với image processing
- [ ] Add "Smart Sort" (sort by importance/confidence)
- [ ] Batch detect cho multiple frames

**Estimated Time**: 4-6 hours

---

## Cost Analysis

### AI API Cost
```
Current: Vision analysis only
→ ~500 tokens per frame
→ $0.01 per frame (GPT-4V)

With Highlight Detection:
→ ~800 tokens per frame (+60%)
→ $0.016 per frame (+60%)

For 100 frames:
→ Current: $1.00
→ With highlights: $1.60
→ Extra cost: $0.60 per 100 frames
```

**Mitigation**: 
- Chỉ detect highlights khi user enable feature
- Cache highlights results (không re-detect mỗi lần)

---

## User Experience

### Before (Current)
```
User: Muốn add zoom cho 100 frames
→ Phải click tay từng frame (100 lần)
→ Hoặc dùng auto mode (không chính xác)
→ Mất 30-60 phút
```

### After (With AI Detect)
```
User: Muốn add zoom cho 100 frames
→ Click "AI Detect Highlights" (1 lần)
→ AI suggest 2-3 zoom points per frame
→ User review và adjust nếu cần
→ Apply cho tất cả frames
→ Mất 5-10 phút
```

**Time Saving**: 80-90% ⚡

---

## Risks & Mitigation

### Risk 1: Bounding box không chính xác
**Mitigation**: 
- Allow user adjust bbox manually
- Show confidence score để user biết độ tin cậy

### Risk 2: Quá nhiều highlights (noise)
**Mitigation**:
- Confidence threshold filter (default 0.7)
- Limit max highlights per frame (default 5)

### Risk 3: AI cost tăng
**Mitigation**:
- Optional feature (user enable khi cần)
- Cache results
- Batch processing để optimize

---

## Recommendation

**Implement Phase 1 (Basic AI Detection) trước**:
- High value: Tiết kiệm 80% thời gian zoom setup
- Medium effort: ~4-6 hours
- Low risk: Chỉ extend vision prompt

**Phase 2 & 3 có thể làm sau** dựa trên feedback từ Phase 1.

---

## Example Prompt for Vision AI

```
Analyze this comic/manga panel and identify important visual highlights for zoom effects.

For each highlight, provide:
1. Type: "face" (character faces with expressions), "action" (dynamic movements), "object" (important items), or "text" (speech bubbles)
2. Bounding box: x, y, width, height (in pixels, relative to image dimensions)
3. Confidence: 0.0 to 1.0 (how important/prominent is this element)
4. Description: Brief explanation why this is a good zoom point

Focus on:
- Character faces with strong emotions
- Action moments (punches, magic effects, dramatic gestures)
- Important objects that drive the plot
- Key dialogue in speech bubbles

Prioritize elements that would benefit from zoom emphasis in a video.
Limit to top 5 most important highlights per panel.

Return JSON format:
{
  "highlights": [
    {
      "type": "face",
      "bbox": {"x": 120, "y": 80, "width": 150, "height": 180},
      "confidence": 0.95,
      "description": "Main character shocked expression"
    },
    ...
  ]
}
```

---

**End of Analysis**
