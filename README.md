# FixLog

A README of the bugs you've fixed across public GitHub repos, with links to each problem, fix and test. GitHub Actions writes it and updates it once a day.

Three rows from [a real log](https://github.com/jguida941/bug-fix-history):

| Date | Project | Problem | Fix | Test |
| --- | --- | --- | --- | --- |
| 2026‑12‑28 | pysort-visualizer | [Playback and benchmark timing were conflated](https://github.com/jguida941/pysort-visualizer/issues/1) | [18a67faad](https://github.com/jguida941/pysort-visualizer/commit/18a67faad1be9214ea1857d6b103e46f3043cede) | [test](https://github.com/jguida941/pysort-visualizer/blob/18a67faad1be9214ea1857d6b103e46f3043cede/tests/test_benchmark_timing.py) |
| 2026‑12‑16 | dijkstra-dashboard | [A\* could select a more expensive route at small coordinate scales](https://github.com/jguida941/dijkstra-dashboard/issues/6) | [PR #16](https://github.com/jguida941/dijkstra-dashboard/pull/16) | [test](https://github.com/jguida941/dijkstra-dashboard/blob/c9d1b4b1716781076e5abb51271a5fe4b579dd98/tests/core/test_astar_order.py#L27-L44) |
| 2026‑11‑30 | hypothesisworks/hypothesis | [Shared strategies treated valid falsy keys as missing](https://github.com/hypothesisworks/hypothesis/issues/4992) | [PR #4993](https://github.com/hypothesisworks/hypothesis/pull/4993) | [test](https://github.com/hypothesisworks/hypothesis/blob/66353c9091b4ccbbcc3c5a187b8cc2ed2a2f70ce/hypothesis/tests/nocover/test_sharing.py#L30-L38) |

FixLog adds a bug by itself when GitHub's public records show which change closed it and that the change is yours. It looks in the repositories you choose, your own or other people's. You can also add a bug by hand, give it a title and link its test. FixLog checks the records on GitHub, not that the bug is gone. [What gets added automatically?](GUIDE.md#what-gets-added-automatically) has the exact rules.

## Start your own log

You need one file in a new repository. FixLog writes the README and the records.

1. **[Create a new public repository](https://github.com/new).** Leave it empty: do not add a README, license or `.gitignore` on GitHub, because FixLog does not replace a README it didn't write. Do not fork someone else's log, because it holds their records.

2. **Add `.github/workflows/fixlog.yml`.** On GitHub, choose **creating a new file** and paste this. It works as it is.

   ```yaml
   name: FixLog
   on:
     workflow_dispatch:
     push:
       paths: [fixlog.json, .github/workflows/fixlog.yml]
     schedule:
       - cron: '37 8 * * *'
   permissions:
     contents: write
   jobs:
     fixlog:
       uses: jguida941/FixLog/.github/workflows/fixlog.yml@d081da715abb46b9a08f9f53c54e6359b9de264a
       with:
         bug_labels: bug
         # repositories: your-login/*, another-owner/project
         # months: 12
         # issue_titles: true
         # layout: list
         # since: 2026-01-31
         # user: your-login
   ```

Saving the file starts the first run. When **Actions → FixLog** shows a green check, your README is there. If a run fails, open it to see why. After that it runs once a day, and each time you change a setting. If no run starts, open **Actions → FixLog** and choose **Run workflow**.

FixLog looks for closed issues with the label `bug`. If your repositories use another label, type that one after `bug_labels:`.

## More in the guide

- [Change a setting](GUIDE.md#change-a-setting): which repositories, which labels, how many months, and whether issue titles from GitHub are shown.
- [Add, title or hide an entry](GUIDE.md#curate-one-entry), or [link a test](GUIDE.md#link-a-specific-implementation-or-regression-source).
- [Use the command line](GUIDE.md#use-it-from-the-command-line) on your own computer.
- [Add your own steps](GUIDE.md#add-your-own-steps) before or after FixLog in the workflow.

FixLog is written in Python and needs nothing but its standard library. [MIT license](LICENSE).
