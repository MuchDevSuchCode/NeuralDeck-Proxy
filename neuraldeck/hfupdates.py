"""Has a downloaded model been updated on Hugging Face since?

Each file the downloader fetched has a note beside it (written by
huggingface_hub under <folder>/.cache/huggingface/download) with the commit
it came from and its content hash. Comparing that hash with the one the
repository lists now says whether the file was replaced upstream.

The note does not say which repository, so the downloader also writes
.neuraldeck-source.json into the folder. For folders older than that, the
repository is looked for by the folder's name and accepted only on proof:
a file with the same hash, or the local commit in the repository's history.

Nothing here runs by itself: a check sends the names of the models on this
machine to huggingface.co, so it happens when asked for.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

SOURCE = ".neuraldeck-source.json"
_DOCS = re.compile(r"(?i)(^|/)(readme[^/]*|license[^/]*|notice[^/]*|\.gitattributes|\.gitignore)$|\.(md|png|jpe?g|gif|webp|svg)$")
_NOTES = Path(".cache") / "huggingface" / "download"


def note_source(folder, repo: str) -> None:
    """Remember which repository a folder's files came from."""
    try:
        Path(folder, SOURCE).write_text(json.dumps({"repo": repo}), encoding="utf-8")
    except OSError:
        pass


def source(folder) -> str | None:
    try:
        repo = json.loads(Path(folder, SOURCE).read_text(encoding="utf-8")).get("repo")
        return repo if isinstance(repo, str) and repo.count("/") == 1 else None
    except (OSError, ValueError, AttributeError):
        return None


def local_files(folder, only: set = None) -> dict:
    """{file name: (commit, hash)} for the files with a download note.
    `only` keeps it to those base names, for a folder several models share."""
    out = {}
    base = Path(folder) / _NOTES
    for note in base.rglob("*.metadata") if base.is_dir() else []:
        name = note.name[:-len(".metadata")]
        if only is not None and name not in only:
            continue
        try:
            lines = note.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        # a file the downloader moved up out of a subfolder is still noted under it
        if len(lines) >= 2 and (Path(folder, name).exists()
                                or Path(folder, note.relative_to(base).parent, name).exists()):
            out[str(note.relative_to(base))[:-len(".metadata")].replace(os.sep, "/")] = (
                lines[0].strip(), lines[1].strip())
    return out


def _remote(api, repo: str) -> dict:
    """{file name: {hashes}} as the repository lists them now."""
    info = api.model_info(repo, files_metadata=True)
    out = {}
    for s in info.siblings or []:
        lfs = getattr(s, "lfs", None)
        sha = lfs.get("sha256") if isinstance(lfs, dict) else getattr(lfs, "sha256", None)
        out[s.rfilename] = {h for h in (sha, getattr(s, "blob_id", None)) if h}
    return out


def _find_repo(api, folder: Path, files: dict):
    """The repository an unlabelled folder came from, or None. Proof only."""
    # the folder is named after the repository or after one of its files,
    # so the name is searched for as it is and without its quantisation tail
    names = [folder.name]
    short = re.sub(r"(?i)[-._](gguf|i?q\d[\w]*|bf16|f16|f32|\d+(\.\d+)?bpw|mtp|exl\d)$", "", folder.name)
    while short != names[-1] and len(names) < 4:
        names.append(short)
        short = re.sub(r"(?i)[-._](gguf|i?q\d[\w]*|bf16|f16|f32|\d+(\.\d+)?bpw|mtp|exl\d)$", "", short)
    found = []
    for name in names:
        try:
            found += [m.id for m in api.list_models(search=name, limit=15) if m.id not in found]
        except Exception:
            continue
    # an exact name first, then the most downloaded as the search returned them
    found.sort(key=lambda r: r.split("/")[-1].lower() != folder.name.lower())
    commits = {c for c, _ in files.values()}
    hashes = {h for _, h in files.values()}
    for repo in found[:10]:
        try:
            remote = _remote(api, repo)
            if any(hashes & hs for hs in remote.values()):
                return repo
            if commits & {c.commit_id for c in api.list_repo_commits(repo)}:
                return repo
        except Exception:
            continue
    return None


def check(models: list, roots: set, token: str = None) -> list:
    """One row per model folder: {"name", "folder", "repo", "state",
    "changed", "note"}. state is current, update or unknown."""
    from huggingface_hub import HfApi
    api = HfApi(token=token or None)
    rows, seen = [], set()
    for m in models:
        main = m.get("path") or ""
        folder = Path(main) if os.path.isdir(main) else Path(main).parent
        shared = str(folder) in roots              # loose files in a models folder
        key = (str(folder), m["name"] if shared else "")
        if key in seen:
            continue
        seen.add(key)
        row = {"name": m["name"] if shared else folder.name, "folder": str(folder),
               "repo": None, "state": "unknown", "changed": [], "note": ""}
        rows.append(row)
        files = local_files(folder, {os.path.basename(f) for f in m.get("files") or [main]} if shared else None)
        if not files:
            row["note"] = "not downloaded from here, so there is nothing to compare"
            continue
        repo = None if shared else source(folder)
        if repo is None:
            repo = _find_repo(api, folder, files)
            if repo and not shared:
                note_source(folder, repo)
        if repo is None:
            row["note"] = "which repository it came from is not known"
            continue
        row["repo"] = repo
        try:
            remote = _remote(api, repo)
        except Exception as e:
            row["note"] = f"Hugging Face did not answer for {repo} ({type(e).__name__})"
            continue
        # a reworded model card is not a new model
        here = [n for n in files if n in remote and not _DOCS.search(n)]
        if not here:
            row["note"] = "its files are no longer in the repository"
            continue
        row["changed"] = sorted(n for n in here if files[n][1] not in remote[n])
        row["state"] = "update" if row["changed"] else "current"
    return rows
