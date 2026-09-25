# AI Crop Two-Tier Review Design

## Goal
Improve AI-generated crop cuts and keep/exclude decisions without allowing uncertain vision results to remove real comic content.

## Design
- Coarse scan keeps chunked Vision analysis, increases chunk overlap from 400px to 600px, and keeps concurrency at 4.
- AI exclusions below confidence 0.60 are ignored. Exclusions from 0.60 to 0.85 are rechecked with a detail-focused Vision request before being accepted.
- Detail review uses the same local chunk image and a stricter prompt focused on preserving dialogue, faces, characters, and short content sections. It may return corrected cuts/exclusions; on failure the original uncertain exclusion is discarded.
- Existing deterministic dead-space/content-density checks remain unchanged, because they are local safeguards rather than model decisions.
- No PDF/HTML is introduced; those formats do not improve the Vision input used by the crop engine.

## Verification
Run rustfmt, cargo check, and the crop pipeline integration test. Confirm low-confidence exclusions are not accepted without a successful detail review and that the existing dead-space behavior remains intact.
