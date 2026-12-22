# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Poriscope is a PySide6 (Qt) desktop application for selecting and analyzing nanopore
timeseries data. Python >= 3.12, Windows-focused; CI runs on Linux (Xvfb) and Windows.

## Setup

```
pip install -e ".[dev,docs]"   # [docs] is Sphinx, which the post-merge hook runs
python scripts/setup_hooks.py   # git hooks (pre-commit, post-merge) + git flow tag prefix
```

Run the app with the `poriscope` console-script entry point (`poriscope.main_app:main`).

## Common commands

```
pytest -n auto                                       # full suite in parallel: the commit gate, what CI runs
pytest --marker-stats                                # per-marker counts and mean durations
pytest -n auto --time-budget --junitxml=run.xml      # warn on a test over its budget; keep each test's time
python scripts/test_durations.py compare old.xml new.xml  # per-test cost between two runs
pytest tests/unit/plugins/test_plugin_compliance.py  # plugin interface compliance

pre-commit run --all-files --hook-stage manual       # auto-fix: black, ruff --fix (never runs on commit)
pre-commit run --all-files                           # the strict gate pre-commit and CI enforce
```

**`pre-commit run mypy --all-files` is the mypy gate, not `mypy poriscope`.** The hook's
isolated env has no project dependencies, so Qt/numpy/pandas are `Any` to it; the project-venv
run sees real types and reports hundreds of errors (about a third known noise), which branch CI
prints as a non-blocking count. Measure with the hook; see `DECISIONS.md` 2026-08-24.

Every function under `poriscope/` carries type hints, with no exclusions; `mypy.ini` enforces
it. Do not relax any `mypy.ini` setting to get a commit through.

`pydoclint` (settings and reasons in `[tool.pydoclint]`) skips undocumented and summary-only
docstrings - a Google `Args:` block reads as summary - and counts an exception a local `try`
catches as raised. Keep `.pydoclint-baseline.txt` empty, and leave `check-class-attributes`
`false` (evidence in `pyproject.toml` and `DECISIONS.md`).

The pytest markers are listed in `pytest.ini`. `e2e` and `integration` are applied
**automatically by path** in `tests/conftest.py` - do not hand-apply them.

## Architecture

Two layers, one MVC pattern: an app-shell triad (`MainModel`/`MainView`/`MainController`) and
plugins - analysis tabs and data plugins. **Load the `plugin-architecture` skill** before
reading, discussing or changing a plugin, a `Meta*` base, an analysis tab, session
persistence or a saved file's format, even with no code planned. Regardless:

- A tab never imports another tab's modules and reaches data plugins only through
  `MetaModel.call()`; do not rebuild the removed `global_signal` bus.
- Generate new data plugins and analysis tabs, never hand-write them:
  `python scripts/new_plugin.py <Meta* base | shipped plugin | AnalysisTab> <Name>` (`--list`
  shows the choices). The skill lists the repository registrations a new data plugin also needs.

## Testing conventions

- **Run the whole suite before every commit: `pytest -n auto`**, with no paths and no marker
  filter, in the background redirected to a file. Iterating on one test while debugging is
  fine; the gate is a full green run right before the commit. Docs-only changes need no run.
  Run `pytest tests/unit/scripts` first: its ratchets fail on any function added or removed,
  and a full run that ends on one is a run spent twice.
- **Gate a merge on a clean copy of the exact commit**: `git worktree add --detach <path>
  <commit>`, then `python scripts/generate_all_autodoc_rst.py` there (or the autodoc tests
  skip), the full suite, and, when a docstring or `docs/` changed, `python -m sphinx -W
  --keep-going -b html -d <tmp>/doctrees docs/source <tmp>/html`: a dead reference otherwise
  surfaces only in the `post-merge` hook, after the merge. If the clean copy and the shared
  checkout disagree, save `git status --ignored` from the checkout before touching anything
  (why: `DECISIONS.md`).
- Qt cleanup belongs in the root `tests/conftest.py`, which deletes every leftover window and
  fails the test on a survivor - never in one directory's conftest (lesson N17).
- A cost paid once per test, multiplied across a growing family, slows the suite with every
  test green. Build expensive setup once per session, and compare a new family's per-test
  time with its directory's (`scripts/test_durations.py`, QA page "Test Durations").
- `tests/unit/` mirrors `poriscope/`, except that an analysis tab is tested by role: its
  Controller in `tests/unit/controllers/`, its Model in `tests/unit/models/`, and its View and
  controls panel in `tests/unit/views/`.
- `test_plugin_compliance.py` compares generic annotations by equality: copy a base method's
  signature verbatim into an override, and run the test after touching any `Meta*` base or
  plugin signature.
- Never pass test paths in a hand-picked order, and never keep a run's only record through
  `tail`/`grep` - a faulthandler dump names the crashing test at the top.

## Docs

Sphinx docs live in `docs/` and are largely autogenerated from plugin docstrings via
`scripts/autodoc/*.py` / `scripts/generate_all_autodoc_rst.py`, run automatically by
the `post-merge` git hook. Published at https://tcossalab.github.io/poriscope/.

## Where things are written down

Each kind of information lives in one place, as tersely as the facts survive:

- `changelog.md` - user-facing, one line per change, for every code change: no sub-bullets,
  evidence or reasoning. Breaking changes, including narrowing or removing anything on a `Meta*`
  ABC, are called out as breaking. Docs-only changes get no entry.
- `DECISIONS.md` - the reasoning: alternatives rejected, the measurement that settled it, what
  would make it worth revisiting. Check it before re-litigating a settled question.
- `future_fixes.md` - what is still queued, under the release it is planned for (the series and its
  compatibility rule are at the top), then Any release, Unscheduled, Watching and Owner-held: one to
  three lines with `file:line` and the measured number. Delete a landed entry outright (no `**Fixed**`,
  `~~` or `DONE`); rewrite a partly landed one as what remains.
- `fit_fallbacks.md` — every fallback path in `PeakFinder`'s shared double-Gaussian fit
  chain (`fit_threshold` and its callees) and how each classifier responds to a degraded
  fit. **Update it whenever a fallback is added, removed, or changes what it degrades to**,
  when a classifier changes how it responds, or when one of the fit constants changes.
- `docs/.../development_workflow/quality_control.rst` - the contributor-facing QA gates; update
  it whenever `mypy.ini`, `.pre-commit-config.yaml`, `[tool.pydoclint]` or the baseline policy
  changes.
- `.claude/plans/` - working documents; gitignored, never committed, never under `docs/`.

This file is loaded every session: keep it a short list of standing rules.

## Planning and executing work

**Load the `planning-and-executing-changes` skill** for any fix, feature, design discussion,
review, investigation or release step beyond a typo, from the first message. It is extended by
`refactoring-codebases`, `porting-applications` and `auditing-test-suites`, all in
`.claude/skills/`; edit the repo copy, since a same-named personal skill shadows it. Five of its
rules hold in every session:

- Re-derive every inherited claim - plan figures, handoff notes, subagent reports, comments, a
  user's diagnosis, your own earlier reasoning - before building on it.
- Green means you read this run's summary line, not an exit code, a progress line or a `tail`;
  every gate is blind somewhere, so launch the app when app code changed.
- Never reshape production code to keep a test passing: edit the test, and stub collaborators
  the way they really behave.
- Make the smallest change that fixes the defect, and close findings in the piece of work where
  they surfaced rather than filing them.
- Code, comments and tests never cite a plan document or its step numbers; describe the mechanism.

Load `building-skills` before adding a lesson to a skill or creating one; a lesson that
generalises beyond Poriscope goes into a skill, not this file.

## General instructions

- Prefer module- or class-level functions to nested ones, but a short closure handed to a
  callback, timer or signal is fine; hoist to a method plus `functools.partial` when it grows,
  is reused or needs its own test. Decorators nest by necessity - say so in a comment in any
  new decorator module.
- **Never add `@overload` or `cast()` to work around an over-broad return union**: verify the
  callers and delete the dead branch; if both arms are live, flag it (see `DECISIONS.md`).
- Imports go at module level; hoist any function-local import you find. Only a real circular
  import goes in an `if TYPE_CHECKING:` block, with a comment naming the cycle
  (`views/widgets/icon_menu_widget.py`).
- A user's diagnosis of a bug is a hypothesis: trace the affected logic paths, and if their
  assumption or instruction would cause problems, explain it and ask before proceeding.
- We are not in a rush; take the time and tokens needed to get it right.
- Before finishing, check that the generated and hand-written docs reflect the change.

## Version control

- git flow: features branch from `develop`, not `main`. Release tags carry a `v` prefix
  (`release.yml` triggers on `v*`); `scripts/setup_hooks.py` sets it per clone.
- Before a major release, run `auditing-test-suites` and land its findings before
  `release start`.
- **A saved file breaks only at a major version.** A format number changes only in a major
  release; within one, a saved file changes only by addition and every reader ignores what it
  does not know (`plugin-architecture`, "Saved files"; `DECISIONS.md` 2026-11-18).
- **Before every release, on the release branch, run the records-and-docs cleanup** (lesson C14
  in `planning-and-executing-changes`): `changelog.md`, `DECISIONS.md`, `future_fixes.md`, this
  file, the skills and the hand-written docs, each cut verified against the code, landed before
  the preparation commit.
- Prepare a release up to, not including, `git flow release finish`: `release start`, set the
  version and release date in `poriscope/constants.py` and `CITATION.cff`
  (`scripts/check_version_consistency.py` checks they agree), date the `changelog.md` header, a
  full green suite, the preparation commit, then push the release branch and see CI green. A human
  runs `GIT_MERGE_AUTOEDIT=no git flow release finish <version>` interactively (the tag editor opens
  empty; do not pass `-m`, which duplicates the annotation), checks the annotation - fix a
  duplicated one with `git tag -d <tag> && git tag -a <tag> -m "<tag>" <commit>` - and pushes
  `main`, `develop` and the tag. Why: `DECISIONS.md`.
- Run `feature finish` and `release finish` in the background with no timeout: the `post-merge`
  hook rebuilds the docs for minutes after the merge lands. Leave the working tree untouched
  until it reports, and check `git branch`/`git tag` before re-running anything.
