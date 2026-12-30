# Using FixLog

**New here? [Start your own log](README.md#start-your-own-log) with one file in a new repository.** This guide has the settings, the commands and the exact rules.

## Change a setting

The settings stand under `with:` in your log's `.github/workflows/fixlog.yml`. All of them are optional, so add only the ones you need, with your own values, and commit. If none is left, delete the `with:` line too, because GitHub refuses an empty one. With every setting, this part of the file looks like this:

```yaml
    with:
      repositories: your-login/*, another-owner/project
      bug_labels: bug
      months: 12
      issue_titles: true
      layout: list
      since: 2026-01-31
      user: your-login
```

| Setting | What to type | If you leave it out |
|---|---|---|
| `repositories` | `your-login/*` for all public repositories of an account, or `owner/name` for one. Separate several with commas. It can be someone else's project that you contribute to. | All public repositories of the account that owns the log |
| `bug_labels` | The issue labels that mark a bug, separated by commas. Put quotes around the line if a label holds a colon: `"bug, type: bug"` | `bug` |
| `months` | How many calendar months the README lists, such as `12`. The current month counts as one. | All of them |
| `issue_titles` | `true` to show the title that an issue has on GitHub, for each fix that FixLog found by itself. A title you typed stays. | `Public issue #42` and the like |
| `layout` | `list` to give each fix three short lines instead of a table row: its project and date, its title, and its links | `table` |
| `since` | The first day to look for fixes, such as `2026-01-31` | No limit |
| `user` | The GitHub login of the person whose fixes are listed | The account that owns the log |

If GitHub says that a setting `is not defined in the referenced workflow`, your log runs an older FixLog. Copy the `uses:` line from the [README](README.md#start-your-own-log), which names a version with all of these settings.

If an organization owns the log's repository, set `user`, because FixLog lists one person's fixes. Without it, the run stops and says so.

`months` only shortens the README's list. Older entries stay in `data/records.json` and a sync still checks them on GitHub, so a higher number lists them again. The README's first sentence says since when it lists fixes and how many there are in all. The months count back from the last saved check, which FixLog renews at least once a month. They are months in UTC, so for an 8 PM run in New York on a month's last day, the next month has already begun.

With `issue_titles: true`, your README shows words that other people may have written. Whoever can edit an issue on GitHub can change its title, and the next sync brings the change to your README. To keep one title as you want it, [type your own](#curate-one-entry). If you link a fix by hand, give its entry a title too, because FixLog uses GitHub's title only for the fixes it found by itself. It also doesn't use a title that is longer than 240 characters or holds a character that Python can't print, as some emoji do. `fixlog review` lists the entries that still need a title.

With `layout: list`, a fix looks like this. If a bug has no finished fix yet, its state stands in place of the fix, such as `Proposed` or `Reverted`.

> **dijkstra-dashboard** · Dec 16, 2026<br>A\* could select a more expensive route at small coordinate scales<br>[Issue #6](https://github.com/jguida941/dijkstra-dashboard/issues/6) · [PR #16](https://github.com/jguida941/dijkstra-dashboard/pull/16) · [Regression test](https://github.com/jguida941/dijkstra-dashboard/blob/c9d1b4b1716781076e5abb51271a5fe4b579dd98/tests/core/test_astar_order.py#L27-L44)

The same settings can stand in `fixlog.json` instead, where `repositories` and `bug_labels` are lists, `months` is a number, and `issue_titles` is `true` or `false`: `"repositories": ["your-login/*"], "months": 12, "issue_titles": true`. If a setting stands in both files, the values have to be the same. Otherwise FixLog stops and names the setting.

## Use it from the command line

You only need this to link a test, add a fix by hand or look through suggestions. Install it with Python 3.10 or newer; it has no runtime dependencies. The command and the workflow in the [README](README.md#start-your-own-log) use the same fixed revision, so update both together.

```sh
python3 -m venv "$HOME/.venvs/fixlog"
. "$HOME/.venvs/fixlog/bin/activate"
python -m pip install 'git+https://github.com/jguida941/FixLog.git@bb4f5e3632eb0213910d922a8e0f17863b958127'
```

Run the commands in a clone of your log, after the first run on GitHub. The records hold the settings that the run used, so `fixlog sync` and `fixlog check` on your computer use the same ones. After you change the workflow file, push it, let GitHub run it and pull the result; until then the commands stop and say so. `fixlog add` and `fixlog exclude` keep your own entries in `fixlog.json` and create it if needed.

To start without GitHub Actions, run `fixlog init --user YOUR_LOGIN --repo 'YOUR_LOGIN/*'` in an empty folder. It writes a `fixlog.json` with the settings, and `fixlog sync` writes the records and README; repeat `--repo` for more sources.

## Add your own steps

To run something before or after FixLog, replace the `jobs:` part of the workflow file with a job of your own that calls the FixLog action. The action takes its settings from `fixlog.json` only:

```yaml
jobs:
  refresh:
    if: github.ref_name == github.event.repository.default_branch
    runs-on: ubuntu-24.04
    concurrency: fixlog-public-history
    steps:
      - uses: actions/checkout@d23441a48e516b6c34aea4fa41551a30e30af803 # v6.1.0
      - uses: jguida941/FixLog@bb4f5e3632eb0213910d922a8e0f17863b958127
        with:
          commit: true
```

With `commit: true`, the action commits and pushes `README.md` and `data/records.json` and nothing else. If one of your own steps has staged other files, they stay staged.

## How the log works

FixLog records a bug automatically if GitHub identifies exactly which public change closed it. Other possible links stay in review. The generated README shows direct links to qualifying fixes; expand the evidence section for notes and extra sources. After three recorded months, bars below the table count each record once at its latest qualifying UTC date. Edit `fixlog.json`, not the generated Markdown or observations.

An optional `since` date gives an inclusive UTC discovery date: issue creation, PR last update, or commit author date. GitHub search covers its index, not an exhaustive contribution ledger. Curated entries are refreshed regardless of age. A PR's update alone says nothing about whether it fixed a bug. In `fixlog.json`, write GitHub logins and repository names in lowercase. Attribution uses GitHub’s numeric account ID, not a mutable login, Git display name or email. If another account reuses the login, sync refuses to attach the previous history to it.

## What gets added automatically?

FixLog finds candidate pairs from same-repository closing hints such as `Fixes #42` and from a PR's `Refs #42` list. A message can contain several closing hints, including inside a sentence. A reference or any wording by itself is never credited.

FixLog distinguishes two kinds of automatically linked record:

- **GitHub-linked:** The issue is closed as completed and has an allowed bug label. The latest unambiguous GitHub closure event identifies the same repository and exact commit, and its time is within five seconds of the issue's own closing time. GitHub writes the two times separately, so they often differ by a second. The change must be attributable to your numeric GitHub account and still be on that repository's default branch. Someone else can close the issue or merge the PR.
- **Maintainer-linked:** When GitHub records no exact closing commit, a completed issue can have a linked PR supported by a public repository owner's on-branch report. The authored PR must still be on the same public non-fork repository's default branch. The issue timeline must name that exact PR and merge revision, and the same owner account must have submitted the PR, written the issue comment, and closed the issue. Someone else can have reported the issue. An exact statement such as ``Verified on `trunk` at [aaaaaaa](https://github.com/example/project/commit/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa) after [PR #51](https://github.com/example/project/pull/51).`` goes at the start of its own comment (an optional heading is fine). The check rejects reports from before the merge, after closure, or from a previous open/close cycle, and explicit partial coverage. Both issue and timeline reads must be closed, but this report is not a claim that their timestamps identify the same event. Competing reports for different PRs stay in review rather than picking one by timestamp. A report may link an unlabeled issue; that does not establish its type or independent verification.

The default bug label is `bug`. Set `bug_labels: "bug, type: bug"` in the workflow file or `"bug_labels": ["bug", "type: bug"]` in `fixlog.json` to change it. An empty list `[]` in `fixlog.json` disables automatic records. Label matching is case insensitive; a report attached to an issue labeled only outside the configured set remains in review. A change linked by hand as `--full` or `--partial`, or an exclusion, overrides automatic discovery. A title, a note or a `--reference` to another change keeps the automatic link and its count. FixLog cannot infer semantic reversals, so record a curated reversal or exclusion where you know about one.

GitHub can omit the closing commit for an otherwise genuine PR closure, or record the two closing times further apart. FixLog doesn't guess based on timing or a PR's wording. These cases stay out of the counts. `fixlog review` offers an `add` command with an empty title. Fill in the title using the public issue before running it. It records a reference by default; choose `--full` or `--partial` instead only after checking the relationship. The same limitation applies if a change or link isn't in GitHub's search results.

FixLog rechecks previously linked pairs even if a PR description changes. A reopen, a new close without matching evidence, or an implementation no longer on the default branch can remove an automatic record. Git history preserves earlier snapshots. A failed or visibly incomplete timeline read leaves the previous files intact instead of replacing them with a partial result.

### All repositories of an owner

`your-login/*` covers every public repository of that account or organization, also ones created later. Forks and private repositories are left out. FixLog asks GitHub once for the whole account and then reads only the repositories where it found a link between a change and an issue. This has three effects:

- **Direct commits:** FixLog starts from the closed issues with a bug label and looks up the commit that closed each one. `since` then means the day the issue was closed. A commit that closed nothing isn't offered by `fixlog review --all`.
- **A repository that becomes private or disappears** drops out, and so do its automatic records. If one of your own entries names it, FixLog stops instead and says so.
- **GitHub's search limit** allows 30 searches a minute. A repository listed by name takes at least three and `your-login/*` about four, so one `your-login/*` is faster than a list of ten names. When the limit is used up, FixLog says so, waits a minute and goes on.

## Curate one entry

Copy an ID from `fixlog review --all`, or use a GitHub issue, PR, or commit URL. Explicitly say what each change did. This **illustrative**, not historical, example assumes `example/project` is already configured:

```sh
fixlog add 'example/project#42' --title 'Changing display units changed the total' \
  --partial https://github.com/example/project/pull/51
fixlog sync
fixlog check
```

Use `--full`, `--partial`, or `--reference` for a change. Each may be repeated. Adding another change to an existing entry needs no title and retains its prose. Quoting IDs prevents the shell from interpreting `!`. Add and exclude only change `fixlog.json`; run sync and check before committing. Repeating the same edit does nothing. To change a title or the relationship to a named change, run `add` again with the new value. Omitted fields are kept.

```sh
fixlog exclude 'example/project#42'
fixlog exclude 'example/project#42' --undo
```

Hiding a record keeps its editorial entries so it can be restored. Hiding a review candidate doesn't hide its related records. If a visible record still links a change, remove that link or exclude the record before excluding the change. Neither command adds a repository to your settings or grants fix credit.

You can also edit `entries` in `fixlog.json` directly. For example:

```json
{
  "issue": "example/project#42",
  "title": "Changing display units changed the total",
  "description": "The display conversion should not alter the underlying measurement.",
  "implementations": [
    {"ref": "example/project!51", "relation": "partial"},
    {"ref": "example/project@aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "relation": "full"}
  ]
}
```

Use `#` for an issue, `!` for a PR, and `@` plus the complete 40-character commit SHA for a commit. All referenced repositories must be public and covered by your `repositories` setting. No public issue exists? Use `"change": "owner/repo@full-sha"` or `"change": "owner/repo!12"` **instead of** `issue`, and list that change in `implementations`. The log will not invent a reported issue. A PR can appear on two different issue records; one issue can link many implementations. A reference is not automatically a fix. Curate `full`, `partial`, or `reference` for each relationship. To hide an entry, add its issue ID to `exclude`. Add any candidate ID to that list to suppress it from the review queue. Remove a corresponding implementation from a visible record first. Automatic rows use neutral public issue numbers unless you set `issue_titles`, and review suggestions always do. Issue texts, comments, e-mails and commit messages never enter the log. Editorial text is yours to review before publication.

| Public evidence | Decision |
|---|---|
| You opened an issue with no attributable implementation | Reported, even when closed |
| Another account submitted the referenced PR | Not credited to you; comments, assignment and closing are never authorship |
| You submitted a linked PR | Proposed, or closed without merge |
| Your full PR merged into the issue repository's default branch and the current tip contains that merge revision | Merged contribution; not proof that the defect disappeared |
| Your linked direct commit is in that default branch's history | On default branch; commit author must be linked to your GitHub account |
| A fork or another repository contains your implementation | Labeled separately; never treated as acceptance by the issue's upstream |
| A linked implementation covered only part of the issue | Partial relationship, even if merged |
| A closed issue reopens | Historical contribution retained, issue shown as open/reopened |
| A named reversal landed | Curated implementation marked reverted, not removed from history |

`reverted_by` is an optional public PR or full commit ID on an implementation. It is an editorial assertion about the relationship; FixLog checks whether the reversal actually reached the same repository's default branch. It does not infer arbitrary semantic reversions or value authorship from commit messages. If another full implementation still stands, the stronger surviving contribution remains visible. A PR author is the submitter, not necessarily the author of every changed line. Integration here is not release. Branch membership refers to the default branch at observation, not a promise that a deployment contains the change. A reset default branch with the same name retains the historic merge but does not earn a claim of current inclusion or independent verification. The exact compared default tip is recorded for replay. An ancestry check alone cannot detect an ordinary later commit undoing behavior: record semantic reversals explicitly. Where multiple contributions exist the headline presents the strongest one; each relationship is listed below.

### Link a specific implementation or regression source

Use a commit as a `reference` to point to the patch while retaining a PR as the main relationship. To link one or more reviewed tests, first sync and then run:

```sh
fixlog add 'example/project#42' --test 'tests/test_conversion.py#L20-L29'
fixlog build
```

Repeat `--test` for more paths. Put quotes around a path with spaces, brackets or `#`. FixLog uses the one credited change in the saved facts, including for automatically linked issues; no commit ID or manual fix relationship is needed. If two changes are credited, name the one the test belongs to in the same command, such as `--full 'example/project!43' --test PATH`. The file and optional positive, inclusive line range are editorial pointers. FixLog checks the path spelling and line-range order; it does not check that the file or those lines exist, and does not run the tests. They are not verification. If the credited change or revision changes, the old links disappear and `fixlog review` names them. Inspect the new source and pass only the paths you wish to attach there. FixLog never moves the remaining paths to the new revision for you.

### Upgrading an older log

A linked test points to source; it does not replace a statement by another person. FixLog no longer collects independent attestations. An older empty `verified` field is accepted and dropped by the next successful sync. If your existing log requests an attestation or retains one in its snapshot, upgrading stops without writing. Keep that log on its previous revision for its original evidence; FixLog revision `37a9be35461845ddcb536ea714337e5b6009a50b` still supports attestations. To switch, first archive the log, then use a separate copy with the old verification requests removed; do not copy the old generated records or README. Sync that new log and review it before replacing anything. Never relabel old statements as executed tests.

## Rebuild and review

- `fixlog sync` fetches fresh public GitHub metadata, discovers candidates, and publishes a **local** snapshot and README. It does not push. Sync compares counted record IDs with the last saved sync, and lists additions and removals by link. The workflow keeps the same summary in the refresh commit. The first sync after upgrading an older snapshot records a baseline rather than guessing which issues just joined.
- “Last saved check” dates the most recent saved successful refresh, not every run. A successful refresh records changes to observed facts, the first saved default-branch tip for a source, or the first check in a new UTC month. If only existing branch tips moved within the same month, the earlier snapshot is kept. The daily workflow also leaves the snapshot alone when only the list of unlinked public IDs grew, so a new issue or commit by itself makes no commit; that list is saved with the next change, at the start of a month, or when you run `fixlog sync` yourself. A snapshot from before this feature remains usable; its date appears after the next successful sync.
- `fixlog review` shows copyable commands for suggested links, not confirmed fixes. Add `--all` to also list discovered public IDs that are not already used by visible curation or explicitly excluded. The log retains past discoveries, so an ID on that list is not a current integration claim.
- `fixlog today` lists eligible, curated changes from the saved observations for the current UTC date. Use `fixlog today --date 2026-12-16` for another UTC date. For a PR it shows the recorded merge date. For a direct commit still on the repository's default branch, it shows the Git committer date, not when the commit landed on that branch. It uses the same eligibility rules as the README: no candidate, partial, fork-only, referenced, or known reverted changes. Earlier eligible changes still appear on their own dates, even if a defect has newer changes. A listed change does not imply the issue is resolved or a test ran. This command makes no network requests or writes.
- `fixlog build` rebuilds README offline from `fixlog.json` and `data/records.json`; `fixlog check` checks that they agree without writing or refreshing GitHub. This checks consistency, not authenticity or public visibility today; live sync rechecks those observations.
- At the start and end of a sync, GitHub has to report every repository listed by name as public, or nothing is written. That also holds for a repository that your token could read: a private or internal one is refused. The optional `FIXLOG_GITHUB_TOKEN` only raises GitHub's request limit, from 60 an hour for everyone behind your address to at least 1,000. The workflow sets it for you. Live sync refuses changed identities, malformed or partial responses, pagination holes and GitHub's 1,000-result search boundary. To narrow the window for discovery, set `since`. A used-up limit or an outage never counts as "no fix": FixLog waits for the search limit and tries twice more when GitHub answers with HTTP 502, 503 or 504. If that doesn't help, it stops, writes nothing, and you try again later. Searches cover the configured public repositories, not all forks, branches, or GitHub history.
- If `data/records.json` was damaged or edited by hand, get an earlier version from the log's Git history and run `fixlog sync`. Deleting the file and syncing can lose fixes: one that is older than `since`, or whose pull request no longer names the issue, is found again only through its saved record. Missing author IDs and default branch tips don't need this, because a sync reads them from GitHub again. The other commands stop at such a file and say that a sync is needed.
- A failed **read** does not publish partial state. A single writer prepares and validates both outputs; files are replaced atomically, individually. If killed between replacements, the canonical snapshot is complete, but README may be old. After confirming no writer is running, remove the stale `.fixlog.lock`, run `fixlog build`, then `fixlog check`. In GitHub Actions neither file is committed unless sync and check finish. Don't run competing writers or manually edit generated files.
- Removing a configured source is an intentional editorial choice, not absence-of-fix evidence. A repository listed by name that has become private causes sync to stop; it cannot retroactively erase previously published Git history.

## Scheduled updates

The workflow runs daily at **8 PM New York time**, when `fixlog.json` or the workflow changes on the default branch, and on demand with **Run workflow** in GitHub Actions. To change the time, edit the `cron` line, where `'0 20 * * *'` means 20:00, and type your own time zone after `timezone:`, such as `"Europe/Berlin"`. Without a `timezone` line, GitHub reads the time as UTC. A scheduled run can start late when GitHub is busy, such as at the start of an hour. A generated-only push cannot start another refresh.

Before it commits, FixLog checks that it runs on the newest commit of the default branch, syncs, checks the results, checks the branch again, and then commits only changed generated files. A no-change result means the checkout was current at that second look. If the branch moved in the meantime, nothing is published: use **Run workflow** on the current default branch instead of rerunning the old event. In a job of your own, the action without `commit: true` leaves the files in the workspace, and its `summary` output lists records added or removed. The workflow's own token is used for public API reads and for the push, so there is nothing to create or store. It can only write to the repository that the workflow is in, which is why the schedule lives in your log and not in FixLog. Branch rules may require a separately approved way to publish.

GitHub switches off scheduled workflows in a public repository after 60 days without activity. FixLog saves a check at least once a calendar month, which is normally enough, but GitHub does not promise to count a bot's commit. If the schedule stops, open **Actions → FixLog** and select **Enable workflow**. Run `fixlog sync` and `fixlog check` before committing later curation; a later refresh cannot change the earlier commit's CI result.

## Developing

```sh
python3 -B -m unittest discover -v
```

The test suite uses synthetic public records and never needs credentials or a network connection. On GitHub, a second job also runs the action the way a log does, against the real API.
