# Rebasilisk: instructions for agents

Local web UI for git (branches, commit graph, diffs). Python standard library server (`server.py`) plus a single-file front end (`index.html`). No build step, no dependencies.

## Graphics and styling

**Read [DESIGN.md](DESIGN.md) before changing anything visual.** The UI imitates GitButler's dark theme. Key points: use only the CSS tokens in `:root`, floating rounded panels, teal for selection only, tinted status chips, dotted empty states. Do not add colors, fonts or libraries without updating DESIGN.md.

## Code notes

- Class names and `var(--...)` names are used by HTML generated in the JS of `index.html`; when restyling, change CSS values, not class names.
- Keep comments ASCII-only.
- The commit graph is laid out in the page (`layoutGraph`), the server only returns commits with parents; see DESIGN.md.
- Run with `python3 server.py` and check the result in the browser at `http://localhost:8765`.
- Do not rely on the `dblclick` event for elements that a click re-renders (sidebar branches): the node is replaced between the two clicks and the browser never fires it. Check `e.detail >= 2` in the click handler instead (see `checkoutLeaf`).
- `macos/` builds the desktop app (`macos/build.sh`); it bundles `server.py` and `index.html`, so rebuild after changing them. While developing, test with `python3 server.py` in the browser (reload for `index.html`, restart for `server.py`); rebuild the app only at the end. `REBASILISK_CONFIG` overrides the config file path.
