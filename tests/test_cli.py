import contextlib
import io
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from friday_digest.cli import main

from .util import NOW, fixture_url


def run(*argv) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


class CliTests(unittest.TestCase):
    def setUp(self):
        # The fixtures are dated July 2026, so hold the clock at that week.
        for name, module in list(sys.modules.items()):
            if name.startswith("friday_digest.") and hasattr(module, "now_utc"):
                patcher = mock.patch.object(module, "now_utc", return_value=NOW)
                patcher.start()
                self.addCleanup(patcher.stop)
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "digest.toml").write_text(
            f"""
[digest]
name = "Test Digest"
timezone = "UTC"

[arxiv]
categories = ["cs.LG"]
keywords = ["continual learning", "lifelong learning"]
api_base = "{fixture_url('arxiv.atom')}"

[github]
api_base = "{fixture_url('github_search.json')}"

[[github.searches]]
name = "cl"
query = "topic:continual-learning"

[[feeds]]
name = "Blog"
url = "{fixture_url('rss2.xml')}"

[newsletter]
from = "Tester <tester@example.com>"
""",
            encoding="utf-8",
        )

    def tearDown(self):
        self.tmp.cleanup()

    def d(self, *argv):
        return run("--dir", str(self.root), *argv)

    def test_init_new_and_refuse_existing(self):
        fresh = self.root / "fresh"
        code, out, _ = run("--dir", str(fresh), "init")
        self.assertEqual(code, 0)
        self.assertIn("created", out)
        code, _, err = run("--dir", str(fresh), "init")
        self.assertEqual(code, 1)
        self.assertIn("already exists", err)

    def test_scan_digest_keep_flow(self):
        code, out, _ = self.d("scan")
        self.assertEqual(code, 0)
        self.assertIn("harvested", out)

        code, out, _ = self.d("add", "https://example.com/post", "--title", "A Post", "--note", "good")
        self.assertEqual(code, 0)
        self.assertIn("captured", out)

        code, out, _ = self.d("digest", "--dry")
        self.assertEqual(code, 0)
        self.assertIn("Unlock meter", out)
        self.assertIn("Papers", out)

        code, out, _ = self.d("digest")
        self.assertEqual(code, 0)
        self.assertIn("digest for", out)
        digests = list((self.root / "digests").glob("*.md"))
        self.assertEqual(len(digests), 1)

        code, out, _ = self.d("list", "--limit", "50")
        self.assertEqual(code, 0)
        self.assertIn("A Post", out)

        # find the captured link's id from list output
        line = next(l for l in out.splitlines() if "A Post" in l)
        item_id = line.split()[0]

        code, out, _ = self.d("keep", item_id, "--blurb", "worth it", "--feature")
        self.assertEqual(code, 0)
        self.assertIn("kept", out)

        code, out, _ = self.d("list", "--kept")
        self.assertIn("A Post", out)

        code, out, _ = self.d("show", item_id)
        self.assertEqual(code, 0)
        self.assertIn("blurb", out)
        self.assertIn("featured", out)

    def test_keep_unknown_id_fails(self):
        code, _, err = self.d("keep", "999")
        self.assertEqual(code, 1)
        self.assertIn("no item", err)

    def test_newsletter_locked(self):
        self.d("scan")
        code, out, _ = self.d("list", "--limit", "1")
        item_id = out.split()[0]
        self.d("keep", item_id)
        code, _, err = self.d("newsletter", "build")
        self.assertEqual(code, 1)
        self.assertIn("locked", err)
        self.assertIn("0/4", err)

    def test_newsletter_override_builds(self):
        self.d("scan")
        _, out, _ = self.d("list", "--limit", "1")
        item_id = out.split()[0]
        self.d("keep", item_id, "--blurb", "lead of the week", "--feature")
        code, out, _ = self.d("newsletter", "build", "--override", "--intro", "hello")
        self.assertEqual(code, 0)
        self.assertIn("№1", out)
        html_files = list((self.root / "newsletter").glob("*.html"))
        self.assertEqual(len(html_files), 1)

        code, out, _ = self.d("newsletter", "eml", "--to", "me@example.com")
        self.assertEqual(code, 0)
        self.assertIn(".eml", out)

    def test_cron_show_prints_without_installing(self):
        code, out, _ = self.d("cron", "show", "--time", "14:30")
        self.assertEqual(code, 0)
        self.assertIn("launchd plist", out)
        self.assertIn("crontab", out)
        self.assertIn("14", out)

    def test_status_runs(self):
        code, out, _ = self.d("status")
        self.assertEqual(code, 0)
        self.assertIn("streak", out)
        self.assertIn("Test Digest", out)

    def test_open_without_digest_errors(self):
        code, _, err = self.d("open")
        self.assertEqual(code, 1)
        self.assertIn("no digest yet", err)

    def test_missing_workspace(self):
        code, _, err = run("--dir", str(self.root / "nowhere"), "status")
        self.assertEqual(code, 1)
        self.assertIn("digest.toml", err)


if __name__ == "__main__":
    unittest.main()
