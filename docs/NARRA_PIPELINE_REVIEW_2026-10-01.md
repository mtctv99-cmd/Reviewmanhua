# Narra / TTS pipeline review — 2.0.15

## Evidence

- Saved project 281–300: 1,151 frames, 129 scripts, 126 audio files, 12 chunks. No audio file <=256 bytes. One sampled file contains PCM 22,050Hz mono, duration 5.724s.
- No running local listener on 127.0.0.1:8765 during inspection; these are persisted counts, not live job telemetry.
- Sept 29 benchmarks (20 frames): batch 5 spent 582.9s in Vision out of 635.2s; batch 8 spent 629.2s out of 668.9s. Older measurements, not a benchmark of this release.
- Current configuration: 3 images per AI batch, analyst gemini-3.1-pro, narrator gemini-3.8-flash. Server lists gemini-3.5-flash-lite; runtime settings/model priorities were not changed.

## Integrated fixes

- Three concurrent Vision batches with continuous refill. Maximum six uncommitted batches, including in-flight, completed and currently writing batches. This bounds memory and provider work while an early frame is slow.
- Vision uses immutable story/seed context; writer alone updates rolling context, in original frame order. Optional Vision conversations are isolated per batch. Existing ordered writer session remains intact.
- Cancellation drops outstanding Vision futures. Vision failure retains already committed results; missing image inputs and empty visual evidence stop instead of inventing story text.
- TTS validates an audio stream and finite duration >0.1s using ffprobe; 20s probe deadline kills a hung child on drop. Validation applies to reused files, newly generated audio, and the public batch TTS method.
- Missing/invalid audio is retried, then stops with the frame number. It never increases TTS completion by silently substituting a mute scene.
- Limit TTS receive to fewer than three active batches, so waiting for a fourth slot cannot block draining completed batches.
- Integrate the existing whole-stage AI deadline (maximum 240s) and watchdog distinction between upstream Narra/TTS progress and idle render queue.
- Integrate reviewed narrator context/OCR prompt fixes: previous events are past context; system/caption text stays intact.

## Checks

- cargo check --lib: passed.
- cargo test --lib: 74 passed, including a 12-frame mock with deliberately reordered Vision responses, maximum three concurrent requests, bounded lookahead, cancellation and partial-result failure.
- Audio fixture test: WAV/PCM bytes named .mp3 accepted; corrupt and missing files rejected.
- npx tsc --noEmit: passed. git diff --check: passed.
- Release installer is built from the committed source in an isolated checkout, excluding unrelated working-tree UI/render changes.

## Limits

No claim of a 3x production speedup, full real-project completion, Flash Lite OCR quality, or installation/reproduction on the other machine. Those require the running app and real provider timings. Logs now record separate Vision/writer elapsed milliseconds per batch.
