# Agent instructions — LocalLLM Optimiser

Project-specific rules for agents working in this repository. They supplement
the global agent rules; the stricter rule wins.

## Web UI verification

- **Do not judge layout from the OpenCode side-panel preview.** Its width and
  aspect ratio differ from normal user usage and can hide overflow, wrapping,
  clipping and responsive-layout bugs.
- Check the UI in a **full-size browser tab/window** at a representative
  desktop viewport (for example `1440x900`) and at least one mobile width
  (for example `390x844`). For full-page evidence, capture a full-page
  screenshot.
- Use the side panel only for quick DOM/text checks (does the element exist,
  what does the API return). Never use it to accept or reject a layout.
- When a layout claim is part of a review, state the viewport(s) used and
  whether the check was full-size or side-panel.

## Other project rules

- Read `docs/DEVELOPMENT.md` before changing the repository layout or test
  commands; it documents both test roots, the optional external tools and the
  local-data directories.
- Preserve `results/`, `data/`, `benchmarks/vision/` and committed benchmark
  artifacts. They are runtime data or evidence, not disposable clutter.
- Do not commit or push without explicit user consent. Do not force-push.
