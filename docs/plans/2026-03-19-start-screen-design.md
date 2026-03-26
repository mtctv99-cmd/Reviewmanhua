## Start Screen Redesign

Date: 2026-03-19

### Goal

Redesign the MK Studio start screen into a simple, professional entry surface that feels unified and clean.

### Approved Direction

Option A: Minimal professional layout.

- Use a single dark surface for the full screen and the start panel.
- Remove blur, translucent glass styling, and the detached outer white frame feeling.
- Keep the visual system in one tone with MK Studio's existing orange accent.
- Focus the screen on the two main actions: create a new project or open an existing one.
- Keep a compact recent projects list below the primary actions.
- Remove the tools panel from the start screen.

### UI Structure

1. Drag strip and brand block at the top.
2. Short supporting text under the product name.
3. Two primary actions in the center:
   - New Project
   - Open Project
4. Compact recent projects section below.
5. Small close action in the footer.

### Interaction Rules

- `New Project` opens the existing create-project dialog.
- `Open Project` keeps the current file picker flow.
- Clicking a recent project opens it directly.
- Empty recent state should stay lightweight and unobtrusive.
- The create dialog should match the new solid dark visual style.

### Non-Goals

- No backend changes.
- No changes to editor routing or project-open logic.
- No tools dashboard on the start screen.

### Validation

- `app_desktop` build must pass after the refactor.
