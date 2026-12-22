---
name: plugin-architecture
description: How Poriscope's two-layer MVC and plugin system fit together - the app-shell triad, the GUI/analysis-tab and data-plugin families, how a tab reaches data plugins, plugin discovery and the BaseDataPlugin settings lifecycle, where to add a new data plugin or analysis tab, the files Poriscope saves and the rule for versioning them, and trap questions to answer from the code before designing in an area. Load before reading, reasoning about, designing or changing anything in a plugin, a Meta* base, an analysis tab, the app-shell controllers, session persistence or the format of any saved file - including design discussion with no code change planned.
---

# Architecture

Poriscope is built from two layers that use the *same* MVC pattern recursively:

1. **App shell MVC** — `main_app.py` builds `MainModel` / `MainView` / `MainController`
   (`poriscope/models/main_model.py`, `poriscope/views/main_view.py`,
   `poriscope/controllers/main_controller.py`). This owns app config
   (`%LOCALAPPDATA%/Poriscope/config/config.json` via `platformdirs`), logging setup,
   and session persistence (`session/plugin_history.json`, which holds each tab's saved actions
   too; 2.0's separate `tab_action_history.json` is only detected, never read).

2. **Plugin system** — everything else (analysis tabs, data readers/writers/filters/
   finders/fitters/loaders) is a *plugin* discovered and loaded dynamically.

## Two distinct plugin families

- **GUI/analysis-tab plugins** (`poriscope/plugins/analysistabs/`): each tab (RawData,
  EventAnalysis, Clustering, Metadata, Protein, Conditioning) is its own Controller/Model/View triad
  inheriting `MetaController`/`MetaModel`/`MetaView` (`poriscope/utils/Meta*.py`).
  A tab reaches a data plugin by calling `self.call(metaclass, key, method, ...)` on its
  Model (`MetaModel.call`), which raises at the call site on failure and refuses `_private`
  methods. It resolves against the live instance map that `MainController.update_available_plugins`
  pushes to every tab (`set_plugin_instances`, always before the names). Creating, editing and
  deleting plugins, plugin-state changes, status text and action history go out on typed
  signals that `MainController.instantiate_analysis_tab` connects point to point. This replaced
  the string-dispatched `global_signal` / `data_plugin_controller_signal` bus that used to relay
  every call up through `MainController`; that bus is gone, so do not rebuild one, and never
  import another tab's modules.

- **Data plugins** (`poriscope/plugins/{datareaders,datawriters,eventfinders,
  eventfitters,eventloaders,filters,db_loaders,dbwriters,conditioningloaders}/`):
  algorithmic/IO plugins, each inheriting one of the `Meta*` ABCs in `poriscope/utils/`
  (`MetaReader`, `MetaFilter`, `MetaEventFinder`, `MetaEventFitter`, `MetaEventLoader`,
  `MetaWriter`, `MetaDatabaseLoader`, `MetaDatabaseWriter`, `MetaConditioningLoader`),
  which all ultimately inherit
  `BaseDataPlugin`. These are managed generically by `DataPluginController`/
  `DataPluginModel` (not per-plugin controllers) — instantiation, settings validation,
  renaming, and deletion of any data plugin goes through that one shared controller.

## Plugin discovery and instantiation

- `MainModel.populate_available_plugins()` walks `poriscope/plugins/` **and** the
  user plugin folder (`config.json`'s `User Plugin Folder`, by default
  `%LOCALAPPDATA%/Poriscope/user_plugins`; `main_app.py` appends it and its parent to `sys.path`),
  importing every `.py` file and keeping only classes matching the module's own
  filename that subclass one of the allowed `Meta*` base classes. A plugin is just a
  Python file dropped in the right subfolder — no registry/manifest to update.
- The GUI bases (`MetaController`, `MetaModel`, `MetaView` and the controls bases) use
  `QObjectABCMeta` (ABCMeta combined with the Qt metaclass) so abstract methods are enforced
  *and* the class stays a valid QObject/QWidget. One class serves both hierarchies, because
  PySide6 gives `QObject` and `QWidget` the same metaclass. The data-plugin bases are not
  QObjects: `BaseDataPlugin` is a plain `ABC`.
- `BaseDataPlugin.__init__` -> `apply_settings()` drives a fixed lifecycle:
  `_validate_param_types` -> `_validate_param_ranges` -> `_validate_settings` (subclass
  hook) -> `_finalize_initialization` (subclass hook). Settings are dicts of
  `{"Type":..., "Value":..., "Options":..., "Min":..., "Max":...}` per parameter
  (see `get_empty_settings()` docstring in `BaseDataPlugin`).
- Data plugins can depend on other data plugins (e.g. an event finder depends on a
  reader). This is tracked explicitly via `register_parent`/`register_dependent`
  (metaclass, key) pairs on `BaseDataPlugin`. `DataPluginController.delete_plugin` refuses
  to delete a plugin that still has dependents; a rename through `edit_plugin` is allowed
  and re-points every dependent at the new key (`_rename_plugin`).
- Every plugin instance is keyed by a globally-unique string (`get_key()`/`set_key()`);
  `DataPluginController` enforces uniqueness of that key across *all* metaclasses, not
  just within one.

## Where to add a new plugin

- New data plugin: **generate it, don't hand-write it.**
  `python scripts/new_plugin.py MetaEventFinder MyFinder` (or with no arguments, to be
  asked) writes a stub in the right folder that already passes ruff, mypy, pydoclint,
  the compliance suite and the schema check. `--list` shows the nine families, the
  `AnalysisTab` keyword and every shipped plugin, since the same command also produces a *variant* of an existing plugin
  (`--override <methods>`, bodies delegating to `super()`). Signatures and docstrings are
  copied verbatim from the base, which is what the compliance test's exact-equality
  comparison requires. Hand-writing one still works: pick the matching
  `plugins/<category>/` folder, subclass the matching `Meta*` base, implement its
  `__abstractmethods__`, and drop the file in. The *app* needs no registration.
- **The repository does.** A new data plugin file is not finished until it is in each of
  these; the first two fail the suite until it is:
  - `scripts/measure_duplication.py`'s family list for its folder
    (`test_every_plugin_and_widget_file_is_measured_or_excluded`), then
    `python scripts/measure_duplication.py --update` in the same commit, the reason in the
    commit message if the number rose;
  - its conformance recipe in `tests/unit/plugins/conformance/_recipes.py`, if it is a reader,
    filter, event finder, event fitter or conditioning loader: each of those families' dicts
    raises `KeyError` naming itself for a plugin without one (`READER_DATASET_BUILDERS`,
    `EVENT_FINDER_SETTINGS`, `EVENT_FITTER_SETTINGS`, `FILTER_SETTINGS`,
    `CONDITIONING_LOADER_BUILDERS`); writers and loaders are built generically and fail only on
    a setting with no default. A reader also takes
    `READER_EXTRA_SETTINGS` for a setting with no default, and any format-specific fuzz
    mutation in `MUTATIONS` (the shared ones follow `READER_DATASET_BUILDERS` automatically);
  - `poriscope/exposed.py`'s imports and `__all__`, so scripts can import it;
  - the user guide's list for its family (readers:
    `docs/source/utils/user_manuals/user_guide/raw_data_tab.rst`) and a
    `changelog.md` line. The autodoc page is generated (`docs/source/autodoc/` is gitignored).
- Draft a plugin outside the tree while a suite is running: `new_plugin.py ... --output-dir`
  writes anywhere, and plugin discovery imports every file in the package.
- **A general plugin with narrowing subclasses** (the ABF readers, 2026-10-09): the base is a
  usable plugin whose settings cover every variant of its format, and a subclass for one
  recording family fixes some of them by *deleting their keys* in `get_empty_settings`. There
  is no hidden or read-only setting in the dialog, so the base reads each such setting through
  a helper that falls back to a module-level defaults dict - one source for the dialog's
  default and the deleted key's value (`ABFReader._abf_setting`, `SETTING_DEFAULTS`). The
  subclass overrides only `get_empty_settings` and the file-set methods. `SingleBinaryDecoder`
  follows the same pattern (`_binary_setting`, `SETTING_DEFAULTS`) for its NI variant,
  `NIBinaryReader` (2026-11-11).
- **A new data-plugin family** is a closed list the repository keeps in about ten places;
  re-derive it with `git grep -l <an existing family's base>` before starting, since the list moves.
  On 2026-11-11 (`MetaConditioningLoader`) it was: `MainModel`'s allowed base classes
  (`main_model.py`); the Data menu's submenu and its load handler (`main_view.py`); `exposed.py`;
  `new_plugin.py`'s `FAMILIES`; the family list in `BaseDataPlugin`'s docstring; the compliance
  test's `META_CLASSES`, where the base must redeclare `BaseDataPlugin`'s abstract methods; the
  family lists in `check_mvc_boundary.py`, `check_plugin_module_level.py` and
  `measure_duplication.py`, and the `plugin-module-level` hook's `files:` pattern in
  `.pre-commit-config.yaml` (missed that day, added 2026-11-16); a conformance recipe dict and a family suite under
  `tests/unit/plugins/conformance/`; a backend docs page in its toctree; every sentence that counts
  the families (docs, `CLAUDE.md`, this skill); and the tests that pin the family set
  (`test_main_model`, `test_main_view`).
- New analysis tab: generate it too. `python scripts/new_plugin.py AnalysisTab MyTab`
  writes the Controller/Model/View triad and its controls panel under
  `poriscope/plugins/analysistabs/`, subclassing `MetaController`/`MetaModel`/`MetaView`.
  **Read [reference/analysis-tabs.md](reference/analysis-tabs.md) before building one**: what
  a tab needs beyond the generator and the frontend guide - data, Views, recording, workers,
  controls panels - with the cases that taught it.

## Saved files

Poriscope writes six kinds of file. A saved file breaks only at a major version (`DECISIONS.md`
2026-11-18; the general rule is lesson C17 in `planning-and-executing-changes`): a format number
changes only in a major release, a change within a major is additive, and a reader ignores what it
does not know. `tests/unit/test_saved_file_formats.py` pins the four numbers per major; add a row
there only when preparing a major release.

| File | Written by | Version | A reader of this major |
|---|---|---|---|
| Session and autosave (`plugin_history.json`) | `MainModel.save_session` | `SESSION_FORMAT_VERSION` in the file | ignores unknown keys; refuses another number, naming the writer; reads a file with no number as the 2.0 layout |
| Plot configuration | `MetaModel.save_plot_configuration` | `format` name and `PLOT_CONFIGURATION_FORMAT_VERSION` | ignores unknown keys; refuses another number, another tab's file and a file naming no format |
| Metadata database | `SQLiteDBWriter` | `PRAGMA user_version` = `SCHEMA_VERSION`, stamped when the schema is created | `SQLiteDBLoader` requires its core tables, ignores others, reads up to its number, refuses a newer one |
| Events database | `SQLiteEventWriter` | the same, with its own `SCHEMA_VERSION` | `SQLiteEventLoader` likewise; refuses a file with an `experiments` table as a metadata database |
| Save Filter file | `MetaSubsetTabModel.save_filters` | none, by decision: a hand-editable map of name to filter text | reads any map of strings |
| `config.json` | `MainModel` | none, by decision | read key by key, with defaults |

Both database writers refuse to add to a file with a newer number. A stamp says which version
*created* the file: a file from before 3.0 reads 0 and keeps 0 when a later writer adds to it.

A session names every plugin by its class, so **renaming or removing a shipped plugin class is a
break (major release only) and needs a row in `MainModel.RENAMED_PLUGIN_CLASSES`**, old name to the
class that now does its job: `load_session` swaps the name in either session layout and the
Controller says so on the status panel. No import alias (`DECISIONS.md` 2026-09-20). The test that
catches a rename without a row is `test_every_class_it_names_still_exists`
(`tests/unit/views/test_saved_state_replay.py`), over a real saved session. *Case:* 2026-11-19, the
two Chimera VC400 readers became `ChimeraReaderVC400`; without the map every 2.0 session holding
one would have lost the reader and each plugin that depends on it.

What 3.0's readers tolerate was probed on real files (`DECISIONS.md` 2026-11-18, "3.0's readers
ignore what a later minor adds"). A 3.x minor may add: a parameter with a default to a recorded
action (3.0 replays the call without it), a setting to a plugin, an empty value for a new setting
marked `"Optional": True`, a tab, a plugin class, a key at any level of a session or plot
configuration, and a column, table or index in either database. It must not: add a top-level session
key named `format` or an events-database table named `experiments` (3.0 reads either as another
kind of file); register a column for a table other than events, sublevels and experiments; put
anything but filter text in a Save Filter file; or make optional a setting that 3.0's plugin code
reads. 3.0 does not write an unknown session key back to its autosave, so per-tab state a minor
adds has to survive being dropped.

## Trap questions: check before designing

Each area below lists questions whose obvious answer has been wrong before. Before designing in that area,
answer each one fresh from the code, starting where it says, and put the answers with `file:line` in your
overview. Don't answer from this file, from memory or from a design document: the case note says what was
assumed, not what is true now.

Add a trap only with evidence: a design or claim that went wrong, with its case. No speculative entries.
When a correction shows a wrong assumption about the codebase, propose it as a trap for its area and ask
the user before adding it.

### Saved files

- **Can every release of this major still read the file after this change, and can this release read
  what they wrote?** Start at the file's reader (the table above) and at
  `tests/unit/test_saved_file_formats.py`; open a file the change writes with the oldest release of
  the major, not only with this tree.
  *Case:* 2026-11-18, the events loader refused any table it did not know, so the first table added
  in a minor release would have locked out every earlier release of that major; before that, three
  of the six files had been given version checks that each followed a different rule.

### Tabs, sessions and the action history

- **How many instances of this tab can exist, and what tears one down?**
  Start at `MainController.instantiate_analysis_tab` and every place `analysis_tabs` is cleared.
  *Case:* use cases assumed a second tab of the same type and a per-tab close.
- **For each session file: who writes it, when, and who reads it on load, and does that reader accept it?**
  Start at `MainModel.save_session` and `load_session`, and `MetaController.kept_actions`.
  *Case:* designs assumed the action history comes back with a loaded session.
- **Which tabs expose this mechanism to the user, as opposed to inheriting it from a base class?**
  Start at each tab's controls panel and its `handle_parameter_change` dispatch, not at the `Meta*` base.
  *Case:* a design wrote Undo for every tab; the logic is shared, but only one tab wires a control to it.
- **Does replaying an action record it again?**
  Start at `ReplaySequence._step` (`poriscope/utils/replay_sequence.py`), `MetaController.replay` (Undo) and
  `LogDecorator.register_action`, then follow `MetaController.record_action` into `update_tab_actions`.
  *Case:* a design note stated that replay bypasses the decorator; rollback reasoning was built on that.
- **Is this reset global to the tab, or scoped to a mode?**
  Read each tab's `_reset_actions` body, not the base docstring.
  *Case:* a design made every reset invalidate all earlier history; one tab's reset clears only the active
  mode's state.
- **Does a recorded method depend on anything not in its recorded arguments: a widget, or view state a
  widget sets?**
  Read the body of every method that is, or will be, decorated with `@register_action`, and the methods it
  calls on `self`. List every `self.` attribute it reads, and for each, find what sets it.
  *Case:* two recorded plot actions read the live selection mid-body, so replay applied whatever was
  selected at replay time (`DECISIONS.md` 2026-09-17, rule 5). After that was fixed, one tab's recorded
  reset still branched on a mode flag that the mode buttons set, which is not among its recorded arguments.
- **What does this Controller slot actually receive, and how is each argument built?**
  Start at the View method that emits the signal, and the helper that builds each argument.
  *Case:* a design said `RawDataController.start_eventfinding` loses the Timer limits; its time ranges are
  the limits, reshaped by `RawDataView._ranges_for_channel`.
- **Does this action chain reactively, or does the View drive it?**
  Start at the action's View handler. After its first request, does the View read the reply or loop, or
  does the Controller call the next View step?
  *Case:* a design generalised Metadata's View-driven overlay plot to every subset tab; the Clustering run
  is reactive and replays whole from its first Controller step.
- **Do the Controller's arguments carry intent or data?**
  Start at the slot's signature.
  *Case:* a fix list for recording on the Controller named only the matplotlib `Axes` argument; the same
  Metadata slots (`calculate_histogram_bins` and its siblings) also receive the plotted arrays.
- **Does replaying only the recorded calls reproduce the result? Run it, don't predict it.**
  Start at `tests/integration/flows/_triad.py` `build_triad`: capture the calls, replay them into a fresh
  tab, and compare the figure, the plot cache and the tab's bookkeeping.
  *Case:* a design predicted Metadata's plot would differ; it drew the same bars, but left the plot cache and
  the "already plotted" record empty.
