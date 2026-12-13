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
    "username": "deven367",
    "featured_project": "unhoard",
    "recent_limit": 3,
    "releases_limit": 5,
    "writing_limit": 5,
    "exclude": ["deven367", "dotfiles"],
    "exclude_prefixes": ["learning-"],
    "feeds": [
        {"label": "blog", "url": "https://deven367.github.io/blog.xml"},
        {"label": "til", "url": "https://deven367.github.io/til.xml"},
    ],
    "descriptions": {},
}

TEMPLATE = """# Handwritten introduction

<!-- featured_release starts -->
old link
<!-- featured_release ends -->

<!-- recent_projects starts -->
old projects
<!-- recent_projects ends -->

<details>
<summary>Recent releases</summary>

<!-- recent_releases starts -->
old releases
<!-- recent_releases ends -->

</details>

## Writing

<!-- recent_writing starts -->
old writing
<!-- recent_writing ends -->

Keep this paragraph and [link](https://example.com) untouched.

<!-- updated_at starts -->
old date
<!-- updated_at ends -->
"""

NOW = datetime(2026, 12, 3, tzinfo=timezone.utc)


def repo(name="unhoard", **changes):
    result = {
        "name": name,
        "owner": {"login": "deven367"},
        "isPrivate": False,
        "isFork": False,
        "isArchived": False,
        "description": "A useful project.",
        "homepageUrl": None,
        "pushedAt": "2026-12-03T02:00:00Z",
        "primaryLanguage": {"name": "Python"},
        "latestRelease": None,
    }
    result.update(changes)
    return result


def release(tag="v0.2.0", published="2026-12-03T02:59:41Z", *, draft=False, prerelease=False):
    return {
        "tagName": tag,
        "publishedAt": published,
        "isDraft": draft,
        "isPrerelease": prerelease,
    }


def writing_entry(title="Autograder", url="https://deven367.github.io/posts/autograder.html",
                  label="blog", published=datetime(2025, 10, 1, tzinfo=timezone.utc)):
    return {"title": title, "url": url, "label": label, "published_at": published}


class UpdateReadmeTests(unittest.TestCase):
    def test_graphql_pagination_and_defensive_filtering(self):
        page_one = {
            "user": {
                "repositories": {
                    "pageInfo": {"hasNextPage": True, "endCursor": "cursor-1"},
                    "nodes": [
                        repo("private-one", isPrivate=True),
                        repo("forked-one", isFork=True),
                        repo("archived-one", isArchived=True),
                        repo("foreign-one", owner={"login": "someone-else"}),
                        repo("no-push", pushedAt=None),
                        repo("older", pushedAt="2026-01-01T00:00:00Z"),
                    ],
                }
            }
        }
        page_two = {
            "user": {
                "repositories": {
                    "pageInfo": {"hasNextPage": False, "endCursor": None},
                    "nodes": [repo("unhoard", pushedAt="2026-12-03T02:00:00Z")],
                }
            }
        }
        with patch.object(updater, "fetch_graphql", side_effect=[page_one, page_two]) as fetch:
            result = updater.public_projects(CONFIG)
        self.assertEqual([item["name"] for item in result], ["unhoard", "older"])
        self.assertIsNone(fetch.call_args_list[0].args[1]["cursor"])
        self.assertEqual(fetch.call_args_list[1].args[1]["cursor"], "cursor-1")

    def test_deduplicates_featured_excludes_prefixes_and_shows_demo_and_release(self):
        projects = [
            repo("unhoard", pushedAt="2026-12-03T05:00:00Z", latestRelease=release("v0.2.0")),
            repo("dotfiles", pushedAt="2026-12-03T04:00:00Z"),
            repo("learning-rust", pushedAt="2026-12-03T03:00:00Z"),
            repo(
                "article-to-kindle",
                pushedAt="2026-12-03T02:00:00Z",
                description="Convert articles to EPUB.",
                latestRelease=release("v0.1.0", "2026-08-15T20:53:27Z"),
            ),
            repo(
                "splitter",
                pushedAt="2026-12-01T18:00:00Z",
                description=None,
                homepageUrl="https://deven367.github.io/splitter/",
                primaryLanguage={"name": "JavaScript"},
            ),
            repo(
                "yt-video-annotator",
                pushedAt="2026-11-23T14:00:00Z",
                description="Annotate videos.",
            ),
            repo("older-extra", pushedAt="2026-10-01T00:00:00Z"),
        ]
        result = updater.build_readme(TEMPLATE, CONFIG, projects, [writing_entry()], NOW)

        # Featured link has latest release
        self.assertIn(
            "> **[unhoard](https://github.com/deven367/unhoard)** · "
            "[Latest release v0.2.0](https://github.com/deven367/unhoard/releases/tag/v0.2.0)",
            result,
        )
        # Recently updated excludes unhoard, dotfiles, learning-rust, and respects recent_limit=3
        recent_block = result.split("<!-- recent_projects starts -->")[1].split("<!-- recent_projects ends -->")[0]
        self.assertNotIn("unhoard", recent_block)
        self.assertNotIn("dotfiles", recent_block)
        self.assertNotIn("learning-rust", recent_block)
        self.assertNotIn("older-extra", recent_block)
        self.assertIn(
            "- **[article-to-kindle](https://github.com/deven367/article-to-kindle)** — Convert articles to EPUB.<br>\n"
            "  <sub>[v0.1.0](https://github.com/deven367/article-to-kindle/releases/tag/v0.1.0) · Updated Dec 3, 2026</sub>",
            recent_block,
        )
        self.assertIn("[Demo](https://deven367.github.io/splitter/)", recent_block)
        self.assertIn("JavaScript project.", recent_block)
        self.assertIn("<sub>Updated Nov 23, 2026</sub>", recent_block)

        # Recent releases includes featured project unhoard AND article-to-kindle in release date order
        releases_block = result.split("<!-- recent_releases starts -->")[1].split("<!-- recent_releases ends -->")[0]
        self.assertLess(releases_block.index("unhoard"), releases_block.index("article-to-kindle"))
        self.assertIn("<strong>v0.2.0</strong>", releases_block)

        # Handwritten content preserved
        self.assertIn("Keep this paragraph and [link](https://example.com) untouched.", result)

    def test_featured_description_uses_config_and_falls_back_to_repository(self):
        config = copy.deepcopy(CONFIG)
        config["descriptions"]["unhoard"] = "A daily reading deck."
        result = updater.build_readme(TEMPLATE, config, [repo()], [], NOW)
        self.assertIn("> **[unhoard](https://github.com/deven367/unhoard)**\n>\n> A daily reading deck.", result)
        self.assertIn("No recent public projects to show.", result)
        result = updater.build_readme(result, CONFIG, [repo(description="Read <later>")], [], NOW)
        self.assertIn("> Read &lt;later&gt;", result)
        self.assertNotIn("A daily reading deck.", result)

    def test_featured_in_exclude_still_validates_cleanly(self):
        config = copy.deepcopy(CONFIG)
        config["exclude"].append("unhoard")
        projects = [repo("unhoard", latestRelease=release("v0.2.0")), repo("splitter")]
        result = updater.build_readme(TEMPLATE, config, projects, [], NOW)
        self.assertIn("Latest release v0.2.0", result)

    def test_draft_and_prerelease_are_ignored(self):
        projects = [
            repo("unhoard", latestRelease=release("v1.0.0-rc1", prerelease=True)),
            repo("splitter", latestRelease=release("v0.1.0", draft=True)),
        ]
        result = updater.build_readme(TEMPLATE, CONFIG, projects, [], NOW)
        self.assertNotIn("Latest release", result)
        self.assertIn("<p>No recent releases yet.</p>", result)

    def test_same_data_does_not_change_footer_or_create_daily_noise(self):
        projects = [repo("unhoard"), repo("splitter")]
        writing = [writing_entry()]
        initial = updater.build_readme(TEMPLATE, CONFIG, projects, writing, NOW)
        later = datetime(2026, 12, 10, tzinfo=timezone.utc)
        self.assertEqual(updater.build_readme(initial, CONFIG, projects, writing, later), initial)

    def test_rss_and_atom_parsing_skips_untitled_and_unsafe_urls_and_sorts_chronologically(self):
        rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel>
          <item>
            <title>Autograder</title>
            <link>https://deven367.github.io/posts/autograder.html</link>
            <pubDate>Wed, 01 Oct 2025 00:00:00 GMT</pubDate>
          </item>
          <item>
            <title></title>
            <link>https://deven367.github.io/posts/untitled.html</link>
            <pubDate>Tue, 15 Jun 2021 00:00:00 GMT</pubDate>
          </item>
          <item>
            <title>Bad Scheme</title>
            <link>javascript:alert(1)</link>
            <pubDate>Tue, 15 Jun 2026 00:00:00 GMT</pubDate>
          </item>
        </channel></rss>"""
        atom_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry>
            <title>Locked SQLite DB</title>
            <link href="https://deven367.github.io/TIL/sqlite-locked-db.html" rel="alternate"/>
            <published>2024-11-01T00:00:00Z</published>
          </entry>
          <entry>
            <title>nohup and &amp;</title>
            <link href="https://deven367.github.io/TIL/nohup.html"/>
            <updated>2024-03-20T00:00:00Z</updated>
          </entry>
        </feed>"""
        with patch.object(updater, "fetch_text", side_effect=[rss_xml, atom_xml]):
            entries = updater.recent_writing(CONFIG)
        self.assertEqual([e["title"] for e in entries], ["Autograder", "Locked SQLite DB", "nohup and &"])
        self.assertEqual([e["label"] for e in entries], ["blog", "til", "til"])

    def test_untrusted_metadata_cannot_inject_list_items_or_html(self):
        projects = [
            repo("unhoard", latestRelease=release("release/1[beta]")),
            repo(
                "splitter",
                description="<img src=x> | [click](evil)\n- **bold** & `code`",
                homepageUrl="javascript:alert(1)",
            ),
        ]
        writing = [
            writing_entry(
                title='<script>alert("x")</script> & notes',
                url="https://deven367.github.io/posts/a (test).html",
            )
        ]
        result = updater.build_readme(TEMPLATE, CONFIG, projects, writing, NOW)
        row = next(line for line in result.splitlines() if "[splitter]" in line)
        self.assertIn("- &#42;&#42;bold&#42;&#42;", row)
        self.assertNotIn("<img", row)
        self.assertNotIn("[click]", row)
        self.assertNotIn("javascript:", result)
        self.assertIn("&#124;", row)
        self.assertIn("/releases/tag/release%2F1%5Bbeta%5D", result)
        self.assertNotIn("<script>", result)
        self.assertIn("&lt;script&gt;", result)

    def test_dates_are_normalized_to_utc(self):
        self.assertEqual(updater.format_date("2026-12-02T23:30:00-05:00"), "Dec 3, 2026")

    def test_missing_duplicate_and_reversed_markers_fail(self):
        for name in ("featured_release", "recent_projects", "recent_releases", "recent_writing", "updated_at"):
            start, end = f"<!-- {name} starts -->", f"<!-- {name} ends -->"
            broken = [
                TEMPLATE.replace(end, ""),
                TEMPLATE + start,
                TEMPLATE.replace(start, "TEMP").replace(end, start).replace("TEMP", end),
            ]
            for readme in broken:
                with self.subTest(name=name), self.assertRaises(ValueError):
                    updater.build_readme(readme, CONFIG, [repo()], [], NOW)

    def test_config_validation_rejects_invalid_values(self):
        bad_limit = copy.deepcopy(CONFIG)
        bad_limit["recent_limit"] = True
        with self.assertRaises(ValueError):
            updater.validate_config(bad_limit)

        bad_feed = copy.deepcopy(CONFIG)
        bad_feed["feeds"] = [{"label": "blog", "url": "file:///etc/passwd"}]
        with self.assertRaises(ValueError):
            updater.validate_config(bad_feed)

    def test_graphql_error_and_missing_token_raise(self):
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(RuntimeError):
                updater.fetch_graphql("query {}", {})
        http_err = HTTPError("https://api.github.com/graphql", 500, "err", {}, io.BytesIO())
        with patch.dict("os.environ", {"GITHUB_TOKEN": "tok"}), patch.object(updater, "urlopen", side_effect=http_err):
            with self.assertRaises(RuntimeError):
                updater.fetch_graphql("query {}", {})

    def test_failed_refresh_leaves_existing_readme_intact(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            readme = root / "README.md"
            readme.write_text(TEMPLATE)
            (root / "profile.json").write_text(json.dumps(CONFIG))
            with patch.object(updater, "ROOT", root), patch.object(updater, "public_projects", return_value=[repo()]):
                with patch.object(updater, "recent_writing", side_effect=RuntimeError("feed offline")):
                    with self.assertRaises(RuntimeError):
                        updater.main()
                self.assertEqual(readme.read_text(), TEMPLATE)

    def test_malformed_urls_special_tags_and_feed_dedup(self):
        self.assertIsNone(updater.safe_url("https://[x/"))
        self.assertIsNone(updater.safe_url("https://x.com)evil"))
        self.assertIsNone(updater.safe_url("https://user:pass@example.com/"))
        self.assertEqual(updater.safe_url("https://example.com:8443/a path"), "https://example.com:8443/a%20path")

        projects = [
            repo("unhoard"),
            repo(
                "splitter",
                homepageUrl="https://[x/",
                latestRelease=release("rel_1|a&b[c]"),
            ),
        ]
        result = updater.build_readme(TEMPLATE, CONFIG, projects, [], NOW)
        self.assertNotIn("[Demo]", result)
        self.assertIn(
            "[rel&#95;1&#124;a&amp;b&#91;c&#93;](https://github.com/deven367/splitter/releases/tag/rel_1%7Ca%26b%5Bc%5D)",
            result,
        )

        dup_rss = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/"><channel>
          <item>
            <title>Shared Post</title>
            <link>https://deven367.github.io/posts/shared.html</link>
            <dc:date>2025-10-01T00:00:00Z</dc:date>
          </item>
          <item>
            <title>Malformed URL</title>
            <link>https://[x/</link>
            <pubDate>Wed, 01 Oct 2025 00:00:00 GMT</pubDate>
          </item>
        </channel></rss>"""
        with patch.object(updater, "fetch_text", side_effect=[dup_rss, dup_rss]):
            entries = updater.recent_writing(CONFIG)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["title"], "Shared Post")


if __name__ == "__main__":
    unittest.main()
