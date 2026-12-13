"""Refresh marked README sections using GitHub GraphQL and RSS feeds; no dependencies."""

import html
import json
import os
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit, urlunsplit
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]

GRAPHQL_QUERY = """
query($login: String!, $cursor: String) {
  user(login: $login) {
    repositories(
      first: 100,
      after: $cursor,
      privacy: PUBLIC,
      isFork: false,
      ownerAffiliations: OWNER,
      orderBy: {field: PUSHED_AT, direction: DESC}
    ) {
      pageInfo { hasNextPage endCursor }
      nodes {
        name
        owner { login }
        isPrivate
        isFork
        isArchived
        description
        homepageUrl
        pushedAt
        primaryLanguage { name }
        latestRelease {
          tagName
          publishedAt
          isDraft
          isPrerelease
        }
      }
    }
  }
}
""".strip()


def validate_config(config):
    for key in ("username", "featured_project"):
        if not isinstance(config.get(key), str) or not config[key].strip():
            raise ValueError(f"{key} must be a non-empty string")
    for key in ("recent_limit", "releases_limit", "writing_limit"):
        value = config.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 10:
            raise ValueError(f"{key} must be an integer between 1 and 10")
    for key in ("exclude", "exclude_prefixes"):
        items = config.get(key, [])
        if not isinstance(items, list) or not all(isinstance(item, str) for item in items):
            raise ValueError(f"{key} must be a list of strings")
    descriptions = config.get("descriptions", {})
    if not isinstance(descriptions, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in descriptions.items()
    ):
        raise ValueError("descriptions must be a mapping of strings")
    feeds = config.get("feeds", [])
    if not isinstance(feeds, list):
        raise ValueError("feeds must be a list")
    for feed in feeds:
        if not isinstance(feed, dict):
            raise ValueError("Each feed entry must be an object")
        label = feed.get("label")
        url = feed.get("url")
        if not isinstance(label, str) or not label.strip():
            raise ValueError("Each feed must have a non-empty label")
        if not isinstance(url, str) or not safe_url(url):
            raise ValueError(f"Invalid feed URL: {url!r}")


def fetch_graphql(query, variables):
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        raise RuntimeError(
            "GITHUB_TOKEN is required to query GitHub GraphQL "
            "(try: GITHUB_TOKEN=$(gh auth token) python3 scripts/update_readme.py)"
        )
    body = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    request = Request(
        "https://api.github.com/graphql",
        data=body,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "github-profile-readme",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=30) as response:
            payload = json.load(response)
    except HTTPError as error:
        raise RuntimeError(f"GitHub GraphQL API returned HTTP {error.code}") from error
    if payload.get("errors"):
        messages = "; ".join(str(err.get("message", err)) for err in payload["errors"])
        raise RuntimeError(f"GitHub GraphQL API error: {messages}")
    return payload.get("data") or {}


def fetch_text(url):
    clean = safe_url(url)
    if not clean:
        raise ValueError(f"Unsupported URL: {url!r}")
    request = Request(clean, headers={"User-Agent": "github-profile-readme"})
    try:
        with urlopen(request, timeout=30) as response:
            return response.read().decode("utf-8", errors="replace")
    except HTTPError as error:
        raise RuntimeError(f"Feed {clean} returned HTTP {error.code}") from error


def public_projects(config):
    """Fetch all public, non-fork, non-archived repositories owned by the user via GraphQL."""
    username = config["username"]
    projects = []
    cursor = None
    while True:
        data = fetch_graphql(GRAPHQL_QUERY, {"login": username, "cursor": cursor})
        user = data.get("user")
        if not user or "repositories" not in user:
            raise RuntimeError(f"GitHub user {username!r} was not found")
        repos = user["repositories"]
        for node in repos.get("nodes") or []:
            if not node:
                continue
            owner = (node.get("owner") or {}).get("login", "")
            if (
                node.get("isPrivate")
                or node.get("isFork")
                or node.get("isArchived")
                or owner.casefold() != username.casefold()
                or not node.get("pushedAt")
            ):
                continue
            projects.append(node)
        page_info = repos.get("pageInfo") or {}
        if not page_info.get("hasNextPage") or not page_info.get("endCursor"):
            break
        cursor = page_info["endCursor"]
    return sorted(projects, key=lambda repo: (repo["pushedAt"], repo["name"]), reverse=True)


def parse_timestamp(value):
    if not value or not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        try:
            dt = parsedate_to_datetime(raw)
        except (TypeError, ValueError):
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _local_name(tag):
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _child_text(element, name):
    for child in element:
        if _local_name(child.tag) == name and child.text:
            return child.text.strip()
    return ""


def _atom_link(entry):
    fallback = ""
    for child in entry:
        if _local_name(child.tag) == "link":
            href = (child.attrib.get("href") or "").strip()
            rel = (child.attrib.get("rel") or "alternate").strip()
            if href and rel == "alternate":
                return href
            if href and not fallback:
                fallback = href
    return fallback


def parse_feed(xml_text, label):
    """Parse RSS 2.0 or Atom XML into normalized writing entries."""
    root = ET.fromstring(xml_text)
    entries = []
    for elem in root.iter():
        tag = _local_name(elem.tag)
        if tag == "item":
            title = " ".join(_child_text(elem, "title").split())
            link = safe_url(_child_text(elem, "link"))
            published = parse_timestamp(_child_text(elem, "pubDate") or _child_text(elem, "date"))
        elif tag == "entry":
            title = " ".join(_child_text(elem, "title").split())
            link = safe_url(_atom_link(elem))
            published = parse_timestamp(
                _child_text(elem, "published") or _child_text(elem, "updated")
            )
        else:
            continue
        if not title or not link or not published:
            continue
        entries.append({
            "title": title,
            "url": link,
            "label": label,
            "published_at": published,
        })
    return entries


def recent_writing(config):
    items = []
    seen_urls = set()
    for feed in config.get("feeds", []):
        xml_text = fetch_text(feed["url"])
        for entry in parse_feed(xml_text, feed["label"]):
            if entry["url"] in seen_urls:
                continue
            seen_urls.add(entry["url"])
            items.append(entry)
    return sorted(items, key=lambda item: (item["published_at"], item["title"]), reverse=True)


def safe_url(value):
    """Allow only clean http(s) URLs and percent-encode characters unsafe in Markdown/HTML."""
    if not value or not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw or any(ord(ch) < 32 for ch in raw):
        return None
    try:
        parsed = urlsplit(raw)
        port = parsed.port
    except ValueError:
        return None
    host = parsed.hostname
    if (
        parsed.scheme not in ("http", "https")
        or not host
        or parsed.username is not None
        or parsed.password is not None
        or not all(ch.isalnum() or ch in ".-:" for ch in host)
    ):
        return None
    netloc = f"[{host}]" if ":" in host else host
    if port is not None:
        netloc = f"{netloc}:{port}"
    path = quote(parsed.path, safe="/:@!$&'*+,;=-._~%")
    query = quote(parsed.query, safe="=&/:@!$'*,;+-._~%?")
    fragment = quote(parsed.fragment, safe="/:@!$&'*+,;=-._~%")
    return urlunsplit((parsed.scheme, netloc, path, query, fragment))


def md_text(value):
    """Keep API-supplied text literal inside Markdown links and descriptions."""
    value = " ".join(value.split())
    return html.escape(value, quote=False).translate(str.maketrans({
        "|": "&#124;", "[": "&#91;", "]": "&#93;", "*": "&#42;",
        "_": "&#95;", "`": "&#96;", "\\": "&#92;", "~": "&#126;",
    }))


def html_text(value):
    return html.escape(" ".join(value.split()), quote=False)


def html_attr(value):
    return html.escape(value, quote=True)


def format_date(value):
    dt = value if isinstance(value, datetime) else parse_timestamp(value)
    if dt is None:
        raise ValueError(f"Unparseable date: {value!r}")
    dt = dt.astimezone(timezone.utc)
    return f"{dt.strftime('%b')} {dt.day}, {dt.year}"


def is_excluded(name, config):
    if name in config.get("exclude", []):
        return True
    return any(name.startswith(prefix) for prefix in config.get("exclude_prefixes", []))


def valid_release(repo):
    release = repo.get("latestRelease")
    if not isinstance(release, dict):
        return None
    if release.get("isDraft") or release.get("isPrerelease"):
        return None
    tag = (release.get("tagName") or "").strip()
    published = parse_timestamp(release.get("publishedAt"))
    if not tag or not published:
        return None
    return {"tagName": tag, "publishedAt": published}


def replace_section(readme, name, content):
    start, end = f"<!-- {name} starts -->", f"<!-- {name} ends -->"
    if readme.count(start) != 1 or readme.count(end) != 1:
        raise ValueError(f"Expected exactly one pair of {name} markers")
    before, remaining = readme.split(start)
    if end in before:
        raise ValueError(f"Reversed {name} markers")
    _, after = remaining.split(end)
    return f"{before}{start}\n{content.strip()}\n{end}{after}"


def build_readme(readme, config, projects, writing, now):
    username = config["username"]
    featured_name = config["featured_project"]
    featured_repo = next((repo for repo in projects if repo["name"] == featured_name), None)
    if featured_repo is None:
        raise ValueError("The featured project must be an eligible public repository")

    # 1. Featured project
    descriptions = config.get("descriptions", {})
    featured_url = f"https://github.com/{quote(username, safe='')}/{quote(featured_name, safe='')}"
    featured = f"> **[{md_text(featured_name)}]({featured_url})**"
    featured_rel = valid_release(featured_repo)
    if featured_rel:
        tag = quote(featured_rel["tagName"], safe="")
        featured += (
            f" · [Latest release {md_text(featured_rel['tagName'])}]"
            f"({featured_url}/releases/tag/{tag})"
        )
    description = descriptions.get(featured_name) or featured_repo.get("description")
    if description:
        featured += f"\n>\n> {md_text(description)}"

    # 2. Recently updated projects
    recent_repos = [
        repo for repo in projects
        if repo["name"] != featured_name and not is_excluded(repo["name"], config)
    ][: config["recent_limit"]]

    project_lines = []
    for repo in recent_repos:
        name = repo["name"]
        repo_url = f"https://github.com/{quote(username, safe='')}/{quote(name, safe='')}"
        metadata = []
        homepage = safe_url(repo.get("homepageUrl"))
        if homepage and homepage.rstrip("/").casefold() != repo_url.rstrip("/").casefold():
            metadata.append(f"[Demo]({homepage})")
        rel = valid_release(repo)
        if rel:
            tag = quote(rel["tagName"], safe="")
            release_url = f"{repo_url}/releases/tag/{tag}"
            metadata.append(f"[{md_text(rel['tagName'])}]({release_url})")
        metadata.append(f"Updated {format_date(repo['pushedAt'])}")

        description = descriptions.get(name) or repo.get("description")
        if not description:
            lang = (repo.get("primaryLanguage") or {}).get("name")
            description = f"{lang} project." if lang else "Project on GitHub."
        project_lines.append(
            f"- **[{md_text(name)}]({repo_url})** — {md_text(description)}<br>\n"
            f"  <sub>{' · '.join(metadata)}</sub>"
        )
    recent_projects = "\n".join(project_lines) or "No recent public projects to show."

    # 3. Recent releases across all non-excluded public repos (including featured)
    releases = []
    for repo in projects:
        if is_excluded(repo["name"], config):
            continue
        rel = valid_release(repo)
        if rel:
            releases.append((rel["publishedAt"], repo["name"], rel["tagName"]))
    releases.sort(key=lambda item: (item[0], item[1]), reverse=True)
    releases = releases[: config["releases_limit"]]

    if releases:
        release_lines = ["<ul>"]
        for published_at, name, tag_name in releases:
            url = (
                f"https://github.com/{quote(username, safe='')}/"
                f"{quote(name, safe='')}/releases/tag/{quote(tag_name, safe='')}"
            )
            release_lines.append(
                f'<li><a href="{html_attr(url)}">{html_text(name)} '
                f"<strong>{html_text(tag_name)}</strong></a> — {format_date(published_at)}</li>"
            )
        release_lines.append("</ul>")
        releases_html = "\n".join(release_lines)
    else:
        releases_html = "<p>No recent releases yet.</p>"

    # 4. Recent blog posts & TILs
    selected_writing = writing[: config["writing_limit"]]
    if selected_writing:
        writing_lines = ["<ul>"]
        for entry in selected_writing:
            writing_lines.append(
                f'<li><a href="{html_attr(entry["url"])}">{html_text(entry["title"])}</a> '
                f'<sub>· {html_text(entry["label"])} · {format_date(entry["published_at"])}</sub></li>'
            )
        writing_lines.append("</ul>")
        writing_html = "\n".join(writing_lines)
    else:
        writing_html = "<p>No recent posts yet.</p>"

    updated = replace_section(readme, "featured_release", featured)
    updated = replace_section(updated, "recent_projects", recent_projects)
    updated = replace_section(updated, "recent_releases", releases_html)
    updated = replace_section(updated, "recent_writing", writing_html)
    # Validate updated_at markers even when there is no new activity.
    replace_section(updated, "updated_at", "")
    if updated == readme:
        return readme
    return replace_section(
        updated,
        "updated_at",
        f"<sub>Updated {format_date(now)} · Auto-refreshed from GitHub and deven367.github.io. Dates in UTC.</sub>",
    )


def main():
    config = json.loads((ROOT / "profile.json").read_text())
    validate_config(config)
    projects = public_projects(config)
    writing = recent_writing(config)
    path = ROOT / "README.md"
    readme = path.read_text()
    updated = build_readme(readme, config, projects, writing, datetime.now(timezone.utc))
    # All requests and marker validation finish before touching the README.
    if updated != readme:
        path.write_text(updated)
        print("Updated README.md")
    else:
        print("README.md is already up to date")


if __name__ == "__main__":
    main()
