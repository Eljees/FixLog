# Using FixLog

FixLog turns public GitHub contributions into an evidence-linked journal. It can add a bug when GitHub records exactly which change closed it. Other possible links stay in review for you to decide. The README is generated. It opens with an activity summary and a dated table with direct links to qualifying fixes. Expand the evidence section for notes, extra sources and any reported verification. Monthly bars count records with a current qualifying change once, at their latest recorded UTC date. Edit `fixlog.json`, not the Markdown or observations.

## Get started

Python 3.10 or newer; no runtime dependencies, AI service, server, or GitHub CLI.

```sh
git clone https://github.com/jguida941/fixlog.git
cd fixlog
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
fixlog --help
```

From the source checkout, `python3 -m fixlog` also works without installation. To create a separate journal:

```sh
mkdir my-journal && cd my-journal
fixlog init --user octocat --repo octocat/hello-world --since 2026-01-01
fixlog sync
fixlog review
```

The optional inclusive UTC discovery date limits searches: creation date for issues, last update for PRs, and author date for commits. An older PR that changes during the window can now appear in review; the update alone says nothing about whether it fixed a defect. GitHub search only covers its index, not an exhaustive contribution ledger. Curated entries are refreshed regardless of age. Repeat `--repo` or edit the repository list to include both personal and external projects. Use lowercase GitHub logins and repository names. Attribution uses GitHub’s numeric account ID, not a mutable login, Git display name or email. If a login is reused by a different account, sync refuses to attach the previous history to it. Init won't replace an existing README.

## What gets added automatically?

Configure the public repositories you want to cover. FixLog looks for closing hints such as `Fixes #42`, `Closes example/project#42`, and the equivalent GitHub issue link in an authored PR or commit message to find candidate pairs in the *same* repository. A message can contain several hints, including inside a sentence. Plain references and phrases such as “partially fixes” are ignored. These words are a lookup hint, not evidence that the change fixed anything.

For automatic inclusion, the issue must be closed as completed and have an allowed public bug label. The latest unambiguous GitHub closure event must identify the same public commit and closing instant as the current issue. The change must be attributable to your numeric GitHub account ID and still present on the non-fork repository's default branch. The person closing or merging it can be someone else.

The default label is `bug`. Set `"bug_labels": ["bug", "type: bug"]` in `fixlog.json` to use other public labels, or `[]` to disable automatic rows. The names are case insensitive. A manually linked change or exclusion overrides automatic discovery. A title or note alone keeps GitHub’s closing evidence. Confirmed rows link the GitHub API event that supports them. The exact GitHub-recorded closure is not a claim of full semantic coverage or independent verification. FixLog cannot infer semantic reversals; use a curated reversal or exclusion where you know about one.

GitHub can omit the closing commit or return different timestamps for an otherwise genuine PR closure. FixLog doesn't guess based on timing or a PR's wording. These cases stay out of the counts. `fixlog review` offers an `add` command with an empty title. Fill in the title using the public issue before running it. It records a reference by default; choose `--full` or `--partial` instead only after checking the relationship. The same limitation applies if a change or link isn't in GitHub's search results.

FixLog rechecks previously bound pairs even if a PR description changes. Automatic rows reflect current exact evidence; a reopen or an unbound re-close can remove one from the view. Git history preserves earlier snapshots. A failed or visibly incomplete timeline read leaves the previous files intact instead of replacing them with a partial result.

## Curate one entry

Copy an ID from `fixlog review`, or use a GitHub issue, PR, or commit URL. Explicitly say what each change did. This **illustrative**, not historical, example assumes `example/project` is already configured:

```sh
fixlog add 'example/project#42' --title 'Changing display units changed the total' \
  --partial https://github.com/example/project/pull/51 --category Arithmetic
fixlog sync
fixlog check
```

Use `--full`, `--partial`, or `--reference` for a change. Each may be repeated. Adding another change to an existing entry needs no title and retains its prose. Quoting IDs prevents the shell from interpreting `!`. Add and exclude only change `fixlog.json`; run sync and check before committing. Repeating the same edit does nothing. To change a title or the relationship to a named change, run `add` again with the new value. Omitted fields are kept.

```sh
fixlog exclude 'example/project#42'
fixlog exclude 'example/project#42' --undo
```

Hiding a record keeps its editorial entries so it can be restored. Hiding a review candidate doesn't hide its related records. If a visible record still links a change, remove that link or exclude the record before excluding the change. Neither command enrolls unconfigured repositories or grants fix credit.

You can also edit `entries` in `fixlog.json` directly. For example:

```json
{
  "issue": "example/project#42",
  "title": "Changing display units changed the total",
  "category": "Arithmetic",
  "description": "The display conversion should not alter the underlying measurement.",
  "featured": true,
  "implementations": [
    {"ref": "example/project!51", "relation": "partial"},
    {"ref": "example/project@aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "relation": "full"}
  ]
}
```

Use `#` for an issue, `!` for a PR, and `@` plus the complete 40-character commit SHA for a commit. All referenced repositories must be explicitly configured and public. No public issue exists? Use `"change": "owner/repo@full-sha"` or `"change": "owner/repo!12"` **instead of** `issue`, and list that change in `implementations`. The journal will not invent a reported issue. A PR can appear on two different issue records; one issue can link many implementations. A reference is not automatically a fix. Curate `full`, `partial`, or `reference` for each relationship. To hide an entry, add its issue ID to `exclude`. Add any candidate ID to that list to suppress it from the review queue. Remove a corresponding implementation from a visible record first. Automatic rows and review suggestions use neutral public issue numbers, not remote titles. Remote titles, bodies, comment prose, e-mails, and commit messages never enter the journal. Editorial text is yours to review before publication.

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

Use a commit as a `reference` if you want to point to the exact patch while retaining the PR as the main relationship. You can also add optional `regression_tests` to an entry in `fixlog.json`:

```json
"regression_tests": [
  {
    "implementation": "example/project!51",
    "revision": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "path": "tests/test_conversion.py",
    "lines": [20, 29]
  }
]
```

The implementation must already be linked in the entry. Use a full commit SHA, a repository-relative file path and an optional inclusive line range. FixLog builds links only to that implementation's configured public repository. A link is omitted if the observed change does not have that exact revision. These are editorial pointers to code, not evidence that a file has been examined or a test has run. FixLog does not fetch test file contents or promote a link to verification.

### Independent verification

A file named “test” or a green PR badge is not independent evidence. Optional attestation: a different named GitHub user posts this exact line as the **entire public comment on the defect issue**, after independently checking the named revision:

```text
FixLog verified: example/project#42 example/project!51 aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
```

The entry can then include:

```json
"verification": {
  "implementation": "example/project!51",
  "issue_comment_id": 12345678,
  "revision": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
}
```

FixLog checks comment identity and author, the exact subject and revision, and that a full credited implementation is current and the issue closed. This is linked *human-reported verification*, not a test run by FixLog or proof that two accounts are independently controlled. Without it, verification is “not established.” No one needs to post a comment to record ordinary contribution history.

## Rebuild and review

- `fixlog sync` fetches fresh public GitHub metadata, discovers candidates, and publishes a **local** snapshot and README. It does not push.
- “Last recorded check” dates the most recent saved successful refresh, not every run. A successful refresh records changes to observed facts, the first saved default-branch tip for a source, or the first check in a new UTC month. If only existing branch tips moved within the same month, the earlier snapshot is kept. A snapshot from before this feature remains usable; its date appears after the next successful sync. The monthly save is not a guarantee that GitHub will consider a bot commit enough activity to keep scheduled workflows enabled.
- `fixlog review` shows discovered public item IDs not already used by visible curation or explicitly excluded. A discovered PR or commit is not automatically a defect fix. The local journal intentionally retains previously discovered candidates; the candidate list is not a current integration claim.
- `fixlog today` lists eligible, curated changes from the saved observations for the current UTC date. Use `fixlog today --date 2026-12-16` for another UTC date. For a PR it shows the recorded merge date. For a direct commit still on the repository's default branch, it shows the Git committer date, not when the commit landed on that branch. It uses the same eligibility rules as the journal: no candidate, partial, fork-only, referenced, or known reverted changes. Earlier eligible changes still appear on their own dates, even if a defect has newer changes. A listed change does not imply the issue is resolved or a test ran. This command makes no network requests or writes.
- `fixlog build` rebuilds README offline from `fixlog.json` and `data/records.json`; `fixlog check` checks that they agree without writing or refreshing GitHub. This checks consistency, not authenticity or public visibility today; live sync rechecks those observations.
- An anonymous public-repository check is required at the start and end of sync. The optional `FIXLOG_GITHUB_TOKEN` is for reading public API objects at higher rate limits, not for including private sources. Live sync refuses changed identities, malformed or partial responses, pagination holes and GitHub's 1,000-result search boundary. To narrow the window for discovery, set `since` in the config. API rate limits are not negative evidence; retry later. Searches cover the configured public repositories, not all forks, branches, or GitHub history.
- A failed **read** does not publish partial state. A single writer prepares and validates both outputs; files are replaced atomically, individually. If killed between replacements, the canonical snapshot is complete, but README may be old. After confirming no writer is running, remove the stale `.fixlog.lock`, run `fixlog build`, then `fixlog check`. In GitHub Actions neither file is committed unless sync and check finish. Don't run competing writers or manually edit generated files.
- Removing a configured source is an intentional editorial choice, not absence-of-fix evidence. A repository that has become private causes sync to stop; it cannot retroactively erase previously published Git history.

## Scheduled updates

The included workflow runs daily at **08:37 UTC** and can be launched with **Actions → Refresh public fix history → Run workflow**. A push that changes `fixlog.json` or the refresh workflow also triggers a refresh on the default branch. A generated-only README and snapshot push does not trigger another refresh. Run `fixlog sync` and `fixlog check` before committing curation so that commit is already consistent. A later refresh cannot change the earlier commit's CI result. Enable Actions and permit the GitHub Actions token to update the target repository; branch rules can require a separate publication step. Only changed generated files are committed. No token is needed for offline use. Fork this repo and adjust `fixlog.json` to use the complete example, or call the composite action from your own checked-out journal:

```yaml
- uses: jguida941/fixlog@YOUR_REVIEWED_COMMIT_SHA
```

That action updates files only. Your workflow chooses whether to commit them. Pin a real reviewed release commit in place of the placeholder. It requires a Linux runner with Python 3.10+ and a checked-out journal in the workspace.

## Developing

```sh
python3 -B -m unittest discover -v
python3 -B -m fixlog check
```

The test suite uses synthetic public records and never needs credentials or a network connection. The checked-in example includes links to sources for Justin Guida's public entries; no test execution or fix counts are invented.
