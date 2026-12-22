"""把 docs/ 中的静态文件通过 GitHub Contents API 发布到 zyp101.github.io。"""
from __future__ import annotations

import argparse
import base64
import sys
from pathlib import Path

import requests

from .config import ROOT, get_env, load_env

DOCS_DIR = ROOT / "docs"
FILES = ["index.html", "admin.html", "unsubscribe.html", "confirm.html", "config.js", "data.json", "data.js"]


class PublishError(RuntimeError):
    pass


def publish_file(
    session: requests.Session,
    repo: str,
    branch: str,
    path: str,
    local_path: Path,
    token: str,
) -> None:
    api_url = f"https://api.github.com/repos/{repo}/contents/{path}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    content = base64.b64encode(local_path.read_bytes()).decode("ascii")

    for attempt in range(2):
        resp = session.get(api_url, params={"ref": branch}, headers=headers, timeout=30)
        sha = None
        if resp.status_code == 200:
            sha = resp.json().get("sha")
        elif resp.status_code != 404:
            raise PublishError(f"读取 {path} 失败：{resp.status_code} {resp.text[:500]}")

        payload = {
            "message": f"更新农业调查任务站点：{path}",
            "content": content,
            "branch": branch,
        }
        if sha:
            payload["sha"] = sha
        put = session.put(api_url, json=payload, headers=headers, timeout=30)
        if put.status_code in (200, 201):
            print(f"✅ 已发布 {path}")
            return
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
    try:
        for name in FILES:
            publish_file(session, repo, branch, name, DOCS_DIR / name, token)
    except Exception as exc:  # noqa: BLE001
        print(f"❌ 发布失败：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())