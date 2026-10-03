# Narra stability contract

## Rules

1. A job owns a project ID and the ordered chapter/scene/image mapping captured at start. Changes to that identity stop commits. Two Narra/render jobs cannot mutate the same project concurrently in one process.
2. Publish accepted batch progress only after committing the correct `.mk`. Save errors fail the run. Story checkpoints are saved transactionally after the project batch, and a failed checkpoint is visible as a stopped run.
3. Narra-only and full render use the same flattened scene order across chapters. Per-frame provenance stores the actual writer provider/model, prompt contract version, Vision evidence, original OCR and translated OCR.
4. No fabricated facts-to-script rescue after exhausted Writer tiers or invalid sanitized text. Stop with committed partial results. Vision semantic/translation failures and invalid Writer responses participate in router retry/fallback.
5. Retry is initial request plus at most three retries per tier. The whole stage deadline can interrupt attempts for stalled services; it takes precedence over the attempt count.
6. Session registry is keyed by actual provider ID/model and role. A rewind, changed context/prompt/image metadata, return to another branch or incomplete run retires upstream sessions. Legacy sessions without a run fingerprint are retired on the first upgrade run while preserving a valid past checkpoint. Checkpoints strictly before the first target frame restore past context. Ordinary successful forward continuation can reuse sessions.
7. Chapter predecessor is explicit and persisted, with same-story validation and cycle rejection. A new project starts independently until the user selects a predecessor. Older pinned choices remain available.
8. Preserve story OCR, including interjections and sound effects. Watermarks/irrelevant OCR remain excluded. Sound effects cannot be attributed as character speech. Translated text must be suitable for Vietnamese TTS; original OCR is retained separately.
9. Low-confidence candidate names are not presented as confirmed names to Writer. Conflicting aliases are not arbitrarily assigned to a character. This does not prove a high-confidence Vision identity is correct.
10. TTS reuse requires matching prepared text, engine and voice metadata plus valid audio. Batch TTS writes the same metadata as single TTS.

## Before merging narration changes

Run `./scripts/check_narra_regression.ps1`. The GitHub workflow runs this deterministic gate on push/PR to `v2`; its remote execution must be inspected separately before claiming CI success.

Any confirmed logic defect must get a reproducing regression test. Prompt changes automatically alter the context fingerprint, and should also be reviewed on the same real frame fixtures. Do not equate valid JSON or green unit tests with correct story narration.

For real-provider validation, use `narra_stability_bench <project.mk> <output-directory>` with a SQLite backup named `story_snapshot.db` in that output directory. This uses the actual configured tiers and a copied Story Art, never the live project/session DB for generated results. Its current fixed sample is source frames 67–116, split into two projects. `narra_pipeline_smoke` validates six source frames across two chapters, persisted provenance, real TTS/render and a second resume run. Outputs and provider credentials must not be committed. Do not distribute the copied database.

## Practical boundaries

- Story Art/session registry is local to the machine. These changes do not add cross-machine synchronization or distribute the live database.
- OS locks protect processes using the same local database. They do not coordinate independently copied databases on multiple computers.
- Image invalidation uses path, size and modification time; it does not read/hash every image in a large Drive project.
- Story fields/Bible/lore are captured at run start; edits apply to the next run. Configured tier changes can be resolved between batches.
- Lore is scoped to the selected story and bounded for prompts. Global memory is not silently injected into a linked story.
- Vietnamese narration is the supported writing language; TTS preparation notes guide prose, while voice settings control the voice.
- Render cache/codec validation and semantic correctness over a full story require separate real artifacts and review. A six-frame backend pipeline smoke is not installed GUI or affected-machine proof.
