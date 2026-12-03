# Maintaining the profile

The profile uses the Workbench layout, inspired by [Simon Willison's self-updating README](https://simonwillison.net/2020/Jul/10/self-updating-profile-readme/).

Edit the introduction, featured project copy, selected links, and background directly in `README.md`. To feature a different project, also change `featured_project` in `profile.json`. Keep the HTML comment markers: the updater replaces only the content between them.

`profile.json` controls the account, featured repository, recent-project count, excluded repositories, and optional descriptions. Recent movement includes the four most recently pushed public repositories by default. Forks, archived repositories, repositories without push dates, and the profile repository are excluded. Descriptions fall back to GitHub metadata when there is no override. Push dates indicate repository activity, not necessarily commits authored by Deven.

## Refresh locally

Requires Python 3.12 or newer, with no third-party packages:

```sh
python3 scripts/update_readme.py
python3 -m unittest discover -s tests -v
```

Set `GITHUB_TOKEN` in your environment for higher API limits; it is optional for a local refresh. The updater uses the public user-repository endpoint, paginates all results, and fetches the featured project's latest stable release. If that project has no release, its project link is still shown. Failed requests or invalid markers fail the update before the README is written.

The footer date changes only when the generated content changes, so rerunning against the same data produces no commit. Dates are in UTC.

## Automatic updates

The `Update profile README` workflow runs every six hours, on relevant pushes, and on demand through Actions → Update profile README → Run workflow. Pull requests and branch pushes run the offline tests; only default-branch runs can commit README changes. No personal access token or additional secrets are needed: GitHub supplies `GITHUB_TOKEN`, and the update job requests `contents: write`.

The schedule becomes active once the workflow is on the default branch. GitHub may delay scheduled runs or disable schedules after prolonged repository inactivity; use the manual trigger to refresh as needed. If branch rules disallow bot pushes, the commit step will fail visibly and those rules will need to allow the updater.
