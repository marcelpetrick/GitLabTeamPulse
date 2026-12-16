# Mutation testing results

The maintainer ended the mutation runs on 2026-12-16. Releases require independent **100% Python
line coverage and 100% Python branch coverage** through the usual quality pipeline. Mutation
testing is outside the release gates until the maintainer explicitly reinstates it.

## Saved checkpoint

The experiment used v0.5.10 at commit `e53918e`, Python 3.14 with Mutmut 3.10.0, and Stryker
10.1.1 with the Playwright browser tests. Both runners saved their progress before exiting.

| Component | Generated | Killed | Survived | Uncovered | Timed out | Suspicious | Pending |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Python | 15,943 | 9,127 | 2,210 | 0 | 14 | 10 | 4,582 |
| JavaScript | 6,205 | 381 | 367 | 716 | 104 | 0 | 4,637 |

These are partial counts. A repository-wide mutation score was never established. The JavaScript
checkpoint records 1,568 outcomes. Its 4,637 pending mutants are the difference between the
generated inventory and those recorded outcomes.

The local artifacts are under
`~/.local/state/gitlab-team-pulse/mutation-e53918e-64c7Ec/`. They include the Python metadata
in `python/mutants/`, the frontend checkpoint in `frontend/reports/stryker-incremental.json`,
and both runner logs. The mutation services and the handoff updater are stopped.

## Findings carried forward

- Mutmut initially missed all four Alembic revisions because Alembic loads revision files under
  short module names. A scratch-only pytest wrapper passed the package-qualified module name to
  the original loader. The next dry run associated tests with all four revisions. The released
  migration files were kept intact.
- A Stryker adapter collected coverage per Playwright test and activated mutants in every browser
  context. The dry run passed all 17 browser tests, and a route mutation was killed by both a
  focused dashboard test and the full test selection. The frontend run still took too long to
  make it a routine release check.
- The frontend findings informed four browser regressions. They cover local API routes and JSON
  bodies, error messages and timeout behavior, calendar and duration boundaries, and DOM text
  and link handling. The normal Playwright suite runs these tests.
