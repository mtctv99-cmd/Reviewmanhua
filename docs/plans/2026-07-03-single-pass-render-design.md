# Design: Hybrid Chunking Render Pipeline

## 1. Overview
Instead of rendering one giant video containing all frames at once (risking OOM and loss of cache benefits), partition the project frames into groups of chunks (e.g., 12 frames per chunk).
Apply Single-Pass rendering inside each chunk to produce intermediate chunk `.mp4` files. Combine these chunks using copy-demuxing (instantaneous, no re-encoding).

## 2. Dynamic Chunk Allocation
* **Chunk size ($C$)**: 12 frames (configurable).
* For a project of $N$ frames, identify chunks:
  * Chunk 0: Frames $[0..11]$ -> `chunk_000.mp4`
  * Chunk 1: Frames $[12..23]$ -> `chunk_001.mp4`
  * ...
* **Caching**: Compute a composite hash for each chunk (combining MD5 of all source assets and texts within the chunk).
  * If the chunk's state matches, reuse the existing `chunk_xxx.mp4` file.
  * If any frame inside the chunk changes, only re-render that specific chunk.

## 3. High-Speed Merging (Fast Concat)
* Use the FFmpeg `concat` demuxer to join chunk files.
* Since all chunks share identical video properties (fps, width, height, codec), they are stitched using `-c copy` (re-encoding free).

## 4. Post-processing Chain
* Burn subtitles and apply logo overlay on the unified video in a single, final post-processing step.
