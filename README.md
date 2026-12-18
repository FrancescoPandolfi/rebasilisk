<p align="center"><img src="rebasilisk-logo-128.png" alt="Rebasilisk logo" width="96" height="96"></p>

<h1 align="center">Rebasilisk</h1>

A small local web UI for git. Browse branches and a lane-based commit graph with author avatars, read diffs, stage and commit, and group repositories into workspaces. One Python file (standard library only) and one HTML file: no build step, no dependencies.

<p align="center"><img src="docs/showcase.gif" alt="Rebasilisk: commit graph, diffs, staging and committing, branch picker, workspace tabs, light and dark theme" width="100%"></p>

<p align="center"><a href="docs/showcase.mp4">Watch the full-quality video (MP4)</a></p>

> Not affiliated with GitHub, GitLab, GitButler, GitKraken or the Git project. The look is inspired by modern git clients; no code or assets were taken from them.

## Run

```bash
python3 server.py            # then open http://localhost:8765
python3 server.py /path/to/repo   # optional: open a repository right away
```

On macOS you can also double-click `start.command`. Set `PORT=8766` to use another port, `NO_BROWSER=1` to avoid opening a tab.

## macOS app

```bash
./macos/build.sh --install     # builds Rebasilisk.app and copies it to ~/Applications
```

A native window (WKWebView) around the same server: Dock icon, Cmd+Q stops the server, links open in your browser. It needs `python3` and the Xcode command line tools to build. The app keeps its own workspaces in `~/Library/Application Support/Rebasilisk/`. The app is ad-hoc signed, so the first time use right-click, Open.

### Changing the code

The app bundles its own copy of `server.py` and `index.html`, so edits do not reach it until you rebuild (`./macos/build.sh --install`, then quit and reopen the app).

While developing, use the browser version instead: run `python3 server.py` and open `http://localhost:8765`. `index.html` is read on every request, so reloading the page is enough for UI changes; after editing `server.py`, restart the server. Rebuild the app only when you want the final version in it.

## What it does

- Workspaces: named sets of repositories, each repository a tab; a welcome screen to open one when a workspace is empty
- Branches in a searchable picker and an accordion sidebar (local, remote, stashes, tags)
- Commit graph drawn with lanes, merge curves, author avatars and branch badges with tooltips
- Resizable columns and panels, light and dark theme
- Diffs per commit or per file, collapsible hunks
- Stage, unstage, commit, fetch, pull (fast-forward only), push, create and check out branches

Everything runs on your machine. The server only talks to git and, for author photos, to the forge of the repository (GitHub or your GitLab host) and optionally Gravatar.

## Settings (environment variables)

| Variable | Effect |
|---|---|
| `PORT` | server port (default 8765) |
| `NO_BROWSER=1` | do not open the browser on start |
| `REBASILISK_GITLAB_TOKEN` or `GITLAB_TOKEN` | token for the GitLab avatar API when your instance requires sign-in |
| `REBASILISK_ALLOW_GRAVATAR=0` | turn off the Gravatar fallback (it sends a SHA-256 hash of the author's email to gravatar.com) |

## For contributors and agents

Read `AGENTS.md` and `DESIGN.md` before changing anything visual.

## License

MIT, see `LICENSE`.
