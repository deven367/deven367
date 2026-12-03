"""Refresh marked README sections using public GitHub data; no dependencies."""

import html
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]


def fetch_json(path, *, allow_missing=False):
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "github-profile-readme",
    }
    if token := os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    request = Request(f"https://api.github.com{path}", headers=headers)
    try:
        with urlopen(request, timeout=30) as response:
            return json.load(response)
    except HTTPError as error:
        if allow_missing and error.code == 404:
            return None
        raise RuntimeError(f"GitHub API returned HTTP {error.code} for {path}") from error


def public_projects(config):
    """Paginate the public user endpoint, even when a token can read private repos."""
    projects = []
    username = config["username"]
    page = 1
    while True:
        query = urlencode({"per_page": 100, "page": page, "sort": "pushed"})
        batch = fetch_json(f"/users/{quote(username, safe='')}/repos?{query}")
        projects.extend(
            repo for repo in batch
            if not repo["private"] and not repo["fork"] and not repo["archived"]
            and repo["owner"]["login"].casefold() == username.casefold()
            and repo["name"] not in config["exclude"]
            and repo.get("pushed_at")
        )
        if len(batch) < 100:
            break
        page += 1
    return sorted(projects, key=lambda repo: (repo["pushed_at"], repo["name"]), reverse=True)


def text(value):
    """Keep API-supplied text literal inside Markdown links and table cells."""
    value = " ".join(value.split())
    return html.escape(value, quote=False).translate(str.maketrans({
        "|": "&#124;", "[": "&#91;", "]": "&#93;", "*": "&#42;",
        "_": "&#95;", "`": "&#96;", "\\": "&#92;", "~": "&#126;",
    }))


def date(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc).strftime("%d %b %Y")


def replace_section(readme, name, content):
    start, end = f"<!-- {name} starts -->", f"<!-- {name} ends -->"
    if readme.count(start) != 1 or readme.count(end) != 1:
        raise ValueError(f"Expected exactly one pair of {name} markers")
    before, remaining = readme.split(start)
    if end in before:
        raise ValueError(f"Reversed {name} markers")
    _, after = remaining.split(end)
    return f"{before}{start}\n{content.strip()}\n{end}{after}"


def build_readme(readme, config, projects, release, now):
    username, featured = config["username"], config["featured_project"]
    project_url = f"https://github.com/{username}/{featured}"
    featured_link = f"[Explore the project →]({project_url})"
    if release:
        # Derive GitHub URLs ourselves; titles and descriptions remain plain text.
        tag = quote(release["tag_name"], safe="")
        featured_link += f" · [Latest release: {text(release['tag_name'])}]({project_url}/releases/tag/{tag})"

    rows = ["| Last push (UTC) | Project | What it's for |", "| :--- | :--- | :--- |"]
    for repo in projects[: config["recent_limit"]]:
        name = repo["name"]
        description = config["descriptions"].get(name) or repo.get("description")
        if not description:
            description = f"{repo['language']} project." if repo.get("language") else "Project on GitHub."
        url = f"https://github.com/{username}/{name}"
        rows.append(f"| {date(repo['pushed_at'])} | [{text(name)}]({url}) | {text(description)} |")
    recent = "\n".join(rows) if projects else "No recent public projects to show."

    updated = replace_section(readme, "featured_release", featured_link)
    updated = replace_section(updated, "recent_projects", recent)
    # Validate this marker even when there is no new activity.
    replace_section(updated, "updated_at", "")
    if updated == readme:
        return readme
    stamp = now.astimezone(timezone.utc).strftime("%d %b %Y")
    return replace_section(updated, "updated_at", (
        f"<sub>Updated {stamp} · Recent movement shows the latest pushes to public projects. "
        "Dates in UTC.</sub>"
    ))


def main():
    config = json.loads((ROOT / "profile.json").read_text())
    if not isinstance(config["recent_limit"], int) or not 1 <= config["recent_limit"] <= 10:
        raise ValueError("recent_limit must be between 1 and 10")
    projects = public_projects(config)
    if config["featured_project"] not in {repo["name"] for repo in projects}:
        raise ValueError("The featured project must be an eligible public repository")
    release = fetch_json(
        f"/repos/{quote(config['username'], safe='')}/{quote(config['featured_project'], safe='')}/releases/latest",
        allow_missing=True,
    )
    path = ROOT / "README.md"
    readme = path.read_text()
    updated = build_readme(readme, config, projects, release, datetime.now(timezone.utc))
    # All requests and marker validation finish before touching the README.
    if updated != readme:
        path.write_text(updated)
        print("Updated README.md")
    else:
        print("README.md is already up to date")


if __name__ == "__main__":
    main()
