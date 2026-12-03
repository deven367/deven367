import copy
import io
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from scripts import update_readme as updater


CONFIG = {
    "username": "deven367", "featured_project": "unhoard", "recent_limit": 4,
    "exclude": ["deven367"], "descriptions": {},
}
TEMPLATE = """# Handwritten introduction

<!-- featured_release starts -->
old link
<!-- featured_release ends -->

<!-- recent_projects starts -->
old projects
<!-- recent_projects ends -->

Keep this paragraph and [link](https://example.com) untouched.

<!-- updated_at starts -->
old date
<!-- updated_at ends -->
"""
NOW = datetime(2026, 12, 3, tzinfo=timezone.utc)


def project(name="unhoard", **changes):
    result = {
        "name": name, "owner": {"login": "deven367"}, "private": False,
        "fork": False, "archived": False, "pushed_at": "2026-12-03T02:00:00Z",
        "description": "A useful project.", "language": "Python",
    }
    result.update(changes)
    return result


class UpdateReadmeTests(unittest.TestCase):
    def test_pagination_filtering_and_global_push_order(self):
        # A recent original project on page two must not be missed behind forks.
        page_one = [project(f"fork-{i}", fork=True) for i in range(95)] + [
            project("private", private=True), project("archive", archived=True),
            project("deven367"), project("foreign", owner={"login": "someone-else"}),
            project("no-push", pushed_at=None),
        ]
        page_two = [project("older", pushed_at="2026-01-01T00:00:00Z"), project()]
        with patch.object(updater, "fetch_json", side_effect=[page_one, page_two]) as fetch:
            result = updater.public_projects(CONFIG)
        self.assertEqual([repo["name"] for repo in result], ["unhoard", "older"])
        self.assertIn("page=2", fetch.call_args_list[1].args[0])
        self.assertTrue(all(call.args[0].startswith("/users/deven367/repos?") for call in fetch.call_args_list))

    def test_release_and_updates_preserve_handwritten_content(self):
        result = updater.build_readme(TEMPLATE, CONFIG, [project()], {"tag_name": "v0.2.0"}, NOW)
        self.assertTrue(result.startswith("# Handwritten introduction\n"))
        self.assertIn("Keep this paragraph and [link](https://example.com) untouched.", result)
        self.assertIn("[Latest release: v0.2.0](https://github.com/deven367/unhoard/releases/tag/v0.2.0)", result)
        self.assertIn("| 03 Dec 2026 | [unhoard]", result)
        self.assertIn("Updated 03 Dec 2026", result)

    def test_same_data_does_not_change_footer_or_create_daily_noise(self):
        initial = updater.build_readme(TEMPLATE, CONFIG, [project()], None, NOW)
        later = datetime(2026, 12, 10, tzinfo=timezone.utc)
        self.assertEqual(updater.build_readme(initial, CONFIG, [project()], None, later), initial)

    def test_missing_release_keeps_project_link_and_removes_stale_release(self):
        initial = updater.build_readme(TEMPLATE, CONFIG, [project()], {"tag_name": "v1"}, NOW)
        result = updater.build_readme(initial, CONFIG, [project()], None, NOW)
        self.assertIn("[Explore the project →](https://github.com/deven367/unhoard)", result)
        self.assertNotIn("Latest release:", result)

    def test_description_override_null_fallback_and_row_limit(self):
        config = copy.deepcopy(CONFIG)
        config["descriptions"]["unhoard"] = "Curated description."
        projects = [project(), project("no-description", description=None), project("no-language", description=None, language=None)]
        result = updater.build_readme(TEMPLATE, config, projects, None, NOW)
        self.assertIn("Curated description.", result)
        self.assertIn("Python project.", result)
        self.assertIn("Project on GitHub.", result)
        config["recent_limit"] = 1
        limited = updater.build_readme(TEMPLATE, config, projects, None, NOW)
        self.assertNotIn("no-description", limited)

    def test_untrusted_metadata_cannot_break_table_or_inject_html(self):
        repo = project(description="<img src=x> | [click](evil)\n**bold** & `code`")
        result = updater.build_readme(TEMPLATE, CONFIG, [repo], {"tag_name": "release/1[beta]"}, NOW)
        row = next(line for line in result.splitlines() if "[unhoard]" in line)
        self.assertEqual(row.count("|"), 4)
        self.assertNotIn("<img", row)
        self.assertNotIn("[click]", row)
        self.assertIn("&#124;", row)
        self.assertIn("/releases/tag/release%2F1%5Bbeta%5D", result)

    def test_dates_are_normalized_to_utc(self):
        self.assertEqual(updater.date("2026-12-02T23:30:00-05:00"), "03 Dec 2026")

    def test_missing_duplicate_and_reversed_markers_fail(self):
        for name in ("featured_release", "recent_projects", "updated_at"):
            start, end = f"<!-- {name} starts -->", f"<!-- {name} ends -->"
            broken = [TEMPLATE.replace(end, ""), TEMPLATE + start, TEMPLATE.replace(start, "TEMP").replace(end, start).replace("TEMP", end)]
            for readme in broken:
                with self.subTest(name=name, readme=readme), self.assertRaises(ValueError):
                    updater.build_readme(readme, CONFIG, [project()], None, NOW)

    def test_only_release_404_is_treated_as_missing(self):
        for status, allow_missing in [(403, True), (500, True), (404, False)]:
            error = HTTPError("https://api.github.com/test", status, "error", {}, io.BytesIO())
            with self.subTest(status=status), patch.object(updater, "urlopen", side_effect=error):
                with self.assertRaises(RuntimeError):
                    updater.fetch_json("/test", allow_missing=allow_missing)
        error = HTTPError("https://api.github.com/test", 404, "missing", {}, io.BytesIO())
        with patch.object(updater, "urlopen", side_effect=error):
            self.assertIsNone(updater.fetch_json("/test", allow_missing=True))

    def test_failed_refresh_leaves_existing_readme_intact(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            readme = root / "README.md"
            readme.write_text(TEMPLATE)
            (root / "profile.json").write_text(json.dumps(CONFIG))
            with patch.object(updater, "ROOT", root), patch.object(updater, "public_projects", return_value=[project()]):
                with patch.object(updater, "fetch_json", side_effect=RuntimeError("rate limited")):
                    with self.assertRaises(RuntimeError):
                        updater.main()
                self.assertEqual(readme.read_text(), TEMPLATE)
                malformed = TEMPLATE.replace("<!-- updated_at ends -->", "")
                readme.write_text(malformed)
                with patch.object(updater, "fetch_json", return_value=None):
                    with self.assertRaises(ValueError):
                        updater.main()
                self.assertEqual(readme.read_text(), malformed)


if __name__ == "__main__":
    unittest.main()
