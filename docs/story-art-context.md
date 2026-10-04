# Story Art: sessions and chapter context (2.0.29)

A story owns its character profiles, writing instructions, lore, AI session registry, and saved narration context from each project. Projects keep their images and render artifacts.

- Session key: story + role (vision/writer) + provider ID + model. Tier ordering is not part of the key.
- Allocate the session just before the first actual request to that target. Retries reuse it. A fallback target gets its own persisted session only when called.
- The local registry records created/ok/failed status, not provider secrets or an upstream transcript. The request sends the stored ID as X-Session-ID.
- Linked stories use ordered Vision calls and ordered Writer calls. Vision can run ahead of Writer. Runs sharing a story are serialized to prevent simultaneous conversation mutation.
- After each accepted writer batch, save the rolling summary and recent narrations under story/project. A new project starts independently; select its predecessor in Story Art. The choice is persisted and rejects cycles/cross-story links. Resume uses checkpoints strictly before the requested frame. Existing local recent narration takes priority over inherited recent narration.
- Profile UI lists actual registered sessions and saved project contexts. An unused target has no registry entry.
- Provider conversation retention is controlled by the provider. Keeping an ID locally does not extend that retention. Requests still contain explicit context.
- The SQLite story database is local to the machine. A .mk file links a story ID; it does not embed this database. Cross-machine transfer/export is not added in this release.
- Existing narration text is not rewritten, and character profiles are not automatically created from uncertain AI observations.

Checks in 2.0.29: 101 Rust library tests and 29 frontend tests passed; TypeScript noEmit passed; synchronized version metadata. Router mock verifies four primary attempts share a header and fallback uses a different stored header. Database checks cover lazy creation, reuse, separate roles/models, status, saved chapter context, and legacy migration.


## Audit corrections in 2.0.28

- Keep character ID, name, confidence and appearance separately. Low-confidence identities cannot be promoted to a confirmed speaker by the parser.
- Pass recent narration and refreshed rolling context to linked-story Vision. Bridge existing narration between missing-frame batches before writing the next batch.
- Explicit Bible aliases are normalized only outside quoted OCR source text.
- Reject incorrect frame IDs rather than remapping by array position.
- Respect configured Vision providers; no hidden hardcoded provider if all selected models are text-only.
- Keep circuit-breaker health separate for Vision and Writer and refresh provider identity mapping with settings.
- Waiting for a story conversation lock remains cancellable. Persist project results before publishing progress, then save context transactionally. Context/project write failures stop the run with committed partial results.
- Expanded engine mock exercises two linked projects, session reuse, Vision ordering, gap context and cancellation while waiting for a story lock. Database tests exercise persistence after reopening and fixed predecessor selection.

Live engine audit: two trials of 50 actual comic frames, split into 25+25 project calls per trial. Each trial returned all 50 frames in approximately 163 seconds with two stored sessions and no narration fallback. First trial had an empty Bible and one mixed romanized main-character name. Second trial used final code plus three image-confirmed character profiles, and no tested romanized main-name variants appeared outside quotes. These trials change both code and Bible, so they do not isolate the effect of either. They do not verify the installed UI, TTS or final video rendering. Full-story correctness and a complete character/lore catalog remain separate quality work.

## Stability delivery in 2.0.29

See [the stability contract](NARRA_STABILITY_CONTRACT.md) and [release evidence](NARRA_RELEASE_2.0.29.md). Rewind/incomplete run/changed prompt or context retires sessions and restores only past checkpoints. Exhausted Writer tiers stop instead of constructing a generic rescue. Actual provider/model and source OCR are retained with narration provenance. Project and scene identity are checked at durable commits; Narra-only and full render share global scene order. TTS cache requires text/engine/voice metadata.
