# Maintaining the profile

The profile uses a single-column layout inspired by [Simon Willison's self-updating README](https://simonwillison.net/2020/Jul/10/self-updating-profile-readme/).

Edit the introduction, links, **More projects**, **Master's research**, and **More about me** directly in `README.md`. Keep the HTML comment markers in place. The updater replaces only the content between them.

`profile.json` controls the account, featured repository, section limits (`recent_limit`, `releases_limit`, `writing_limit`), excluded repositories and prefixes (`exclude`, `exclude_prefixes`), RSS/Atom feeds (`feeds`), and optional descriptions.

- **Projects** highlights `featured_project` and its latest stable release. Set the project's description in `profile.json` under `descriptions` to override the GitHub description for either the featured or recently updated list.
- **Recently updated** shows recently pushed public repositories, skipping the featured project, forks, archived repos, repos without push dates, and excluded names and prefixes. Each entry shows the update date and links to the demo and stable release when available.
- **Recent releases** lists the latest stable releases across all non-excluded public repositories (including the featured project).
- **Writing** merges and sorts entries from the configured RSS/Atom feeds (`blog.xml` and `til.xml` on `deven367.github.io`), skipping untitled entries.

## Refresh locally

Requires Python 3.12 or newer, with no third-party packages:

```sh
GITHUB_TOKEN="$(gh auth token)" python3 scripts/update_readme.py
python3 -m unittest discover -s tests -v
```

The updater queries GitHub's GraphQL API (`user(login: ...)`) with `GITHUB_TOKEN` to fetch public repositories, homepages, and latest stable releases in a single paginated query, then fetches each configured RSS/Atom feed. Failed requests or invalid markers abort before writing `README.md`.

The footer date changes only when generated content changes, so rerunning against the same data produces no commit. Dates are in UTC.

## Automatic updates

The `Update profile README` workflow runs every six hours, on relevant pushes, and on demand through Actions → Update profile README → Run workflow. Pull requests and branch pushes run the offline tests; only default-branch runs can commit README changes. No personal access token or additional secrets are needed: GitHub supplies `GITHUB_TOKEN`, and the update job requests `contents: write`.

GitHub may delay scheduled runs or disable schedules after 60 days of repository inactivity; use the manual trigger to refresh as needed.
