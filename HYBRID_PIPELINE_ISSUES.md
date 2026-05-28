# HYBRID PIPELINE IMPLEMENTATION ISSUES REPORT

## Ngày phân tích: 2026-05-15

---

## 🔴 CRITICAL ISSUES

### 1. writer_batch.py - AI Client Handling

**Vấn đề**: Logic check async/sync không đầy đủ

**Code hiện tại** (line 235-245):
```python
if hasattr(self.ai_client, 'chat') and asyncio.iscoroutinefunction(self.ai_client.chat.completions.create):
    response = await self.ai_client.chat.completions.create(**params)
elif hasattr(self.ai_client, 'chat'):
    loop = asyncio.get_event_loop()
    response = await loop.run_in_executor(
        None,
        lambda: self.ai_client.chat.completions.create(**params)
    )
else:
    raise ValueError("AI client does not support chat completions")
```

**Vấn đề**:
- ❌ `asyncio.iscoroutinefunction()` không hoạt động với bound methods
- ❌ Cần dùng `inspect.iscoroutinefunction()` hoặc check `asyncio.iscoroutine()`
- ❌ Không handle trường hợp client có method `create_completion()` thay vì `chat.completions.create()`

**Fix cần thiết**:
```python
import inspect

# Check if method is async
if hasattr(self.ai_client, 'chat'):
    create_method = self.ai_client.chat.completions.create
    if inspect.iscoroutinefunction(create_method):
        response = await create_method(**params)
    else:
        loop = asyncio.get_event_loop()
        response = await loop.run_in_executor(None, lambda: create_method(**params))
else:
    raise ValueError("AI client does not support chat completions")
```

---

### 2. vision_batch.py - EvidencePacket Structure Handling

**Vấn đề**: Không validate EvidencePacket structure đầy đủ

**Code hiện tại** (line 107-117):
```python
except Exception as e:
    _logger.error(f"Error processing frame {frame['frame_index']}: {e}")
    # Create empty evidence packet on error
    results[frame] = EvidencePacket(
        frame_index=frame["frame_index"],
        characters=[],
        ocr_text="",
        scene_description="",
        visual_elements=[],
        mood="",
        action_summary="",
    )
```

**Vấn đề**:
- ❌ Không check xem vision_adapter có trả về đúng EvidencePacket không
- ❌ Không validate required fields
- ❌ Không handle trường hợp vision_adapter trả về dict thay vì EvidencePacket

**Fix cần thiết**:
```python
async def _process_single_frame(self, frame: dict[str, Any], story_context: dict[str, Any]) -> EvidencePacket:
    from app_backend.adapters.ai.openai_compatible_adapter import VisionInput
    
    vision_input = VisionInput(
        image_path=frame["media_path"],
        frame_index=frame["frame_index"],
        story_context=story_context,
    )
    
    # Call vision adapter
    if asyncio.iscoroutinefunction(self.vision_adapter.analyze_frame):
        result = await self.vision_adapter.analyze_frame(vision_input)
    else:
        result = self.vision_adapter.analyze_frame(vision_input)
    
    # Validate and convert to EvidencePacket if needed
    if isinstance(result, dict):
        result = EvidencePacket(**result)
    elif not isinstance(result, EvidencePacket):
        raise ValueError(f"Vision adapter returned invalid type: {type(result)}")
    
    # Validate required fields
    if not hasattr(result, 'frame_index'):
        result.frame_index = frame["frame_index"]
    
    return result
```

---

### 3. context_aggregator.py - Utils Functions Usage

**Vấn đề**: Không dùng đúng các utils functions

**Code hiện tại** (line 67-75):
```python
def _extract_opener(self, text):
    match = re.match(r"^([^,.!?]{3,30})[,.]?", text)
    if match:
        return match.group(1).strip().lower()
    return ""
```

**Vấn đề**:
- ❌ Duplicate logic với `utils.detect_repeated_opener()`
- ❌ Không consistent với utils pattern

**Code hiện tại** (line 195-198):
```python
must_avoid = []
if previous_texts:
    repeated = detect_repeated_opener("", previous_texts)
    if repeated:
        must_avoid.append(repeated)
```

**Vấn đề**:
- ❌ Gọi `detect_repeated_opener("", previous_texts)` với empty text - sai logic
- ❌ Cần pass current text để detect, nhưng chưa có current text tại thời điểm này

**Fix cần thiết**:
```python
# Trong _create_frame_context, không detect repeated opener ở đây
# Vì chưa có generated text. Nên move logic này sang post_processor

must_avoid = []
# Remove this logic - will be handled in post_processor
```

---

### 4. post_processor.py - Thiếu Logic từ Reference App

**So sánh với Reference App**:

Reference App có các features:
1. ✅ Noise token normalization
2. ✅ OCR compression
3. ✅ Speech verb inference
4. ✅ Punctuation normalization
5. ✅ Anti-repetition guards
6. ❌ **Character name stabilization** (THIẾU)
7. ❌ **Memory threading** (THIẾU)
8. ❌ **Connector diversity enforcement** (THIẾU)

**Thiếu trong MK Studio**:

#### 4.1. Character Name Stabilization

Reference App code:
```javascript
// Fuzzy match character names to canonical names
function stabilizeCharacterNames(text, characterMemory) {
    for (const [variant, canonical] of Object.entries(characterMemory)) {
        const pattern = new RegExp(variant, 'gi');
        text = text.replace(pattern, canonical);
    }
    return text;
}
```

MK Studio có method `normalize_character_names()` nhưng:
- ❌ Không được gọi trong `process_batch()`
- ❌ Cần integrate vào main flow

**Fix**:
```python
def process_batch(self, texts, frame_contexts, character_mapping=None):
    _logger.info(f"Post-processing {len(texts)} texts")
    processed = []
    for i, text in enumerate(texts):
        frame_ctx = frame_contexts[i] if i < len(frame_contexts) else None
        cleaned = self._process_single(text, frame_ctx)
        processed.append(cleaned)
    
    # Apply character name normalization
    if character_mapping:
        processed = self.normalize_character_names(processed, character_mapping)
    
    # Apply anti-repetition
    processed = self._apply_anti_repetition(processed)
    return processed
```

#### 4.2. Memory Threading

Reference App:
```javascript
let workingMemory = initialMemory;
for (const frame of frames) {
    const result = await processFrame(frame, workingMemory);
    workingMemory = result.nextMemory;  // Thread memory through
}
```

MK Studio:
- ❌ Không có memory threading mechanism
- ❌ `previous_texts` được pass nhưng không update incrementally

**Fix cần thiết**: Thêm memory threading vào engine.py

#### 4.3. Connector Diversity Enforcement

Reference App có logic force diversity của connectors:
```javascript
const CONNECTORS = ["Trong khi đó", "Lúc này", "Ngay lập tức", "Đột nhiên"];
function enforceConnectorDiversity(texts) {
    const usedConnectors = new Set();
    return texts.map(text => {
        const opener = extractOpener(text);
        if (CONNECTORS.includes(opener) && usedConnectors.has(opener)) {
            // Replace with unused connector or remove
            text = replaceOpener(text, findUnusedConnector(usedConnectors));
        }
        usedConnectors.add(opener);
        return text;
    });
}
```

MK Studio:
- ❌ Chỉ có `_rephrase_opener()` remove connectors
- ❌ Không enforce diversity

---

## 🟡 MEDIUM ISSUES

### 5. Type Hints Không Đầy Đủ

**vision_batch.py**:
```python
# Line 17: Missing return type for dict key
async def _process_batches_parallel(
    self,
    batches: list[list[dict[str, Any]]],
    story_context: dict[str, Any],
) -> dict[dict[str, Any], EvidencePacket]:  # ❌ dict cannot be key
```

**Fix**:
```python
) -> dict[int, EvidencePacket]:  # Use frame_index as key
```

**writer_batch.py**:
```python
# Line 235: Missing import for inspect
import asyncio  # ✅
import inspect  # ❌ MISSING
```

**repairer.py**:
```python
# Same issue with async check
import inspect  # ❌ MISSING
```

---

### 6. Error Handling Edge Cases

#### 6.1. vision_batch.py - Cache Key Collision

**Code hiện tại**:
```python
results: dict[int, EvidencePacket] = {}
frames_to_process = []

for frame in frames:
    frame_idx = frame["frame_index"]
    image_hash = frame.get("image_hash") or compute_image_hash(frame["media_path"])
    
    if image_hash and image_hash in self._cache:
        results[frame_idx] = self._cache[image_hash]
```

**Vấn đề**:
- ❌ Nếu `compute_image_hash()` fail và return "", sẽ cache với key ""
- ❌ Có thể gây cache collision

**Fix**:
```python
if image_hash and image_hash in self._cache:
    results[frame_idx] = self._cache[image_hash]
    _logger.debug(f"Cache hit for frame {frame_idx}")
elif not image_hash:
    _logger.warning(f"Could not compute hash for frame {frame_idx}, skipping cache")
    frames_to_process.append({**frame, "image_hash": None})
else:
    frames_to_process.append({**frame, "image_hash": image_hash})
```

#### 6.2. writer_batch.py - JSON Parsing Fallback

**Code hiện tại** (line 270-280):
```python
except json.JSONDecodeError:
    # Try to extract JSON from markdown fence
    import re
    match = re.search(r"```json\s*(.+?)\s*```", response, re.DOTALL)
    if match:
        data = json.loads(match.group(1))
        ...
    
    raise ValueError("Could not parse batch response")
```

**Vấn đề**:
- ❌ Nếu JSON trong markdown fence cũng invalid, sẽ raise unhandled JSONDecodeError

**Fix**:
```python
except json.JSONDecodeError:
    import re
    match = re.search(r"```json\s*(.+?)\s*```", response, re.DOTALL)
    if match:
        try:
            data = json.loads(match.group(1))
            if "narrations" in data:
                narrations = data["narrations"]
                if len(narrations) == expected_count:
                    return [n["text"] for n in narrations]
        except json.JSONDecodeError as e:
            _logger.error(f"Failed to parse JSON from markdown: {e}")
    
    raise ValueError("Could not parse batch response")
```

#### 6.3. context_aggregator.py - Empty Evidence Handling

**Code hiện tại** (line 88-92):
```python
def _extract_shared_setting(self, evidence_packets: list[EvidencePacket]) -> str:
    settings = []
    for evidence in evidence_packets:
        if hasattr(evidence, 'scene_description') and evidence.scene_description:
            settings.append(evidence.scene_description)
    
    if not settings:
        return ""
    
    # Use first frame's setting as base
    return settings[0][:100]
```

**Vấn đề**:
- ❌ Nếu tất cả evidence packets đều empty, shared_setting = ""
- ❌ Có thể gây prompt quality thấp

**Fix**:
```python
if not settings:
    _logger.warning("No scene descriptions found in evidence packets")
    return "unknown setting"  # Fallback value

# Use first frame's setting as base
return settings[0][:100]
```

---

## 🟢 MINOR ISSUES

### 7. Code Style và Consistency

#### 7.1. Import Order

**post_processor.py**:
```python
from __future__ import annotations
import logging
import re
from typing import Any
```

**writer_batch.py**:
```python
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any
```

**Inconsistency**: Một số file có blank line sau `__future__`, một số không

**Fix**: Standardize theo PEP 8

#### 7.2. Logger Naming

**Inconsistent naming**:
- `MKStudio.HybridPipeline.Engine`
- `MKStudio.HybridPipeline.VisionBatch`
- `MKStudio.HybridPipeline.WriterBatch`

**Better**: Use module name
```python
_logger = logging.getLogger(__name__)
```

#### 7.3. Magic Numbers

**context_aggregator.py** (line 147):
```python
if overlap < 0.3:  # Less than 30% overlap
    return i
```

**Fix**: Define as constant
```python
SCENE_BOUNDARY_THRESHOLD = 0.3

if overlap < SCENE_BOUNDARY_THRESHOLD:
    return i
```

---

## 📋 SUMMARY

### Critical Issues (Must Fix)
1. ❌ writer_batch.py: Fix async/sync client detection
2. ❌ vision_batch.py: Validate EvidencePacket structure
3. ❌ context_aggregator.py: Fix detect_repeated_opener usage
4. ❌ post_processor.py: Add character name stabilization to flow
5. ❌ post_processor.py: Add memory threading mechanism
6. ❌ post_processor.py: Add connector diversity enforcement

### Medium Issues (Should Fix)
7. ⚠️ Type hints: Fix dict key types, add missing imports
8. ⚠️ Error handling: Cache collision, JSON parsing, empty evidence

### Minor Issues (Nice to Have)
9. ℹ️ Code style: Import order, logger naming, magic numbers

---

## 🔧 RECOMMENDED FIXES ORDER

1. **Phase 1 - Critical Fixes** (1-2 hours)
   - Fix async/sync detection in writer_batch.py and repairer.py
   - Fix EvidencePacket validation in vision_batch.py
   - Remove incorrect detect_repeated_opener call in context_aggregator.py
   - Add character_mapping parameter to engine and post_processor

2. **Phase 2 - Feature Completion** (2-3 hours)
   - Implement memory threading in engine.py
   - Implement connector diversity in post_processor.py
   - Add comprehensive error handling

3. **Phase 3 - Polish** (1 hour)
   - Fix type hints
   - Standardize code style
   - Add missing docstrings

**Total estimated time**: 4-6 hours

---

## ✅ TESTING CHECKLIST

After fixes:
- [ ] Test with async AI client (OpenAI)
- [ ] Test with sync AI client (local model)
- [ ] Test with invalid EvidencePacket
- [ ] Test with empty evidence packets
- [ ] Test character name normalization
- [ ] Test connector diversity
- [ ] Test cache collision scenarios
- [ ] Test JSON parsing fallbacks
- [ ] Run full test suite
- [ ] Integration test with real data

