import base64
import tempfile
import unittest
from pathlib import Path

from agri_reminder import publish_pages


class _Resp:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload or {}
        self.text = text or ""
        self.ok = 200 <= status_code < 300

    def json(self):
        return self._payload


class _FakeSession:
    def __init__(self, remote_shas, conflict_once=False):
        self.remote_shas = dict(remote_shas)
        self.conflict_once = conflict_once
        self.calls = []
        self.blobs = {}
        self._blob_seq = 0

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        if method == "GET" and "/git/ref/heads/" in url:
            return _Resp(payload={"object": {"sha": "commit-1"}})
        if method == "GET" and "/git/commits/commit-1" in url:
            return _Resp(payload={"tree": {"sha": "tree-1"}})
        if method == "GET" and "/git/trees/tree-1" in url:
            tree = [
                {"path": path, "type": "blob", "sha": sha}
                for path, sha in self.remote_shas.items()
            ]
            return _Resp(payload={"tree": tree, "truncated": False})
        if method == "POST" and url.endswith("/git/blobs"):
            self._blob_seq += 1
            sha = f"blob-{self._blob_seq}"
            self.blobs[sha] = kwargs["json"]["content"]
            return _Resp(status_code=201, payload={"sha": sha})
        if method == "POST" and url.endswith("/git/trees"):
            return _Resp(status_code=201, payload={"sha": "tree-2"})
        if method == "POST" and url.endswith("/git/commits"):
            return _Resp(status_code=201, payload={"sha": "commit-2"})
        if method == "PATCH" and "/git/refs/heads/" in url:
            if self.conflict_once:
                self.conflict_once = False
                return _Resp(status_code=422, text="Reference update failed")
            return _Resp(payload={"ref": "refs/heads/main"})
        raise AssertionError(f"unexpected request: {method} {url}")


class PublishPagesTests(unittest.TestCase):
    def _docs_dir(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        for name in publish_pages.FILES:
            (d / name).write_text(f"content-{name}", encoding="utf-8")
        return d

    def test_unchanged_files_are_skipped_without_commit(self):
        docs = self._docs_dir()
        remote = {name: publish_pages._git_blob_sha((docs / name).read_bytes()) for name in publish_pages.FILES}
        session = _FakeSession(remote)
        published, skipped, commit_sha = publish_pages.publish_all(
            session, "zyp101/zyp101.github.io", "main", docs, "token"
        )
        self.assertEqual((published, skipped, commit_sha), (0, len(publish_pages.FILES), None))
        self.assertFalse(any(m in ("POST", "PATCH") for m, _, _ in session.calls))

    def test_changed_files_published_in_single_commit(self):
        docs = self._docs_dir()
        remote = {name: publish_pages._git_blob_sha((docs / name).read_bytes()) for name in publish_pages.FILES}
        remote["index.html"] = "old-index-sha"
        remote["data.json"] = "old-data-sha"
        session = _FakeSession(remote)
        published, skipped, commit_sha = publish_pages.publish_all(
            session, "zyp101/zyp101.github.io", "main", docs, "token"
        )
        self.assertEqual(published, 2)
        self.assertEqual(skipped, len(publish_pages.FILES) - 2)
        self.assertEqual(commit_sha, "commit-2")
        patch_calls = [c for c in session.calls if c[0] == "PATCH"]
        self.assertEqual(len(patch_calls), 1)
        self.assertEqual(patch_calls[0][2]["json"]["sha"], "commit-2")
        commit_calls = [c for c in session.calls if c[0] == "POST" and c[1].endswith("/git/commits")]
        self.assertEqual(len(commit_calls), 1)
        self.assertEqual(commit_calls[0][2]["json"]["parents"], ["commit-1"])
        tree_calls = [c for c in session.calls if c[0] == "POST" and c[1].endswith("/git/trees")]
        self.assertEqual(tree_calls[0][2]["json"]["base_tree"], "tree-1")
        paths = [entry["path"] for entry in tree_calls[0][2]["json"]["tree"]]
        self.assertEqual(sorted(paths), ["data.json", "index.html"])
        for entry in tree_calls[0][2]["json"]["tree"]:
            decoded = base64.b64decode(session.blobs[entry["sha"]]).decode("utf-8")
            self.assertEqual(decoded, (docs / entry["path"]).read_text(encoding="utf-8"))

    def test_ref_conflict_is_reported_for_retry(self):
        docs = self._docs_dir()
        remote = {name: "old" for name in publish_pages.FILES}
        session = _FakeSession(remote, conflict_once=True)
        with self.assertRaises(publish_pages.PublishConflict):
            publish_pages.publish_all(session, "zyp101/zyp101.github.io", "main", docs, "token")


if __name__ == "__main__":
    unittest.main()
