<p align="center"><img src="rebasilisk-logo-128.png" alt="Rebasilisk logo" width="96" height="96"></p>

<h1 align="center">Rebasilisk</h1>

<p align="center"><b>A fast, good-looking git client that runs in your browser.</b><br>
One Python file and one HTML file. No install, no build step, no dependencies.</p>

<p align="center"><img src="docs/showcase.webp" alt="Rebasilisk: commit graph, diffs, staging and committing with click highlights and zooms, branch picker, workspace tabs, light and dark theme" width="100%"></p>

<p align="center"><a href="docs/showcase.mp4">Watch the full-quality video (MP4)</a></p>

Rebasilisk gives you the parts of a desktop git client you use every day: a clear commit graph, readable diffs, staging and committing, branches, merges and rebases. It starts in a second with `python3 server.py`, keeps everything on your machine and works with any repository you already have.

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

- **Commit graph**: lanes, merge curves, author avatars and branch and tag badges, with the uncommitted changes on top
- **Diffs**: per commit or per file, collapsible hunks, syntax colours, image previews
- **Stage and commit**: pick files with a checkbox, write the message, commit or amend, discard changes
- **Branches**: searchable picker and sidebar with local and remote branches, tags, stashes, worktrees and open pull or merge requests; create, rename, delete, check out, reset to upstream
- **Merge and rebase** from the branch menu, with a conflict editor to resolve conflicts, then continue or abort
- **Sync**: fetch, push, and pull as merge, fast-forward only or rebase (you choose the default)
- **Workspaces**: named sets of repositories, one tab per repository
- **Comfortable**: resizable panels and columns, light and dark theme, native macOS app

Authors follow git's `.mailmap` (the repo's own file, or `mailmap.file` in your git config), so someone who commits under a personal email can be mapped to their work identity and its photo.

Everything runs on your machine. The server only talks to git and, for author photos and the list of open pull requests, to the forge of the repository (GitHub or your GitLab host), and optionally to Gravatar.

## Settings (environment variables)

| Variable | Effect |
|---|---|
| `PORT` | server port (default 8765) |
| `NO_BROWSER=1` | do not open the browser on start |
| `REBASILISK_GITLAB_TOKEN` or `GITLAB_TOKEN` | token for the GitLab API (author photos, merge requests) when your instance requires sign-in |
| `REBASILISK_ALLOW_GRAVATAR=0` | turn off the Gravatar fallback (it sends a SHA-256 hash of the author's email to gravatar.com) |

## For contributors and agents

Read `AGENTS.md` and `DESIGN.md` before changing anything visual.

## License

MIT, see `LICENSE`.

---

Built by [Francesco Pandolfi](https://francescopandolfi.it/).
