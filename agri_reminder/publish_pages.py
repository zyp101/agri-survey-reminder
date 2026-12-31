"""把 docs/ 中的静态文件通过 GitHub Git Data API 原子发布到 zyp101.github.io。

所有有变化的文件通过一次 commit 提交，避免逐个文件提交中途失败造成新旧文件混合。
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import sys
from pathlib import Path
from urllib.parse import quote

import requests

from .config import ROOT, get_env, load_env

DOCS_DIR = ROOT / "docs"
FILES = ["index.html", "admin.html", "unsubscribe.html", "verify.html", "config.js", "data.json", "data.js"]


class PublishError(RuntimeError):
    pass


class PublishConflict(PublishError):
    """远端分支在发布过程中被其他提交更新，可重新读取后重试。"""


def _git_blob_sha(data: bytes) -> str:
    """计算 Git blob SHA，用于判断远端文件内容是否与本地完全一致。"""
    return hashlib.sha1(b"blob " + str(len(data)).encode("ascii") + b"\0" + data).hexdigest()


def _api(
    session: requests.Session,
    method: str,
    url: str,
    token: str,
    *,
    context: str,
    allow_conflict: bool = False,
    **kwargs,
) -> dict:
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    resp = session.request(method, url, headers=headers, timeout=30, **kwargs)
    if not resp.ok:
        if allow_conflict and resp.status_code in (409, 422):
            raise PublishConflict(f"{context}失败（远端有新提交，将重试）：{resp.status_code} {resp.text[:300]}")
        raise PublishError(f"{context}失败：{resp.status_code} {resp.text[:500]}")
    try:
        return resp.json()
    except ValueError:
        return {}


def publish_all(
    session: requests.Session,
    repo: str,
    branch: str,
    docs_dir: Path,
    token: str,
) -> tuple[int, int, str | None]:
    """比较本地与远端内容，并用一次 commit 原子发布全部变化文件。

    返回 (更新文件数, 跳过文件数, 新 commit SHA 或 None)。
    """
    api = f"https://api.github.com/repos/{repo}"
    ref_path = quote(branch, safe="/")

    ref = _api(
        session, "GET", f"{api}/git/ref/heads/{ref_path}", token,
        context="读取分支引用",
    )
    commit_sha = (ref.get("object") or {}).get("sha")
    if not commit_sha:
        raise PublishError("读取分支引用失败：返回中没有 commit SHA")

    commit = _api(
        session, "GET", f"{api}/git/commits/{commit_sha}", token,
        context="读取当前提交",
    )
    base_tree_sha = (commit.get("tree") or {}).get("sha")
    if not base_tree_sha:
        raise PublishError("读取当前提交失败：返回中没有 tree SHA")

    tree = _api(
        session, "GET", f"{api}/git/trees/{base_tree_sha}?recursive=1", token,
        context="读取远端文件树",
    )
    remote_shas = {
        str(entry.get("path")): str(entry.get("sha"))
        for entry in (tree.get("tree") or [])
        if entry.get("type") == "blob" and entry.get("path") and entry.get("sha")
    }

    changed: list[tuple[str, bytes]] = []
    skipped = 0
    for name in FILES:
        local_path = docs_dir / name
        if not local_path.exists():
            raise PublishError(f"docs 缺少文件：{name}，请先运行 build_site")
        raw = local_path.read_bytes()
        if remote_shas.get(name) == _git_blob_sha(raw):
            print(f"⏭️ 内容未变化，跳过 {name}")
            skipped += 1
        else:
            print(f"📦 待发布 {name}")
            changed.append((name, raw))

    if not changed:
        return 0, skipped, None

    blob_entries = []
    for name, raw in changed:
        blob = _api(
            session, "POST", f"{api}/git/blobs", token,
            context=f"创建 {name} 的 blob ",
            json={"content": base64.b64encode(raw).decode("ascii"), "encoding": "base64"},
        )
        blob_sha = blob.get("sha")
        if not blob_sha:
            raise PublishError(f"创建 {name} 的 blob 失败：返回中没有 sha")
        blob_entries.append({"path": name, "mode": "100644", "type": "blob", "sha": blob_sha})

    new_tree = _api(
        session, "POST", f"{api}/git/trees", token,
        context="创建新文件树",
        json={"base_tree": base_tree_sha, "tree": blob_entries},
    )
    tree_sha = new_tree.get("sha")
    if not tree_sha:
        raise PublishError("创建新文件树失败：返回中没有 sha")

    new_commit = _api(
        session, "POST", f"{api}/git/commits", token,
        context="创建发布提交",
        json={
            "message": f"更新统计调查任务站点：{len(changed)} 个文件",
            "tree": tree_sha,
            "parents": [commit_sha],
        },
    )
    new_commit_sha = new_commit.get("sha")
    if not new_commit_sha:
        raise PublishError("创建发布提交失败：返回中没有 sha")

    _api(
        session, "PATCH", f"{api}/git/refs/heads/{ref_path}", token,
        context="更新远端分支",
        allow_conflict=True,
        json={"sha": new_commit_sha, "force": False},
    )
    return len(changed), skipped, new_commit_sha


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="发布站点到 GitHub Pages")
    parser.add_argument("--dry-run", action="store_true", help="只检查文件，不请求 GitHub")
    args = parser.parse_args(argv)
    load_env()

    missing = [name for name in FILES if not (DOCS_DIR / name).exists()]
    if missing:
        print(f"❌ docs 缺少文件：{', '.join(missing)}，请先运行 build_site", file=sys.stderr)
        return 2

    if args.dry_run:
        print(f"[dry-run] 将原子发布 {len(FILES)} 个候选文件到 {get_env('PAGES_REPO', 'zyp101/zyp101.github.io')}")
        return 0

    token = get_env("GH_PAGES_TOKEN") or get_env("GITHUB_TOKEN")
    if not token:
        print("❌ 缺少环境变量：GH_PAGES_TOKEN", file=sys.stderr)
        return 2
    repo = get_env("PAGES_REPO", "zyp101/zyp101.github.io") or "zyp101/zyp101.github.io"
    branch = get_env("PAGES_BRANCH", "main") or "main"

    session = requests.Session()
    last_error: Exception | None = None
    for attempt in range(2):
        try:
            published, skipped, commit_sha = publish_all(session, repo, branch, DOCS_DIR, token)
            if published == 0:
                print(f"发布完成：内容均未变化，跳过 {skipped} 个文件，无需提交")
            else:
                print(
                    f"发布完成：1 次提交更新 {published} 个文件，跳过未变化 {skipped} 个文件"
                    + (f"（commit {commit_sha[:7]}）" if commit_sha else "")
                )
            return 0
        except PublishConflict as exc:
            last_error = exc
            print(f"🌐 {exc}", file=sys.stderr)
            continue
        except Exception as exc:  # noqa: BLE001
            print(f"❌ 发布失败：{exc}", file=sys.stderr)
            return 1
    print(f"❌ 发布失败：{last_error}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
