"""把 docs/ 中的静态文件通过 GitHub Contents API 发布到 zyp101.github.io。"""
from __future__ import annotations

import argparse
import base64
import hashlib
import sys
from pathlib import Path

import requests

from .config import ROOT, get_env, load_env

DOCS_DIR = ROOT / "docs"
FILES = ["index.html", "admin.html", "unsubscribe.html", "verify.html", "config.js", "data.json", "data.js"]


class PublishError(RuntimeError):
    pass


def _git_blob_sha(data: bytes) -> str:
    """计算 Git blob SHA，用于判断远端文件内容是否与本地完全一致。"""
    return hashlib.sha1(b"blob " + str(len(data)).encode("ascii") + b"\0" + data).hexdigest()


def publish_file(
    session: requests.Session,
    repo: str,
    branch: str,
    path: str,
    local_path: Path,
    token: str,
) -> bool:
    """发布单个文件；远端内容与本地一致时跳过提交，返回是否产生了新提交。"""
    api_url = f"https://api.github.com/repos/{repo}/contents/{path}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    raw = local_path.read_bytes()
    local_blob_sha = _git_blob_sha(raw)
    content = base64.b64encode(raw).decode("ascii")

    for attempt in range(2):
        resp = session.get(api_url, params={"ref": branch}, headers=headers, timeout=30)
        sha = None
        if resp.status_code == 200:
            sha = resp.json().get("sha")
        elif resp.status_code != 404:
            raise PublishError(f"读取 {path} 失败：{resp.status_code} {resp.text[:500]}")
        if sha and sha == local_blob_sha:
            print(f"⏭️ 内容未变化，跳过 {path}")
            return False

        payload = {
            "message": f"更新统计调查任务站点：{path}",
            "content": content,
            "branch": branch,
        }
        if sha:
            payload["sha"] = sha
        put = session.put(api_url, json=payload, headers=headers, timeout=30)
        if put.status_code in (200, 201):
            print(f"✅ 已发布 {path}")
            return True
        if put.status_code in (409, 422) and attempt == 0:
            continue
        raise PublishError(f"发布 {path} 失败：{put.status_code} {put.text[:500]}")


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
        print(f"[dry-run] 将发布 {len(FILES)} 个文件到 {get_env('PAGES_REPO', 'zyp101/zyp101.github.io')}")
        return 0

    token = get_env("GH_PAGES_TOKEN") or get_env("GITHUB_TOKEN")
    if not token:
        print("❌ 缺少环境变量：GH_PAGES_TOKEN", file=sys.stderr)
        return 2
    repo = get_env("PAGES_REPO", "zyp101/zyp101.github.io") or "zyp101/zyp101.github.io"
    branch = get_env("PAGES_BRANCH", "main") or "main"

    session = requests.Session()
    published = 0
    skipped = 0
    try:
        for name in FILES:
            if publish_file(session, repo, branch, name, DOCS_DIR / name, token):
                published += 1
            else:
                skipped += 1
    except Exception as exc:  # noqa: BLE001
        print(f"❌ 发布失败：{exc}", file=sys.stderr)
        return 1
    print(f"发布完成：更新 {published} 个文件，跳过未变化 {skipped} 个文件")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())