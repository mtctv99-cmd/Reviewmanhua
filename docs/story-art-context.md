# Story Art: sessions and chapter context (2.0.27)

A story owns its character profiles, writing instructions, lore, AI session registry, and saved narration context from each project. Projects keep their images and render artifacts.

- Session key: story + role (vision/writer) + provider ID + model. Tier ordering is not part of the key.
- Allocate the session just before the first actual request to that target. Retries reuse it. A fallback target gets its own persisted session only when called.
- The local registry records created/ok/failed status, not provider secrets or an upstream transcript. The request sends the stored ID as X-Session-ID.
- Linked stories use ordered Vision calls and ordered Writer calls. Vision can run ahead of Writer. Runs sharing a story are serialized to prevent simultaneous conversation mutation.
- After each accepted writer batch, save the rolling summary and recent narrations under story/project. A new project using that story takes context from the most recently updated other project. Existing local recent narration takes priority over inherited recent narration.
- Profile UI lists actual registered sessions and saved project contexts. An unused target has no registry entry.
- Provider conversation retention is controlled by the provider. Keeping an ID locally does not extend that retention. Requests still contain explicit context.
- The SQLite story database is local to the machine. A .mk file links a story ID; it does not embed this database. Cross-machine transfer/export is not added in this release.
- Existing narration text is not rewritten, and character profiles are not automatically created from uncertain AI observations.

Checks: 89 Rust library tests passed, TypeScript noEmit passed, synchronized 2.0.27 version metadata. Router mock verifies four primary attempts share a header and fallback uses a different stored header. Database checks cover lazy creation, reuse, separate roles/models, status, saved chapter context, and legacy migration.
