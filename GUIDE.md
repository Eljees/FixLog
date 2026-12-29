# Using FixLog

## Start your own journal in five steps

1. **Create a new GitHub repository.** Leave it empty: do not add a README, license or `.gitignore` on GitHub. `fixlog init` will not start in a repository with a README. Do not fork a journal with someone else's saved records.

2. **Install FixLog** with Python 3.10 or newer. It has no runtime dependencies. The CLI and the workflow action below use the same fixed revision. Update both pins together when you upgrade.

   ```sh
   python3 -m venv "$HOME/.venvs/fixlog"
   . "$HOME/.venvs/fixlog/bin/activate"
   python -m pip install 'git+https://github.com/jguida941/FixLog.git@f26b690a44e8b91f77da57a4669daffa511281fb'
   ```

3. **Clone and initialize your repository.** Replace `YOUR_LOGIN`, `YOUR_JOURNAL` and `OWNER/PROJECT`. You can track another public project where you contribute. Repeat `--repo` for more sources.

   ```sh
   git clone "https://github.com/YOUR_LOGIN/YOUR_JOURNAL.git"
   cd YOUR_JOURNAL
   fixlog init --user YOUR_LOGIN --repo OWNER/PROJECT
   ```

4. **Create `.github/workflows/sync.yml`** and paste this complete workflow:

   ```yaml
   name: Refresh public fix history
   on:
     workflow_dispatch:
     push:
       branches: ['**']
       paths:
         - fixlog.json
         - .github/workflows/sync.yml
         - 'fixlog/**'
         - action.yml
     schedule:
       - cron: '37 8 * * *'

   permissions:
     contents: write

   concurrency:
     group: fixlog-public-history
     cancel-in-progress: false

   jobs:
     refresh:
       if: github.ref_type == 'branch' && github.ref_name == github.event.repository.default_branch
       runs-on: ubuntu-24.04
       env:
         FIXLOG_DEFAULT_BRANCH: ${{ github.event.repository.default_branch }}
       steps:
         - uses: actions/checkout@d23441a48e516b6c34aea4fa41551a30e30af803 # v6.1.0
         - name: Check current default head before generation
           shell: bash
           env:
             FIXLOG_CHECK_HEAD: &head_check |
               lookup_failed() {
                 echo "Could not verify origin's default head. No refresh was published; check origin and start a fresh run." >&2
                 exit 1
               }
               branch="$FIXLOG_DEFAULT_BRANCH"
               expected="refs/heads/$branch"
               if [[ -z "$branch" || "$GITHUB_REF" != "$expected" ]]; then
                 printf 'Refusing refresh: %s is not the exact default branch %s.\n' "$GITHUB_REF" "$expected" >&2
                 exit 1
               fi
               checkout=$(git rev-parse --verify HEAD 2>/dev/null) || lookup_failed
               advertised=$(git ls-remote --symref --exit-code origin HEAD 2>/dev/null) || lookup_failed
               remote_ref=
               remote_sha=
               while IFS=$'\t' read -r value target; do
                 [[ "$target" == HEAD ]] || continue
                 if [[ "$value" == "ref: refs/heads/"* && -z "$remote_ref" ]]; then
                   remote_ref=${value#ref: }
                 elif [[ "$value" =~ ^[0-9a-f]{40}$ && -z "$remote_sha" ]]; then
                   remote_sha=$value
                 else
                   lookup_failed
                 fi
               done <<< "$advertised"
               [[ -n "$remote_sha" ]] && git check-ref-format "$remote_ref" || lookup_failed
               if [[ "$remote_ref" != "$expected" || "$remote_sha" != "$checkout" ]]; then
                 printf 'Stale refresh: checkout %s (%s); origin default head %s (%s).\n' \
                   "$checkout" "$expected" "$remote_sha" "$remote_ref" >&2
                 echo "Use Actions > Refresh public fix history > Run workflow on the current default branch. Do not rerun the old event." >&2
                 exit 1
               fi
           run: bash -euo pipefail -c "$FIXLOG_CHECK_HEAD"
         - name: Sync and check
           id: journal
           uses: jguida941/FixLog@f26b690a44e8b91f77da57a4669daffa511281fb
           env:
             FIXLOG_GITHUB_TOKEN: ${{ github.token }}
         - name: Commit completed refresh only if changed
           shell: bash
           env:
             FIXLOG_CHECK_HEAD: *head_check
             FIXLOG_SUMMARY: ${{ steps.journal.outputs.summary }}
           run: |
             bash -euo pipefail -c "$FIXLOG_CHECK_HEAD"
             git add -- README.md data/records.json
             if git diff --cached --quiet; then
               echo "No generated changes to publish."
               exit 0
             fi
             git config user.name "github-actions[bot]"
             git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
             git commit -m "Refresh public fix history" -m "${FIXLOG_SUMMARY:-}"
             if ! git push origin "HEAD:refs/heads/$FIXLOG_DEFAULT_BRANCH"; then
               echo "Publication was not confirmed. If the branch advanced, use Run workflow on the current default branch." >&2
               exit 1
             fi
   ```

5. **Commit and push.** The journal needs Actions enabled and permission for the workflow token to write to the default branch. On GitHub, open **Actions → Refresh public fix history**. If no first run is listed, select **Run workflow**. A successful run adds the README and records; `git pull` brings them to your clone.

   ```sh
   git add -- fixlog.json .github/workflows/sync.yml
   git commit -m "Start my FixLog journal"
   git push -u origin HEAD
   ```

## How the journal works

FixLog records a bug automatically if GitHub identifies exactly which public change closed it. Other possible links stay in review. The generated README shows direct links to qualifying fixes; expand the evidence section for notes and extra sources. After three recorded months, bars below the table count each record once at its latest qualifying UTC date. Edit `fixlog.json`, not the generated Markdown or observations.

An optional `--since YYYY-MM-DD` gives an inclusive UTC discovery date: issue creation, PR last update, or commit author date. GitHub search covers its index, not an exhaustive contribution ledger. Curated entries are refreshed regardless of age. A PR's update alone says nothing about whether it fixed a bug. Use lowercase GitHub logins and repository names. Attribution uses GitHub’s numeric account ID, not a mutable login, Git display name or email. If another account reuses the login, sync refuses to attach the previous history to it.

## What gets added automatically?

Configure the public repositories you want to cover. FixLog finds candidate pairs from same-repository closing hints such as `Fixes #42` and from a PR's `Refs #42` list. A message can contain several closing hints, including inside a sentence. A reference or any wording by itself is never credited.

FixLog distinguishes two kinds of automatically linked record:

- **GitHub-linked:** The issue is closed as completed and has an allowed bug label. The latest unambiguous GitHub closure event identifies the same repository and exact commit, and its time is within five seconds of the issue's own closing time. GitHub writes the two times separately, so they often differ by a second. The change must be attributable to your numeric GitHub account and still be on that repository's default branch. Someone else can close the issue or merge the PR.
- **Maintainer-linked:** When GitHub records no exact closing commit, a completed issue can have a linked PR supported by a public repository owner's on-branch report. The authored PR must still be on the same public non-fork repository's default branch. The issue timeline must name that exact PR and merge revision, and the same owner account must have submitted the PR, written the issue comment, and closed the issue. Someone else can have reported the issue. An exact statement such as ``Verified on `trunk` at [aaaaaaa](https://github.com/example/project/commit/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa) after [PR #51](https://github.com/example/project/pull/51).`` goes at the start of its own comment (an optional heading is fine). The check rejects reports from before the merge, after closure, or from a previous open/close cycle, and explicit partial coverage. Both issue and timeline reads must be closed, but this report is not a claim that their timestamps identify the same event. Competing reports for different PRs stay in review rather than picking one by timestamp. A report may link an unlabeled issue; that does not establish its type or independent verification.

The default bug label is `bug`. Set `"bug_labels": ["bug", "type: bug"]` in `fixlog.json` to change it, or `[]` to disable automatic records. Label matching is case insensitive; a report attached to an issue labeled only outside the configured set remains in review. A change linked by hand as `--full` or `--partial`, or an exclusion, overrides automatic discovery. A title, a note or a `--reference` to another change keeps the automatic link and its count. FixLog cannot infer semantic reversals, so record a curated reversal or exclusion where you know about one.

GitHub can omit the closing commit for an otherwise genuine PR closure, or record the two closing times further apart. FixLog doesn't guess based on timing or a PR's wording. These cases stay out of the counts. `fixlog review` offers an `add` command with an empty title. Fill in the title using the public issue before running it. It records a reference by default; choose `--full` or `--partial` instead only after checking the relationship. The same limitation applies if a change or link isn't in GitHub's search results.

FixLog rechecks previously linked pairs even if a PR description changes. A reopen, a new close without matching evidence, or an implementation no longer on the default branch can remove an automatic record. Git history preserves earlier snapshots. A failed or visibly incomplete timeline read leaves the previous files intact instead of replacing them with a partial result.

## Curate one entry

Copy an ID from `fixlog review --all`, or use a GitHub issue, PR, or commit URL. Explicitly say what each change did. This **illustrative**, not historical, example assumes `example/project` is already configured:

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

Use a commit as a `reference` to point to the patch while retaining a PR as the main relationship. To link one or more reviewed tests, first sync and then run:

```sh
fixlog add 'example/project#42' --test 'tests/test_conversion.py#L20-L29'
fixlog build
```

Repeat `--test` for more paths. Put quotes around a path with spaces, brackets or `#`. FixLog uses the one credited change in the saved facts, including for automatically linked issues; no commit ID or manual fix relationship is needed. If two changes are credited, name the one the test belongs to in the same command, such as `--full 'example/project!43' --test PATH`. The file and optional positive, inclusive line range are editorial pointers. FixLog checks the path spelling and line-range order; it does not check that the file or those lines exist, and does not run the tests. They are not verification. If the credited change or revision changes, the old links disappear and `fixlog review` names them. Inspect the new source and pass only the paths you wish to attach there. FixLog never moves the remaining paths to the new revision for you.

### Upgrading an older journal

A linked test points to source; it does not replace a statement by another person. FixLog no longer collects independent attestations. An older empty `verified` field is accepted and dropped by the next successful sync. If your existing journal requests an attestation or retains one in its snapshot, upgrading stops without writing. Keep that journal on its previous revision for its original evidence; FixLog revision `37a9be35461845ddcb536ea714337e5b6009a50b` still supports attestations. To switch, first archive the journal, then use a separate copy with the old verification requests removed; do not copy the old generated records or README. Sync that new journal and review it before replacing anything. Never relabel old statements as executed tests.

## Rebuild and review

- `fixlog sync` fetches fresh public GitHub metadata, discovers candidates, and publishes a **local** snapshot and README. It does not push. Sync compares counted record IDs with the last saved sync, and lists additions and removals by link. The workflow keeps the same summary in the refresh commit. The first sync after upgrading an older snapshot records a baseline rather than guessing which issues just joined.
- “Last saved check” dates the most recent saved successful refresh, not every run. A successful refresh records changes to observed facts, the first saved default-branch tip for a source, or the first check in a new UTC month. If only existing branch tips moved within the same month, the earlier snapshot is kept. The daily workflow also leaves the snapshot alone when only the list of unlinked public IDs grew, so a new issue or commit by itself makes no commit; that list is saved with the next change, at the start of a month, or when you run `fixlog sync` yourself. A snapshot from before this feature remains usable; its date appears after the next successful sync. The monthly save is not a guarantee that GitHub will consider a bot commit enough activity to keep scheduled workflows enabled.
- `fixlog review` shows copyable commands for suggested links, not confirmed fixes. Add `--all` to also list discovered public IDs that are not already used by visible curation or explicitly excluded. The journal retains past discoveries, so an ID on that list is not a current integration claim.
- `fixlog today` lists eligible, curated changes from the saved observations for the current UTC date. Use `fixlog today --date 2026-12-16` for another UTC date. For a PR it shows the recorded merge date. For a direct commit still on the repository's default branch, it shows the Git committer date, not when the commit landed on that branch. It uses the same eligibility rules as the journal: no candidate, partial, fork-only, referenced, or known reverted changes. Earlier eligible changes still appear on their own dates, even if a defect has newer changes. A listed change does not imply the issue is resolved or a test ran. This command makes no network requests or writes.
- `fixlog build` rebuilds README offline from `fixlog.json` and `data/records.json`; `fixlog check` checks that they agree without writing or refreshing GitHub. This checks consistency, not authenticity or public visibility today; live sync rechecks those observations.
- An anonymous public-repository check is required at the start and end of sync. The optional `FIXLOG_GITHUB_TOKEN` is for reading public API objects at higher rate limits, not for including private sources. Live sync refuses changed identities, malformed or partial responses, pagination holes and GitHub's 1,000-result search boundary. To narrow the window for discovery, set `since` in the config. API rate limits are not negative evidence; retry later. Searches cover the configured public repositories, not all forks, branches, or GitHub history.
- A failed **read** does not publish partial state. A single writer prepares and validates both outputs; files are replaced atomically, individually. If killed between replacements, the canonical snapshot is complete, but README may be old. After confirming no writer is running, remove the stale `.fixlog.lock`, run `fixlog build`, then `fixlog check`. In GitHub Actions neither file is committed unless sync and check finish. Don't run competing writers or manually edit generated files.
- Removing a configured source is an intentional editorial choice, not absence-of-fix evidence. A repository that has become private causes sync to stop; it cannot retroactively erase previously published Git history.

## Scheduled updates

The workflow above runs daily at **08:37 UTC**, on a default-branch push that changes the configuration, workflow, or local FixLog source, and on demand via GitHub Actions. A generated-only push cannot start another refresh. Run `fixlog sync` and `fixlog check` before committing later curation; a later refresh cannot change the earlier commit's CI result. The action uses the provided token for public API reads, checks the results, and does not publish by itself. The final step commits only changed generated files. Branch rules may require a separately approved way to publish. The workflow compares its checkout with the live default head before refreshing and again before it can report no changes or publish. A no-change result means the checkout was current at that second read. If the branch moved, use **Run workflow** on the current default branch instead of rerunning the old event. Reruns started from a workflow revision without this check still use the old workflow. No token is needed for offline commands.

## Developing

```sh
python3 -B -m unittest discover -v
python3 -B -m fixlog check
```

The test suite uses synthetic public records and never needs credentials or a network connection. The checked-in example includes links to sources for Justin Guida's public entries; no test execution or fix counts are invented.
