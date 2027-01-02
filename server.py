#!/usr/bin/env python3
"""Rebasilisk: local interface for branches, commits and diffs. Standard library only."""
import hashlib
import json
import os
import uuid
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.environ.get("REBASILISK_CONFIG") or os.path.join(HERE, "config.json")
LOCK = threading.Lock()
STATE = {"repo": None}                 # repo of the request being handled (set under LOCK)
CONFIG = {"workspaces": [], "active": None, "recent": [], "tokens": {}}   # a workspace = a named set of repositories (tabs)


def new_id():
    return uuid.uuid4().hex[:8]


def ensure_workspace():
    if not CONFIG["workspaces"]:
        CONFIG["workspaces"].append({"id": "default", "name": "Default", "repos": []})
    if not any(w["id"] == CONFIG["active"] for w in CONFIG["workspaces"]):
        CONFIG["active"] = CONFIG["workspaces"][0]["id"]


def active_ws():
    ensure_workspace()
    return next(w for w in CONFIG["workspaces"] if w["id"] == CONFIG["active"])


def all_repos():
    out = []
    for w in CONFIG["workspaces"]:
        for r in w["repos"]:
            if r not in out:
                out.append(r)
    return out


def load_config():
    try:
        with open(CONFIG_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    wss = data.get("workspaces")
    if not wss:
        repos = data.get("repos") or ([data["repo"]] if data.get("repo") else [])  # old formats
        wss = [{"id": "default", "name": "Default", "repos": repos}]
    CONFIG["workspaces"] = [{"id": str(w.get("id") or new_id()), "name": str(w.get("name") or "Workspace")[:40],
                             "repos": [r for r in (w.get("repos") or []) if r]} for w in wss if isinstance(w, dict)]
    CONFIG["active"] = data.get("active")
    CONFIG["recent"] = [r for r in (data.get("recent") or []) if r][:20]
    toks = data.get("tokens")
    CONFIG["tokens"] = {str(h).lower(): str(t) for h, t in toks.items() if h and t} if isinstance(toks, dict) else {}
    ensure_workspace()


def save_config():
    os.makedirs(os.path.dirname(os.path.abspath(CONFIG_FILE)), exist_ok=True)
    fd = os.open(CONFIG_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)   # holds access tokens: owner only
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"workspaces": CONFIG["workspaces"], "active": CONFIG["active"], "recent": CONFIG["recent"],
                   "tokens": CONFIG["tokens"]}, f, indent=1)
    os.chmod(CONFIG_FILE, 0o600)


def run(*args):
    if not STATE["repo"]:
        raise RuntimeError("No repository selected.")
    return subprocess.run(["git", "-C", STATE["repo"], *args],
                          capture_output=True, text=True, errors="replace")


def git(*args, check=True):
    p = run(*args)
    if check and p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout).strip() or "Git error")
    return p.stdout


def ref(name):
    # Reject names that git could read as options.
    if not name or name.startswith("-"):
        raise ValueError("Invalid reference")
    return name




def get_state():
    current = git("branch", "--show-current", check=False).strip()
    return {"repo": STATE["repo"], "current": current}


def get_branches():
    out = git("for-each-ref",
              "--format=%(HEAD)|%(refname)|%(refname:short)|%(objectname:short)|%(committerdate:short)|%(upstream:short)|%(upstream:track)|%(subject)",
              "refs/heads", "refs/remotes", check=False)
    res = []
    for line in out.splitlines():
        head, full, short, sha, date, upstream, track, subject = line.split("|", 7)
        if full.endswith("/HEAD"):
            continue
        ah, be = re.search(r"ahead (\d+)", track), re.search(r"behind (\d+)", track)
        res.append({"name": short, "full": full, "current": head == "*",
                    "ahead": int(ah.group(1)) if ah else 0, "behind": int(be.group(1)) if be else 0, "upstream": upstream,
                    "remote": full.startswith("refs/remotes/"),
                    "sha": sha, "date": date, "subject": subject})
        # ahead but with the very same files as the upstream: only duplicated history
        res[-1]["same"] = bool(ah) and bool(upstream) and same_tree(short, upstream)
    return res


def get_graph(r=None, limit=400):
    # One row per commit, newest first (--date-order: by commit date, children always
    # above their parents), with parent hashes; the lane layout is computed in the page.
    # Only branches, remotes, tags, HEAD (of every worktree) and stashes: --all would also pull in tool-private refs
    # (refs/backup, refs/t3/checkpoints...) that no other git client shows.
    args = ["log", "--date-order", "-n%d" % limit, "--decorate=short",
            "--pretty=format:%H%x1f%P%x1f%h%x1f%aN%x1f%aE%x1f%ct%x1f%D%x1f%s"]
    hidden = set()   # a stash's "index on" and "untracked files on" commits: one stash = one node
    if r:
        args.append(ref(r))
    else:
        args += ["--branches", "--remotes", "--tags"]
        if run("rev-parse", "--verify", "-q", "HEAD").returncode == 0:   # unborn HEAD would fail the log
            args.append("HEAD")
        args += [w["HEAD"] for w in worktree_blocks() if "detached" in w and "prunable" not in w and w.get("HEAD")]
        for line in git("stash", "list", "--format=%H %P", check=False).splitlines():
            shas = line.split()
            if shas:
                args.append(shas[0])
                hidden.update(shas[2:])
    rows = []
    for line in git(*args, check=False).splitlines():
        parts = line.split("\x1f", 7)
        if len(parts) < 8:
            continue
        full, parents, short, author, email, date, deco, subject = parts
        if full in hidden:
            continue
        rows.append({"full": full, "parents": [p for p in parents.split() if p not in hidden], "short": short,
                     "author": author, "email": email, "date": int(date or 0),
                     "refs": [d.strip() for d in deco.split(",") if d.strip() and d.strip() != "refs/stash"],
                     "subject": subject})
    return rows


UNMERGED = ("DD", "AU", "UD", "UA", "DU", "AA", "UU")


def get_status():
    # -z: paths come as they are; without it git quotes the ones with spaces, accents or quotes
    out = git("status", "--porcelain=v1", "-z", "--untracked-files=all", check=False)
    res = {"staged": [], "unstaged": [], "untracked": [], "conflicts": [], "op": in_progress()}
    rows = iter(out.split("\0"))
    for line in rows:
        if not line:
            continue
        x, y, path = line[0], line[1], line[3:]
        old = next(rows, None) if x in "RC" or y in "RC" else None     # the old name of a renamed file
        if x == "?":
            res["untracked"].append(path)
            continue
        if x + y in UNMERGED:
            res["conflicts"].append({"code": x + y, "path": path})
            continue
        if x != " ":
            res["staged"].append({"code": x, "path": path, **({"old": old} if x == "R" else {})})
        if y != " ":
            res["unstaged"].append({"code": y, "path": path})
    return res


def show_args(sha):
    # A merge commit has no plain diff (git show prints a combined diff, empty for a clean merge):
    # show what it brought in compared with its first parent, as GitHub does.
    merge = len(git("rev-list", "--parents", "-n", "1", sha, check=False).split()) > 2
    return ["show", "-m", "--first-parent"] if merge else ["show"]


def get_diff(q):
    if q.get("commit"):
        args = show_args(ref(q["commit"])) + ["--format=", "--no-color", "-M", ref(q["commit"])]
    elif q.get("compare"):
        a, _, b = q["compare"].partition("...")
        args = ["diff", "--no-color", "-M", "%s...%s" % (ref(a), ref(b))]
    elif q.get("work") == "staged":
        args = ["diff", "--cached", "--no-color", "-M"]
    elif q.get("work") == "unstaged":
        args = ["diff", "--no-color", "-M"]
    elif q.get("work") == "untracked":
        # a new file has no diff in git: show it as entirely added (only files that really are untracked)
        path = q.get("path") or ""
        if not path or not git("ls-files", "--others", "--exclude-standard", "--", path, check=False).strip():
            raise ValueError("Not an untracked file")
        return run("diff", "--no-index", "--no-color", "--", "/dev/null", path).stdout
    else:
        raise ValueError("Invalid diff request")
    if q.get("path"):
        args += ["--", q["path"]]
    return git(*args, check=False)


def get_commit(sha):
    sha = ref(sha)
    meta = git("show", "-s", "--format=%H%x1f%P%x1f%aN%x1f%aE%x1f%ct%x1f%B", sha)
    full, parents, author, email, date, message = meta.split("\x1f", 5)
    base = show_args(sha)
    names = git(*base, "--format=", "--name-status", "-M", sha, check=False).splitlines()
    nums = git(*base, "--format=", "--numstat", "-M", sha, check=False).splitlines()
    files = []
    for name_line, num_line in zip(names, nums):
        st = name_line.split("\t")
        nu = num_line.split("\t")
        add = nu[0] if nu[0].isdigit() else "0"
        dele = nu[1] if nu[1].isdigit() else "0"
        files.append({"status": st[0][:1], "path": st[-1], "add": int(add), "del": int(dele)})
    return {"sha": full, "parents": parents.split(), "author": author, "email": email, "date": int(date or 0),
            "message": message.strip("\n"), "files": files}


def get_extras():
    stashes = []
    for line in git("stash", "list", "--format=%gd%x1f%H%x1f%s", check=False).splitlines():
        name, sha, subject = line.split("\x1f", 2)
        stashes.append({"ref": name, "sha": sha, "subject": subject})
    tags = []   # sha = the tagged commit; *objectname is set for annotated tags only
    for line in git("for-each-ref", "--sort=-creatordate", "--format=%(refname:strip=2)%1f%(objectname)%1f%(*objectname)",
                    "refs/tags", check=False).splitlines():
        name, obj, peeled = line.split("\x1f", 2)
        tags.append({"name": name, "sha": peeled or obj})
    return {"stashes": stashes, "tags": tags, "worktrees": worktree_list()}


def worktree_blocks():
    # git's own fields for every worktree: worktree (path), HEAD, branch or detached, bare, locked, prunable
    items = []
    for block in git("worktree", "list", "--porcelain", check=False).split("\n\n"):
        w = {}
        for line in block.splitlines():
            key, _, val = line.partition(" ")
            w[key] = val
        if "worktree" in w:
            items.append(w)
    return items


def worktree_list():
    # every worktree of this repo (the first one is the main checkout): path, branch, dirty flag, current = the one open here
    top = os.path.realpath(git("rev-parse", "--show-toplevel", check=False).strip() or STATE["repo"])
    items = []
    for w in worktree_blocks():
        path = w["worktree"]
        br = w.get("branch", "")
        items.append({"path": path, "branch": br[11:] if br.startswith("refs/heads/") else "", "sha": w.get("HEAD", "")[:7], "head": w.get("HEAD", ""),
                      "main": not items, "bare": "bare" in w, "prunable": "prunable" in w, "locked": "locked" in w,
                      "current": os.path.realpath(path) == top, "dirty": False})
    for it in items:
        if not it["bare"] and not it["prunable"] and os.path.isdir(it["path"]):
            p = subprocess.run(["git", "-C", it["path"], "status", "--porcelain"], capture_output=True, text=True, errors="replace")
            it["dirty"] = bool(p.stdout.strip())
    return items


# ---------- author avatars ----------
# Photos come from the forge the repo lives on, never from third parties:
#   GitHub  : noreply emails map straight to the avatar; other emails via the commit API
#   GitLab  : /api/v4/avatar?email=... on the repo's own host (sign-in: Integrations in the app, git's own credential, or REBASILISK_GITLAB_TOKEN plus REBASILISK_GITLAB_HOST)
# When the forge has no photo, Gravatar is the fallback (a SHA-256 hash of the email is sent to gravatar.com;
# set REBASILISK_ALLOW_GRAVATAR=0 to turn it off). No photo anywhere -> 404 -> the page keeps the colored initials.
AVATARS = {}                       # (host, email) -> (expires_at, (bytes, content_type) | None)
HOST_RE = re.compile(r"^[A-Za-z0-9.-]+(:\d{1,5})?$")      # host, with an optional port (http/https remotes only)


def split_remote(url):
    # (host, path) of a remote URL; the port is kept for http(s) only (an ssh port says nothing about the web API)
    m = re.match(r"^([a-z+]+)://(?:[^@/]*@)?([^/:]+)(?::(\d+))?/(.*)$", url)
    if m:
        host = m.group(2).lower() + (":" + m.group(3) if m.group(3) and m.group(1) in ("http", "https") else "")
        path = m.group(4)
    else:
        m = re.match(r"^(?:[^@/]+@)?([^:/]+):(.*)$", url)
        if not m:
            return None, None
        host, path = m.group(1).lower(), m.group(2)
    if not HOST_RE.match(host):
        return None, None
    return host, re.sub(r"\.git$", "", path.strip("/"))


def remote_place():
    # Runs under the lock: name, host and path of the repo's remote (origin, else the first one); host is None without one.
    names = git("remote", check=False).split()
    name = "origin" if "origin" in names else names[0] if names else ""
    url = git("remote", "get-url", name, check=False).strip() if name else ""
    return (name,) + split_remote(url)


def remote_info(email):
    # Runs under the lock: host and path of the repo's remote, plus one commit by this author.
    _, host, path = remote_place()
    if not host:
        return None
    sha = git("log", "-n1", "--all", "--fixed-strings", "--author=" + email, "--format=%H", check=False).strip()
    return host, path, sha


def http_get(url, headers=None, limit=1000000):
    req = urllib.request.Request(url, headers=dict({"User-Agent": "Rebasilisk"}, **(headers or {})))
    with urllib.request.urlopen(req, timeout=5) as r:
        return r.read(limit + 1)[:limit], r.headers.get("Content-Type", "")


GIT_CRED = {}                      # host -> (expires_at, token | None): what `git credential fill` knows


def git_cred_token(host):
    # The credential git itself uses for https pushes (Keychain etc). Never prompts; None if absent.
    now = time.time()
    hit = GIT_CRED.get(host)
    if hit and hit[0] > now:
        return hit[1]
    tok = None
    try:
        env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
        out = subprocess.run(["git", "credential", "fill"], input="protocol=https\nhost=%s\n\n" % host, env=env,
                             capture_output=True, text=True, timeout=5).stdout
        tok = dict(l.split("=", 1) for l in out.splitlines() if "=" in l).get("password") or None
    except Exception:
        pass
    GIT_CRED[host] = (now + 600, tok)
    return tok


def host_token(host):
    # token saved in the app for this host, else the environment (GitLab only), else git's own credential
    t = CONFIG["tokens"].get(host.lower())
    if t:
        return t
    # the environment token goes only to the hosts named in REBASILISK_GITLAB_HOST (comma separated), never to an arbitrary remote
    env_hosts = [x.strip().lower() for x in os.environ.get("REBASILISK_GITLAB_HOST", "").split(",") if x.strip()]
    t = os.environ.get("REBASILISK_GITLAB_TOKEN") or os.environ.get("GITLAB_TOKEN")
    if t and host.lower() in env_hosts and host != "github.com":
        return t
    return git_cred_token(host.lower())


def auth_headers(host):
    t = host_token(host)
    if not t:
        return None
    return {"Authorization": "Bearer " + t} if host == "github.com" else {"PRIVATE-TOKEN": t}


def avatar_url(host, path, email, sha, name=""):
    local, _, domain = email.rpartition("@")
    if domain.lower() == "users.noreply.github.com":
        uid, plus, _user = local.partition("+")
        if plus:
            return "https://avatars.githubusercontent.com/u/%s?s=64" % urllib.parse.quote(uid)
        return "https://github.com/%s.png?size=64" % urllib.parse.quote(local)
    if host == "github.com":
        if not sha:
            return None
        data, _ = http_get("https://api.github.com/repos/%s/commits/%s" % (urllib.parse.quote(path), urllib.parse.quote(sha)),
                           auth_headers(host))
        url = ((json.loads(data).get("author") or {}).get("avatar_url"))
        return url + ("&" if "?" in url else "?") + "s=64" if url else None
    def own(url):
        url = urllib.parse.urljoin("https://%s/" % host, url or "")
        return url if urllib.parse.urlparse(url).netloc.lower() == host else None

    data, _ = http_get("https://%s/api/v4/avatar?email=%s&size=64" % (host, urllib.parse.quote(email)), auth_headers(host))
    url = own(json.loads(data).get("avatar_url"))
    if url or not auth_headers(host):
        return url
    # The email is not public on GitLab: find the user by name (needs a token), accept only a single exact match.
    for term in [t for t in (name.strip(), local) if t]:
        data, _ = http_get("https://%s/api/v4/users?search=%s&per_page=5" % (host, urllib.parse.quote(term)), auth_headers(host))
        low = term.lower()
        hits = [u for u in json.loads(data) if low in (str(u.get("name", "")).strip().lower(), str(u.get("username", "")).lower())]
        if len(hits) == 1:
            return own(hits[0].get("avatar_url"))
    return None


def gravatar_url(email):
    if os.environ.get("REBASILISK_ALLOW_GRAVATAR") == "0":
        return None
    digest = hashlib.sha256(email.strip().lower().encode("utf-8")).hexdigest()
    return "https://gravatar.com/avatar/%s?s=64&d=404" % digest


def avatar_for(repo, email, name=""):
    info = call_repo(repo, lambda p: remote_info(email), {})   # lock released before any network call
    if not info:
        return None
    key = (info[0], email.lower())
    now = time.time()
    hit = AVATARS.get(key)
    if hit and hit[0] > now:
        return hit[1]
    result = None
    failed = False                  # a forge error must not hide a real photo for a day
    for make in (lambda: avatar_url(info[0], info[1], email, info[2], name), lambda: gravatar_url(email)):
        try:
            url = make()
            if url:
                uh = urllib.parse.urlparse(url).netloc.lower()
                data, ctype = http_get(url, auth_headers(uh) if uh == info[0] else None)
                if ctype.startswith("image/") and data:
                    result = (data, ctype.split(";")[0])
                    break
        except Exception:
            failed = True
    AVATARS[key] = (now + (86400 if result and not failed else 600), result)
    return result


# ---------- pull requests (GitHub) / merge requests (GitLab) ----------
def pull_row(x, gh):
    # the two forges name the same things differently; sha = tip of the source branch, fork = it lives in another repository
    if gh:
        head, base = x.get("head") or {}, x.get("base") or {}
        row = {"n": x.get("number"), "url": x.get("html_url"), "author": (x.get("user") or {}).get("login"),
               "source": head.get("ref"), "target": base.get("ref"), "sha": head.get("sha"),
               "fork": (head.get("repo") or {}).get("id") != (base.get("repo") or {}).get("id")}
    else:
        row = {"n": x.get("iid"), "url": x.get("web_url"), "author": (x.get("author") or {}).get("username"),
               "source": x.get("source_branch"), "target": x.get("target_branch"), "sha": x.get("sha"),
               "fork": x.get("source_project_id") != x.get("target_project_id")}
    if not re.match(r"https?://", row["url"] or ""):      # the page opens it: never another scheme
        row["url"] = ""
    title, draft = x.get("title") or "", bool(x.get("draft"))
    if draft:      # GitLab repeats it in the title; the row has a tag for it
        title = re.sub(r"^\s*(draft:|\[draft\]|\(draft\))\s*", "", title, flags=re.I) or title
    return dict(row, title=title, draft=draft)


def pulls_for(repo):
    # The open ones of the repo's remote, last updated first (100 at most). A failure is part of the answer (note): the sidebar shows it.
    remote, host, path = call_repo(repo, lambda p: remote_place(), {})   # lock released before any network call
    gh = host == "github.com"
    what = "pull requests" if gh or not host else "merge requests"
    out = {"kind": "mr" if what[0] == "m" else "pr", "remote": remote, "items": [], "note": "", "connect": False}
    if not host:
        out["note"] = "No remote server"
        return out
    auth = auth_headers(host)
    if gh:
        url = "https://api.github.com/repos/%s/pulls?state=open&sort=updated&direction=desc&per_page=100" % urllib.parse.quote(path)
    else:
        url = "https://%s/api/v4/projects/%s/merge_requests?state=opened&order_by=updated_at&per_page=100" % (host, urllib.parse.quote(path, safe=""))
    try:
        try:
            data, _ = http_get(url, auth, limit=20000000)
        except urllib.error.HTTPError as e:
            if e.code != 401 or not auth:
                raise
            data, _ = http_get(url, limit=20000000)      # the saved credential is not valid for the API: a public project needs none
        out["items"] = [pull_row(x, gh) for x in json.loads(data)]
    except urllib.error.HTTPError as e:
        if e.code == 429 or (e.code == 403 and e.headers.get("X-RateLimit-Remaining") == "0"):
            out["note"] = "%s: too many requests, try again later" % host
            out["connect"] = not auth
        elif e.code in (401, 403, 404):
            out["note"] = ("%s does not show them to your account" if auth else "Connect %s to see the " + what) % host
            out["connect"] = True
        else:
            out["note"] = "%s answered with error %d" % (host, e.code)
    except OSError:
        out["note"] = "Cannot reach %s" % host
    except (ValueError, AttributeError):
        out["note"] = "%s does not answer like %s" % (host, "GitHub" if gh else "GitLab")
    return out


def checkout(body):
    name = ref(body.get("name"))
    if body.get("remote"):
        local = name.split("/", 1)[1]
        exists = run("show-ref", "--verify", "--quiet", "refs/heads/" + local).returncode == 0
        p = run("checkout", local) if exists else run("checkout", "--track", name)
    else:
        p = run("checkout", name)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout).strip() or "Checkout failed")
    return {"ok": True}


def fetch():
    p = run("fetch", "--all", "--prune")
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout).strip() or "Fetch failed")
    return {"ok": True}


PULL_ARGS = {"merge": ["--no-rebase"],              # fast-forward when possible, otherwise a merge commit
             "ff-only": ["--ff-only"],              # refuse when the branches have diverged
             "rebase": ["--rebase"]}


def pull(body=None):
    # mode: fetch (all remotes), merge (fast-forward if possible), ff-only, rebase
    mode = (body or {}).get("mode") or "merge"
    if mode == "fetch":
        return fetch()
    if mode not in PULL_ARGS:
        raise ValueError("Unknown pull mode")
    busy = in_progress()
    if busy:
        raise RuntimeError("A %s is already in progress: finish or abort it first" % busy)
    # --autostash: uncommitted changes are set aside and put back afterwards, so a pull never refuses because of them
    p = run("pull", "--autostash", *PULL_ARGS[mode], "--no-edit")
    if p.returncode != 0:
        if mode == "ff-only" and "fast-forward" in (p.stderr + p.stdout):
            raise RuntimeError("Cannot fast-forward: you have local commits and the remote has new ones. Use Pull (fast-forward if possible) or Pull (rebase).")
        return conflict_result(p, "Pull failed")
    return {"ok": True}


def conflict_result(p, default):
    # A merge/rebase that stopped on conflicts is not an error: it is left in progress so the user resolves it.
    op = in_progress()
    n = len(unmerged())
    if op and n:
        return {"ok": True, "op": op, "conflicts": n}
    fail(p, default)


def unmerged():
    return [l for l in git("diff", "--name-only", "--diff-filter=U", check=False).splitlines() if l]


def push():
    # Current branch; sets the upstream on first push.
    up = run("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    args = ["push"] if up.returncode == 0 else ["push", "-u", "origin", "HEAD"]
    p = run(*args)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout).strip() or "Push failed")
    return {"ok": True}


def paths_arg(body):
    paths = body.get("paths")
    if not isinstance(paths, list) or not paths or not all(isinstance(x, str) and x for x in paths):
        raise ValueError("No files given")
    return paths


def stage(body):
    p = run("add", "--", *paths_arg(body))
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout).strip() or "Could not stage")
    return {"ok": True}


def unstage(body):
    p = run("reset", "-q", "--", *paths_arg(body))
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout).strip() or "Could not unstage")
    return {"ok": True}


def path_arg(body):
    path = body.get("path")
    if not isinstance(path, str) or not path or "\n" in path or "\r" in path:
        raise ValueError("No file given")
    return path


def ignore(body):
    # Adds an untracked file, or with dir the whole folder it is in, to the .gitignore at the root of the repository.
    # Only untracked files: git keeps following a tracked file even when a pattern matches it.
    path = path_arg(body)
    if not git("--literal-pathspecs", "ls-files", "--others", "--exclude-standard", "--", path, check=False).strip():
        raise ValueError("Only untracked files can be ignored")
    if body.get("dir"):
        path = path.rstrip("/").rpartition("/")[0]
        if not path:
            raise ValueError("The file is not in a folder")
        path += "/"
    # the leading slash ties the pattern to this exact path; glob characters and a trailing space are literal
    line = "/" + re.sub(r"([\\*?\[\]])", r"\\\1", path)
    if line.endswith(" "):
        line = line[:-1] + "\\ "
    target = os.path.join(git("rev-parse", "--show-toplevel").rstrip("\n"), ".gitignore")
    try:
        with open(target, "rb") as f:
            old = f.read()
    except FileNotFoundError:
        old = b""
    eol = b"\r\n" if b"\r\n" in old else b"\n"
    entry = os.fsencode(line)
    if entry not in old.splitlines():
        with open(target, "ab") as f:
            f.write((eol if old and not old.endswith(b"\n") else b"") + entry + eol)
    return {"ok": True, "pattern": line}


def stash_file(body):
    # Sets aside the changes of one file (staged, unstaged, or a new file); the other files stay as they are.
    path = path_arg(body)
    if path.endswith("/"):
        raise ValueError("A nested repository cannot be stashed")
    if run("rev-parse", "--verify", "-q", "HEAD").returncode != 0:
        raise RuntimeError("Make a first commit before you stash")
    # git puts every staged file in the stash, whatever the path given: take the others out of the index, then put them back
    others = [f for f in git("diff", "--cached", "--name-only", "--no-renames", "-z").split("\0") if f and f != path]
    tree = git("write-tree").strip() if others else None
    try:
        if others:
            git("--literal-pathspecs", "reset", "-q", "--", *others)
        p = run("--literal-pathspecs", "stash", "push", "--include-untracked", "-m", os.path.basename(path), "--", path)
    finally:
        if others:
            git("--literal-pathspecs", "restore", "--staged", "--source=" + tree, "--", *others)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout).strip() or "Could not stash")
    return {"ok": True}


def discard_files(body):
    # Throws away the changes of the given files. Unstaged rows: back to the staged version (what is staged stays), a new file
    # is deleted. Staged rows: back to the last commit, so unstaged changes go too; a file the commit does not have is deleted.
    # Every file is checked before the first one is touched.
    paths, st = paths_arg(body), get_status()
    todo = {"rm": [], "head": [], "clean": [], "index": []}
    rows = {f["path"]: f for f in st["staged" if body.get("staged") else "unstaged"]}
    unborn = run("rev-parse", "--verify", "-q", "HEAD").returncode != 0
    if body.get("staged") and st["op"]:
        raise RuntimeError("A %s is in progress: finish or abort it first" % st["op"])
    for path in paths:
        row = rows.get(path)
        if path.endswith("/") or os.path.isdir(os.path.join(STATE["repo"], path)):
            raise ValueError("%s: a nested repository or submodule cannot be discarded" % path)
        if body.get("staged"):
            if not row:
                raise ValueError("%s has no staged changes" % path)
            todo["rm" if unborn else "head"].append(path)
            if row.get("old"):      # undo a rename: the old name comes back
                if os.path.lexists(os.path.join(STATE["repo"], row["old"])):
                    raise RuntimeError("%s exists again: unstage the rename first" % row["old"])
                todo["head"].append(row["old"])
        elif path in st["untracked"]:
            todo["clean"].append(path)
        elif not row:
            raise ValueError("%s has no unstaged changes" % path)
        elif row["code"] in "ARC":    # added with git add -N: there is no staged version to go back to
            raise RuntimeError("%s: stage or unstage this file first" % path)
        else:
            todo["index"].append(path)
    args = {"rm": ["rm", "-f", "-q"], "head": ["restore", "--source=HEAD", "--staged", "--worktree"],
            "clean": ["clean", "-f", "-d", "-q"], "index": ["restore", "--worktree"]}
    for key, files in todo.items():
        for i in range(0, len(files), 500):      # the length of a command line is limited
            p = run("--literal-pathspecs", *args[key], "--", *files[i:i + 500])
            if p.returncode != 0:
                fail(p, "Could not discard the changes")
    return {"ok": True}


def stash_all():
    # Sets aside every uncommitted change: staged, unstaged and untracked files (ignored files stay).
    busy = in_progress()
    if busy:
        raise RuntimeError("A %s is in progress: finish or abort it first" % busy)
    if run("rev-parse", "--verify", "-q", "HEAD").returncode != 0:
        raise RuntimeError("Make a first commit before you stash")
    # git leaves nested repositories (rows ending in "/") where they are: with nothing else it would make an empty stash
    st = get_status()
    if not (st["staged"] or st["unstaged"] or any(not f.endswith("/") for f in st["untracked"])):
        raise RuntimeError("Nothing to stash")
    p = run("stash", "push", "--include-untracked")
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout).strip() or "Could not stash")
    return {"ok": True}


def stash_find(body):
    # Stashes are named by hash: stash@{0} is another stash as soon as one is added or removed.
    s = next((s for s in get_extras()["stashes"] if s["sha"] == body.get("sha")), None)
    if not s:
        raise ValueError("This stash is no longer there")
    return s


def stash_apply(body):
    # Puts a stash back, what was staged as staged. With pop it is then removed, unless it stopped on conflicts.
    s, st = stash_find(body), get_status()
    sha = s["sha"]
    if st["op"]:
        raise RuntimeError("A %s is in progress: finish or abort it first" % st["op"])
    if st["conflicts"]:
        raise RuntimeError("Resolve the files in conflict first")
    # Checked here because git writes the new files before it refuses for another file, leaving half a stash behind
    names = lambda *a: [f for f in git(*a, "-z").split("\0") if f]
    new = names("ls-tree", "-r", "--name-only", sha + "^3") if run("rev-parse", "--verify", "-q", sha + "^3").returncode == 0 else []
    dirty = {f["path"] for f in st["staged"] + st["unstaged"]}
    here = lambda f: os.path.lexists(os.path.join(STATE["repo"], f))
    changed = names("diff", "--name-only", "--no-renames", sha + "^1", sha)
    tracked = set(names("ls-files"))
    clash = [f for f in new if here(f)] + [f for f in changed if f in dirty or (here(f) and f not in tracked)]
    if clash:
        more = " and %d more" % (len(clash) - 1) if len(clash) > 1 else ""
        raise RuntimeError("The stash would overwrite %s%s: commit, stash or discard your version first" % (clash[0], more))
    p = run("stash", "apply", "--index", sha)
    if p.returncode != 0 and not unmerged() and not any(here(f) for f in new):
        p = run("stash", "apply", sha)      # the staged part does not fit any more: put everything back as unstaged
    n = len(unmerged())
    if n:
        return {"ok": True, "op": "stash", "conflicts": n}
    if p.returncode != 0:
        fail(p, "Could not apply the stash")
    if body.get("pop"):
        stash_drop(body)
    return {"ok": True}


def stash_drop(body):
    p = run("stash", "drop", "-q", stash_find(body)["ref"])
    if p.returncode != 0:
        fail(p, "Could not delete the stash")
    return {"ok": True}


def discard_all(body):
    # throws away every uncommitted change: staged, unstaged and untracked files (ignored files stay)
    if run("rev-parse", "--verify", "-q", "HEAD").returncode == 0:
        p = run("reset", "--hard", "-q", "HEAD")
        if p.returncode != 0:
            raise RuntimeError((p.stderr or p.stdout).strip() or "Could not discard changes")
    p = run("clean", "-fdq")
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout).strip() or "Could not remove untracked files")
    return {"ok": True}


def commit(body):
    msg = (body.get("message") or "").strip()
    amend = bool(body.get("amend"))
    if not msg and not amend:
        raise ValueError("Write a commit message first")
    if amend:
        p = run("commit", "--amend", "-m", msg) if msg else run("commit", "--amend", "--no-edit")
    else:
        p = run("commit", "-m", msg)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout).strip() or "Commit failed")
    return {"ok": True}


def new_branch(body):
    name = ref(body.get("name"))
    p = run("switch", "-c", name)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout).strip() or "Could not create branch")
    return {"ok": True}


def worktree_add(body):
    # existing local branch, remote branch (tracked) or a new branch from `from`; the folder goes next to the repo
    items = worktree_list()
    main = items[0]["path"]
    name = ref(body.get("name"))
    remote = bool(body.get("remote"))
    local = name.split("/", 1)[1] if remote else name
    base = os.path.join(os.path.dirname(main), os.path.basename(main) + "-worktrees")
    first = os.path.join(base, re.sub(r"[^A-Za-z0-9._-]+", "-", local).strip("-") or "branch")
    dest, n = first, 2
    while os.path.exists(dest):
        dest, n = "%s-%d" % (first, n), n + 1
    os.makedirs(base, exist_ok=True)
    if body.get("new"):
        p = run("worktree", "add", "-b", name, dest, ref(body.get("from") or "HEAD"))
    elif remote and run("show-ref", "--verify", "--quiet", "refs/heads/" + local).returncode != 0:
        p = run("worktree", "add", "--track", "-b", local, dest, name)
    else:
        p = run("worktree", "add", dest, local)
    if p.returncode != 0:
        fail(p, "Could not create the worktree")
    return {"path": dest}


def worktree_remove(body):
    path = body.get("path")
    wt = next((w for w in worktree_list() if w["path"] == path), None)
    if not wt:
        raise ValueError("Unknown worktree")
    if wt["main"] or wt["current"]:
        raise ValueError("The main checkout and the worktree open here cannot be removed")
    p = run("worktree", "remove", *(["--force"] if body.get("force") else []), path)
    if p.returncode != 0:
        fail(p, "Could not remove the worktree")
    return {"ok": True}


def fail(p, default):
    raise RuntimeError((p.stderr or p.stdout).strip() or default)


def branch_create(body):
    # new branch from any branch/remote branch, then switch to it
    name, base = ref(body.get("name")), ref(body.get("from") or "HEAD")
    p = run("switch", "-c", name, base)
    if p.returncode != 0:
        fail(p, "Could not create branch")
    return {"ok": True}


def in_progress():
    # name of a merge/rebase/cherry-pick/revert the user left unfinished, or ""
    for what, marker in (("merge", "MERGE_HEAD"), ("rebase", "rebase-merge"), ("rebase", "rebase-apply"),
                         ("cherry-pick", "CHERRY_PICK_HEAD"), ("revert", "REVERT_HEAD")):
        path = git("rev-parse", "--git-path", marker, check=False).strip()
        if path and os.path.exists(path if os.path.isabs(path) else os.path.join(STATE["repo"], path)):
            return what
    return ""


def branch_merge(body):
    busy = in_progress()
    if busy:
        raise RuntimeError("A %s is already in progress: finish or abort it first" % busy)
    p = run("merge", "--no-edit", ref(body.get("name")))
    if p.returncode != 0:
        if in_progress() and not unmerged():    # stopped for another reason: undo what this call started
            run("merge", "--abort")
            fail(p, "Merge failed (aborted, nothing changed)")
        return conflict_result(p, "Merge failed")
    return {"ok": True}


def branch_rebase(body):
    busy = in_progress()
    if busy:
        raise RuntimeError("A %s is already in progress: finish or abort it first" % busy)
    p = run("rebase", ref(body.get("name")))
    if p.returncode != 0:
        if in_progress() and not unmerged():
            run("rebase", "--abort")
            fail(p, "Rebase failed (aborted, nothing changed)")
        return conflict_result(p, "Rebase failed")
    return {"ok": True}


OP_REF = {"merge": "MERGE_HEAD", "cherry-pick": "CHERRY_PICK_HEAD", "revert": "REVERT_HEAD"}


def stage_text(n, path):
    # content of one side of a conflict (1 base, 2 ours, 3 theirs); None when that side has no such file
    p = subprocess.run(["git", "-C", STATE["repo"], "show", ":%d:%s" % (n, path)], capture_output=True)
    if p.returncode != 0:
        return None
    return p.stdout


def short_name(rev):
    # nearest branch name of a commit, or its short hash
    name = git("name-rev", "--name-only", "--refs=refs/heads/*", "--refs=refs/remotes/*", rev, check=False).strip().split("~")[0].split("^")[0]
    if name.startswith("remotes/"):
        name = name[8:]
    return "" if not name or name == "undefined" else name


def conflict_labels(op):
    # (ours name, ours sha, theirs name, theirs sha); in a rebase "ours" is the branch being rebased onto
    sha = lambda r: git("rev-parse", "--short", r, check=False).strip()
    ours_sha = sha("HEAD")
    if op == "rebase":
        ours = short_name("HEAD") or "HEAD"
        theirs = ""
        for d in ("rebase-merge", "rebase-apply"):
            path = git("rev-parse", "--git-path", d + "/head-name", check=False).strip()
            full = path if os.path.isabs(path) else os.path.join(STATE["repo"], path)
            if os.path.exists(full):
                with open(full, encoding="utf-8", errors="replace") as f:
                    theirs = f.read().strip().replace("refs/heads/", "")
                break
        return ours, ours_sha, theirs or "your commit", sha("REBASE_HEAD")
    cur = git("branch", "--show-current", check=False).strip() or "HEAD"
    other = OP_REF.get(op)
    return cur, ours_sha, (short_name(other) or sha(other)) if other else "Incoming", sha(other) if other else ""


def checked_path(path):
    # only a path that is really in conflict may be read or written
    if not path or path not in [c for c in unmerged()]:
        raise ValueError("That file is not in conflict")
    full = os.path.realpath(os.path.join(STATE["repo"], path))
    if not full.startswith(os.path.realpath(STATE["repo"]) + os.sep):
        raise ValueError("Invalid path")
    return full


def get_conflict(q):
    path = q.get("path")
    full = checked_path(path)
    op = in_progress()
    ours, ours_sha, theirs, theirs_sha = conflict_labels(op)
    sides = {n: stage_text(n, path) for n in (1, 2, 3)}
    if any(v is not None and b"\0" in v[:8000] for v in sides.values()):
        return {"path": path, "ours": ours, "theirs": theirs, "ours_sha": ours_sha, "theirs_sha": theirs_sha, "binary": True,
                "has": {"ours": sides[2] is not None, "theirs": sides[3] is not None}}
    try:
        with open(full, encoding="utf-8", errors="replace", newline="") as f:
            text = f.read()
    except OSError:
        text = ""
    return {"path": path, "ours": ours, "theirs": theirs, "ours_sha": ours_sha, "theirs_sha": theirs_sha, "binary": False, "text": text,
            "has": {"ours": sides[2] is not None, "theirs": sides[3] is not None}}


def conflict_save(body):
    path = body.get("path")
    full = checked_path(path)
    text = body.get("text")
    if not isinstance(text, str):
        raise ValueError("Missing content")
    with open(full, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    p = run("add", "--", path)
    if p.returncode != 0:
        fail(p, "Could not stage the file")
    return {"ok": True, "left": len(unmerged())}


def conflict_take(body):
    # whole file from one side; when that side deleted it, the file is removed
    path, side = body.get("path"), body.get("side")
    checked_path(path)
    if side not in ("ours", "theirs"):
        raise ValueError("Invalid side")
    if stage_text(2 if side == "ours" else 3, path) is None:
        p = run("rm", "--quiet", "--", path)
    else:
        p = run("checkout", "--" + side, "--", path)
        if p.returncode == 0:
            p = run("add", "--", path)
    if p.returncode != 0:
        fail(p, "Could not resolve the file")
    return {"ok": True, "left": len(unmerged())}


def op_continue(body):
    op = in_progress()
    if not op:
        raise RuntimeError("Nothing is in progress")
    left = unmerged()
    if left:
        raise RuntimeError("%d file%s still in conflict" % (len(left), "" if len(left) == 1 else "s"))
    if op == "merge":
        p = run("-c", "core.editor=true", "commit", "--no-edit")
    else:
        p = run("-c", "core.editor=true", op, "--continue")
    if p.returncode != 0:
        return conflict_result(p, "Could not continue the %s" % op)
    return {"ok": True}


def op_abort(body):
    op = in_progress()
    if not op:
        raise RuntimeError("Nothing is in progress")
    p = run(op, "--abort")
    if p.returncode != 0:
        fail(p, "Could not abort the %s" % op)
    return {"ok": True}


def branch_rename(body):
    p = run("branch", "-m", ref(body.get("name")), ref(body.get("to")))
    if p.returncode != 0:
        fail(p, "Could not rename branch")
    return {"ok": True}


def branch_push(body):
    name = ref(body.get("name"))
    cur = git("rev-parse", "--abbrev-ref", "HEAD", check=False).strip()
    if name == cur:
        return push()
    up = run("rev-parse", "--abbrev-ref", "--symbolic-full-name", name + "@{u}")
    remote = git("config", "--get", "branch.%s.remote" % name, check=False).strip() or "origin"
    if remote == ".":
        remote = "origin"
    p = run("push", remote, name) if up.returncode == 0 else run("push", "-u", remote, name)
    if p.returncode != 0:
        fail(p, "Push failed")
    return {"ok": True}


def branch_pull(body):
    # current branch: a normal pull; another local branch: fast-forward it from its upstream without checking it out
    name = ref(body.get("name"))
    if name == git("branch", "--show-current", check=False).strip():
        return pull(body)
    up = git("rev-parse", "--abbrev-ref", "--symbolic-full-name", name + "@{u}", check=False).strip()
    remote = git("config", "--get", "branch.%s.remote" % name, check=False).strip()
    merge = git("config", "--get", "branch.%s.merge" % name, check=False).strip()
    if not up or not remote or remote == "." or not merge.startswith("refs/heads/"):
        raise RuntimeError("%s has no upstream branch to pull from" % name)
    p = run("fetch", remote, "%s:refs/heads/%s" % (merge, name))
    if p.returncode != 0:
        fail(p, "Cannot fast-forward %s (it has local commits: check it out and pull)" % name)
    return {"ok": True}


def branch_reset(body):
    # make a local branch point exactly at its upstream; local-only commits are dropped
    name = ref(body.get("name"))
    up = git("rev-parse", "--abbrev-ref", "--symbolic-full-name", name + "@{u}", check=False).strip()
    if not up:
        raise RuntimeError("%s has no upstream branch" % name)
    if name == git("branch", "--show-current", check=False).strip():
        # --keep: uncommitted changes stay, and git refuses if they clash with the new files
        p = run("reset", "--keep", up)
    else:
        p = run("branch", "-f", name, up)
    if p.returncode != 0:
        fail(p, "Could not reset %s" % name)
    return {"ok": True}


def same_tree(name, up):
    return run("diff", "--quiet", up, name).returncode == 0


def branch_delete(body):
    # items: [{name, remote}]; local ones with `git branch -d/-D`, remote ones with `git push <remote> --delete`
    items = body.get("items")
    if not isinstance(items, list) or not items:
        raise ValueError("No branches given")
    cur = git("rev-parse", "--abbrev-ref", "HEAD", check=False).strip()
    errors = []
    for it in items:
        name = ref(it.get("name"))
        if it.get("remote"):
            remote, _, rest = name.partition("/")
            p = run("push", remote, "--delete", ref(rest)) if rest else None
        elif name == cur:
            errors.append(name + ": it is checked out")
            continue
        else:
            p = run("branch", "-D" if body.get("force") else "-d", name)
        if p is None or p.returncode != 0:
            errors.append("%s: %s" % (name, ((p.stderr or p.stdout).strip() if p else "invalid name")))
    if errors:
        raise RuntimeError("\n".join(errors))
    return {"ok": True}


def resolve_repo(path):
    path = os.path.expanduser((path or "").strip())
    if not path or not os.path.isdir(path):
        raise RuntimeError("Folder not found")
    p = subprocess.run(["git", "-C", path, "rev-parse", "--show-toplevel"],
                       capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError("This folder is not a git repository")
    return p.stdout.strip()


def remember(path):
    if path in CONFIG["recent"]:
        CONFIG["recent"].remove(path)
    CONFIG["recent"].insert(0, path)
    del CONFIG["recent"][20:]


def open_repo(path):
    top = resolve_repo(path)
    ws = active_ws()
    if top not in ws["repos"]:
        ws["repos"].append(top)
    if top in CONFIG["recent"]:
        CONFIG["recent"].remove(top)
    save_config()
    return {"repo": top}


def close_repo(path):
    ws = active_ws()
    if path in ws["repos"]:
        ws["repos"].remove(path)
        remember(path)
        save_config()
    return {"ok": True}


def repo_item(p):
    return {"path": p, "name": os.path.basename(p.rstrip("/")) or p}


def list_repos():
    ws = active_ws()
    known = []
    for p in CONFIG["recent"] + all_repos():
        if p not in ws["repos"] and p not in known and os.path.isdir(p):
            known.append(p)
    return {"repos": [repo_item(p) for p in ws["repos"]],
            "workspaces": [{"id": w["id"], "name": w["name"], "count": len(w["repos"])} for w in CONFIG["workspaces"]],
            "active": ws["id"],
            "recent": [repo_item(p) for p in known[:12]]}


def clean_name(name):
    name = " ".join(str(name or "").split())[:40]
    if not name:
        raise RuntimeError("Give the workspace a name")
    return name


def find_ws(wid):
    for w in CONFIG["workspaces"]:
        if w["id"] == wid:
            return w
    raise RuntimeError("Workspace not found")


def ws_create(body):
    w = {"id": new_id(), "name": clean_name(body.get("name")), "repos": []}
    CONFIG["workspaces"].append(w)
    CONFIG["active"] = w["id"]
    save_config()
    return {"id": w["id"]}


def ws_switch(body):
    CONFIG["active"] = find_ws(body.get("id"))["id"]
    save_config()
    return {"ok": True}


def ws_rename(body):
    find_ws(body.get("id"))["name"] = clean_name(body.get("name"))
    save_config()
    return {"ok": True}


def ws_delete(body):
    w = find_ws(body.get("id"))
    if len(CONFIG["workspaces"]) < 2:
        raise RuntimeError("You need at least one workspace")
    CONFIG["workspaces"].remove(w)
    for r in reversed(w["repos"]):
        remember(r)
    ensure_workspace()
    save_config()
    return {"ok": True}


def pick_folder():
    # Native macOS folder picker. Runs without the lock so other requests are not blocked.
    script = 'POSIX path of (choose folder with prompt "Choose a git repository")'
    try:
        p = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    except OSError:
        raise RuntimeError("The folder picker only works on macOS.")
    if p.returncode != 0:
        return {"cancelled": True}
    with LOCK:
        return open_repo(p.stdout.strip())


def repo_hosts():
    out = []
    with LOCK:
        repos = all_repos()          # only the config read is locked; git and network work below is not
    for r in repos:
        try:
            url = subprocess.run(["git", "-C", r, "remote", "get-url", "origin"], capture_output=True, text=True, timeout=5).stdout.strip()
        except Exception:
            continue
        h = split_remote(url)[0] if re.match(r"^https?://", url) else None     # ssh remotes have no git credential to reuse
        if h and h not in out:
            out.append(h)
    return out


def integrations():
    # "auto": hosts of open repos whose git credential works against the forge API (no setup needed)
    auto = []
    for h in repo_hosts():
        if h in CONFIG["tokens"]:
            continue
        tok = git_cred_token(h)
        if not tok:
            continue
        url, hdr = (("https://api.github.com/user", {"Authorization": "Bearer " + tok}) if h == "github.com"
                    else ("https://%s/api/v4/user" % h, {"PRIVATE-TOKEN": tok}))
        try:
            http_get(url, hdr)
            auto.append(h)
        except Exception:
            pass
    return {"hosts": sorted(CONFIG["tokens"]), "auto": auto}


def integration_set(body):
    host = str(body.get("host") or "").strip().lower()
    host = re.sub(r"^https?://", "", host).split("/")[0]
    token = str(body.get("token") or "").strip()
    if not host or not HOST_RE.match(host):
        raise ValueError("Enter a host such as gitlab.example.com")
    if not token:
        raise ValueError("Paste an access token")
    if host == "github.com":
        url, hdr = "https://api.github.com/user", {"Authorization": "Bearer " + token}
    else:
        url, hdr = "https://%s/api/v4/user" % host, {"PRIVATE-TOKEN": token}
    try:
        data, _ = http_get(url, hdr)
        who = json.loads(data)
        name = who.get("username") or who.get("login") or "?"
    except Exception as e:
        raise ValueError("Token rejected by %s (%s)" % (host, e))
    with LOCK:
        CONFIG["tokens"][host] = token
        save_config()
    AVATARS.clear()
    out = integrations()
    out["user"] = name
    return out


def integration_remove(body):
    with LOCK:
        CONFIG["tokens"].pop(str(body.get("host") or "").lower(), None)
        save_config()
    AVATARS.clear()
    return integrations()


GLOBAL_GET = {"/api/repos": lambda p: list_repos()}
UNLOCKED_GET = {      # these do network calls: they lock only what they touch
    "/api/integrations": lambda p: integrations(),
    "/api/pulls": lambda p: pulls_for(p.get("repo")),
}
GLOBAL_POST = {
    "/api/open": lambda p: open_repo(p.get("path")),
    "/api/close": lambda p: close_repo(p.get("path")),
    "/api/workspace-create": lambda p: ws_create(p),
    "/api/workspace-switch": lambda p: ws_switch(p),
    "/api/workspace-rename": lambda p: ws_rename(p),
    "/api/workspace-delete": lambda p: ws_delete(p),
}
UNLOCKED_POST = {
    "/api/integration-set": lambda p: integration_set(p),
    "/api/integration-remove": lambda p: integration_remove(p),
}
REPO_GET = {
    "/api/state": lambda p: get_state(),
    "/api/remote-host": lambda p: {"host": (remote_info("") or ("",))[0]},
    "/api/branches": lambda p: get_branches(),
    "/api/status": lambda p: get_status(),
    "/api/extras": lambda p: get_extras(),
    "/api/graph": lambda p: get_graph(p.get("ref")),
    "/api/commit": lambda p: get_commit(p.get("sha")),
    "/api/diff": lambda p: {"text": get_diff(p)},
    "/api/conflict": lambda p: get_conflict(p),
}
REPO_POST = {
    "/api/checkout": lambda p: checkout(p),
    "/api/fetch": lambda p: fetch(),
    "/api/pull": lambda p: pull(p),
    "/api/push": lambda p: push(),
    "/api/new-branch": lambda p: new_branch(p),
    "/api/branch-create": lambda p: branch_create(p),
    "/api/branch-merge": lambda p: branch_merge(p),
    "/api/branch-rebase": lambda p: branch_rebase(p),
    "/api/branch-rename": lambda p: branch_rename(p),
    "/api/branch-push": lambda p: branch_push(p),
    "/api/branch-pull": lambda p: branch_pull(p),
    "/api/branch-reset": lambda p: branch_reset(p),
    "/api/branch-delete": lambda p: branch_delete(p),
    "/api/worktree-add": lambda p: worktree_add(p),
    "/api/worktree-remove": lambda p: worktree_remove(p),
    "/api/conflict-save": lambda p: conflict_save(p),
    "/api/conflict-take": lambda p: conflict_take(p),
    "/api/op-continue": lambda p: op_continue(p),
    "/api/op-abort": lambda p: op_abort(p),
    "/api/stage": lambda p: stage(p),
    "/api/unstage": lambda p: unstage(p),
    "/api/ignore": lambda p: ignore(p),
    "/api/stash-file": lambda p: stash_file(p),
    "/api/stash": lambda p: stash_all(),
    "/api/stash-apply": lambda p: stash_apply(p),
    "/api/stash-drop": lambda p: stash_drop(p),
    "/api/discard-file": lambda p: discard_files(p),
    "/api/discard-all": lambda p: discard_all(p),
    "/api/commit-create": lambda p: commit(p),
}


def call_repo(repo, fn, params):
    # Every repo route runs under the lock with STATE["repo"] pointing at the requested tab.
    with LOCK:
        if not repo or repo not in all_repos():
            raise RuntimeError("Repository is not open")
        STATE["repo"] = repo
        return fn(params)


IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
               ".webp": "image/webp", ".bmp": "image/bmp", ".ico": "image/x-icon"}


def image_blob(q):
    # raw bytes of an image: rev is "worktree", "index" or a commit-ish (HEAD, sha, sha^); only image extensions are served
    path, rev = q.get("path") or "", q.get("rev") or "worktree"
    ctype = IMAGE_TYPES.get(os.path.splitext(path)[1].lower())
    if not path or not ctype:
        raise ValueError("Not an image")
    root = os.path.realpath(STATE["repo"])
    if rev == "worktree":
        full = os.path.realpath(os.path.join(root, path))
        if not full.startswith(root + os.sep) or not os.path.isfile(full):
            raise ValueError("No such file")
        with open(full, "rb") as f:
            return f.read(), ctype
    if rev == "index":
        spec = ":" + path
    elif re.fullmatch(r"HEAD|[0-9a-fA-F]{4,40}\^?", rev):
        spec = rev + ":" + path
    else:
        raise ValueError("Bad revision")
    p = subprocess.run(["git", "-C", root, "show", spec], capture_output=True)
    if p.returncode != 0:
        raise ValueError("No such file")
    return p.stdout, ctype


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_bytes(self, data, ctype, code=200, cache="no-store"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, obj, code=200):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_bytes(data, "application/json; charset=utf-8", code)

    def refuse(self, post=False, page=False):
        # Any web page the user opens can send requests to 127.0.0.1. Serve only this app's own page:
        # the Host must be this server (blocks DNS rebinding), the Origin, if sent, must be this server,
        # the browser must not mark the request as coming from another site, and a POST must be JSON
        # (a cross-site page cannot send that without a CORS preflight, which this server never answers).
        port = self.server.server_address[1]
        own = ("127.0.0.1:%d" % port, "localhost:%d" % port)
        if (self.headers.get("Host") or "").lower() not in own:
            return "Unknown host"
        origin = (self.headers.get("Origin") or "").lower()
        if origin and origin not in ["http://" + h for h in own]:
            return "Cross-origin request"
        # The page itself may be opened from anywhere (a link, the browser's start page); its API calls may not.
        if not page and (self.headers.get("Sec-Fetch-Site") or "").lower() in ("cross-site", "same-site"):
            return "Cross-site request"
        if post and (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            return "Expected JSON"
        return None

    def do_GET(self):
        u = urlparse(self.path)
        bad = self.refuse(page=u.path == "/")
        if bad:
            return self.send_json({"error": bad}, 403)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path == "/":
                with open(os.path.join(HERE, "index.html"), "rb") as f:
                    return self.send_bytes(f.read(), "text/html; charset=utf-8")
            if u.path == "/api/avatar":
                email = q.get("email", "")
                res = avatar_for(q.get("repo"), email, q.get("name", "")[:100]) if "@" in email and len(email) < 200 else None
                if res:
                    return self.send_bytes(res[0], res[1], cache="private, max-age=86400")
                return self.send_bytes(b"", "text/plain", 404, cache="private, max-age=600")
            if u.path == "/api/image":
                data, ctype = call_repo(q.get("repo"), image_blob, q)
                return self.send_bytes(data, ctype)
            if u.path in UNLOCKED_GET:
                return self.send_json(UNLOCKED_GET[u.path](q))
            if u.path in GLOBAL_GET:
                with LOCK:
                    return self.send_json(GLOBAL_GET[u.path](q))
            if u.path in REPO_GET:
                return self.send_json(call_repo(q.get("repo"), REPO_GET[u.path], q))
            return self.send_json({"error": "Not found"}, 404)
        except Exception as e:
            self.send_json({"error": str(e)}, 400)

    def do_POST(self):
        bad = self.refuse(post=True)
        if bad:
            return self.send_json({"error": bad}, 403)
        u = urlparse(self.path)
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
            if u.path == "/api/pick":
                return self.send_json(pick_folder())
            if u.path in UNLOCKED_POST:
                return self.send_json(UNLOCKED_POST[u.path](body))
            if u.path in GLOBAL_POST:
                with LOCK:
                    return self.send_json(GLOBAL_POST[u.path](body))
            if u.path in REPO_POST:
                return self.send_json(call_repo(body.get("repo"), REPO_POST[u.path], body))
            return self.send_json({"error": "Not found"}, 404)
        except Exception as e:
            self.send_json({"error": str(e)}, 400)


if __name__ == "__main__":
    load_config()
    if len(sys.argv) > 1:
        try:
            open_repo(sys.argv[1])
        except RuntimeError as e:
            print(e)
    port = int(os.environ.get("PORT", "8765"))
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = "http://127.0.0.1:%d" % port
    print("Rebasilisk running at %s (Ctrl+C to quit)" % url)
    if os.environ.get("NO_BROWSER") != "1":
        threading.Timer(0.8, webbrowser.open, args=[url]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
