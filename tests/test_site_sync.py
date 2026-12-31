"""校验 web/ 源页面与 docs/ 发布页面保持一致，防止误发布旧版后台。"""
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PAGES = ["index.html", "admin.html", "unsubscribe.html", "verify.html"]


def normalized(path: pathlib.Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


class SiteSyncTests(unittest.TestCase):
    def test_docs_pages_match_web_pages(self):
        for name in PAGES:
            with self.subTest(page=name):
                web = normalized(ROOT / "web" / name)
                docs = normalized(ROOT / "docs" / name)
                self.assertEqual(web, docs, f"docs/{name} 与 web/{name} 不一致，请先执行 python -m agri_reminder.build_site")


if __name__ == "__main__":
    unittest.main()
