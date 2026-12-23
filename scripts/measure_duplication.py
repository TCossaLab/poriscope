# MIT License
#
# Copyright (c) 2025 TCossaLab
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
#
# Contributors:
# Kyle Briggs

"""
Measure byte-identical methods across the five-file analysis-tab families.

    python scripts/measure_duplication.py [--verbose] [--update] [--check]

Promoting a method to a shared base should delete its copies, and a copy that grows
back should be noticed. This counts byte-identical duplication per family so the
number is reproducible and can be ratcheted; the 2.0.0 refactor's figures were first
taken with a one-off script that was never committed and could not be re-derived.

**The rule, stated exactly, because the definition is the number.**

- Families of files that may copy from each other, enumerated explicitly below
  rather than globbed. A ``*controls.py`` glob is case-sensitive and silently misses
  ``eventAnalysisControls.py`` - 742 lines, 17% of that family. Every module under
  ``poriscope/plugins/`` and ``poriscope/views/widgets/`` is either in a family or in
  ``EXCLUDED`` with its reason, which a test checks, so a new file cannot go unmeasured.
- Within a family, every *module-level function* and every *method of a
  module-level class* is considered. Functions nested inside another function are
  not: their text is already contained in their parent's, so counting both would
  double-count the same lines.
- A function's text is ``ast.get_source_segment`` output with its indentation
  depth normalised away (see ``normalise``) and stripped.
  Note ``get_source_segment`` starts at the ``def`` line, so **decorators are not
  part of the compared text** - two methods with identical bodies but different
  decorators compare equal. That is deliberate: the body is what a promotion
  deletes.
- Two functions are duplicates when that text is byte-identical. A group counts
  only if the text appears in **more than one file** of the family; a file that
  repeats a body internally is not duplication across the family.
- Removable lines for a group = (files carrying it - 1) x its line count: what
  would be deleted by promoting one copy to a shared base.

This is a floor, not the whole prize. Byte identity cannot see a 195-line override
that differs in two lines, so a family can shrink by more than this measures.

**Byte identity is brittle in one direction, and it matters.** Editing a few
characters in *one* copy of a five-way duplicate drops that copy out of its group,
so the removable count falls by a whole copy's worth while nothing was
deduplicated - and the duplication is in fact worse, five near-identical bodies
instead of five identical ones. That is not hypothetical here: ``multiselect.py``
and ``multiselect_filter.py`` are ~90% duplicates where a fix demonstrably was
applied to only one of them. No similarity measure is needed to catch it, because
the two cases differ in a number already recorded: promoting a method to a shared
base **deletes** the copies, so ``functions`` falls too, while an edit into
divergence leaves it untouched. ``--check`` says so when it sees that shape.

Exits 1 under ``--check`` if the measurement disagrees with
``.duplication-baseline.json``, in **either** direction. Going up is a regression.
Going down is a win that has to be recorded in the same commit that earned it -
otherwise the baseline overstates the duplication left and the slack accrues
silently.

**A rise names the functions newly duplicated.** Beside its counts the baseline
records every function that is in a duplicate group, as ``file.py:Class.method``, and a
rise reports the ones that are not among them, because a rise usually means a copy to delete and
``--update`` would record it instead. The names are never compared, so renaming a
duplicated method does not fail the check.
"""

import argparse
import ast
import json
import sys
import textwrap
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Set, Tuple, Union

REPO_ROOT = Path(__file__).resolve().parent.parent

#: The measured families, enumerated rather than globbed and
#: given as repository-relative paths. Case matters in the analysis-tab controls
#: family: ``eventAnalysisControls.py`` is camelCase and does not match
#: ``*controls.py``, so a glob would silently drop 742 lines, 17% of it.
#:
#: The analysis-tab families came first; the data readers, event fitters and shared
#: widgets were added after a review found 772 removable lines sitting outside the
#: ratchet in exactly the families then being deduplicated.
#:
#: ``PeakFinder.py``, ``Basic_PeakFinder.py`` and ``NanoTrees.py`` are deliberately
#: absent from the fitters family, and listed in ``EXCLUDED`` below.
#:
#: ``*Model.py`` was added 2026-09-14, while computation was being moved into the
#: analysis-tab Models, which nothing measured - so every method landed there could be
#: duplicated invisibly, and one already was: ``load_events_by_id`` was byte-identical
#: between ``MetadataModel`` and ``ProteinModel``, 30 removable lines no gate had seen.
#: Check which instruments can still see the code about to move, and widen the scope
#: before the move rather than after it.
#:
#: The family carries an irreducible floor of **8 lines**: ``MetaModel._init`` is
#: abstract, so all five subclasses must define it and all five are ``pass``. Those
#: cannot be deduplicated without relaxing the ABC, a contract change nobody has
#: taken on. Recorded here so the residue does not read as unfinished
#: work.
#:
#: ``eventfinders`` was added 2026-09-19 for the same reason, ahead of work on the
#: event finders that no gate could otherwise see. It starts at **0 removable**,
#: which is the finding rather than an anticlimax - the two finders' shared code is a pair of *near*-copies
#: (``_get_baseline_stats`` at 88/85 lines differing in 24, ``_find_events_in_chunk``
#: at 72/69 differing in 13), and byte-identity cannot see those. What the entry buys
#: is the other direction: a step that lifts the shared histogram fit out of both
#: copies must not quietly add a duplicate somewhere else while doing it, and now it
#: cannot.
#:
#: Each family also holds the ``Meta*`` bases its files inherit from (added 2026-11-12).
#: Without them, a base method copied onto a single subclass had no identical twin in the
#: family, so it read as one more function rather than as duplication. Entering, they
#: brought base-to-base copies already present: abstract declarations repeated with the
#: same docstring in sibling bases (``validate_inputs``, several ``_init``), a floor like
#: ``MetaModel._init`` above, and two loader bases' shared ``get_empty_settings`` and
#: ``force_serial_channel_operations``, an accepted floor (``DECISIONS.md``).
#: ``BaseDataPlugin`` is left out: it underlies every data family, so it would sit in all of them.
#:
#: ``ThresholdBlockageFinder`` is in the family although it shares nothing today,
#: because a family is a set of files that *may* copy from each other, not a set that
#: currently does.
FAMILIES: Dict[str, Tuple[str, ...]] = {
    "*View.py": (
        "poriscope/plugins/analysistabs/ClusteringView.py",
        "poriscope/plugins/analysistabs/ConditioningView.py",
        "poriscope/plugins/analysistabs/EventAnalysisView.py",
        "poriscope/plugins/analysistabs/MetadataView.py",
        "poriscope/plugins/analysistabs/ProteinView.py",
        "poriscope/plugins/analysistabs/RawDataView.py",
        "poriscope/utils/MetaView.py",
        "poriscope/utils/MetaEventTabView.py",
        "poriscope/utils/MetaSubsetTabView.py",
    ),
    "*Controller.py": (
        "poriscope/plugins/analysistabs/ClusteringController.py",
        "poriscope/plugins/analysistabs/ConditioningController.py",
        "poriscope/plugins/analysistabs/EventAnalysisController.py",
        "poriscope/plugins/analysistabs/MetadataController.py",
        "poriscope/plugins/analysistabs/ProteinController.py",
        "poriscope/plugins/analysistabs/RawDataController.py",
        "poriscope/utils/MetaController.py",
        "poriscope/utils/MetaEventTabController.py",
        "poriscope/utils/MetaSubsetTabController.py",
    ),
    "*Model.py": (
        "poriscope/plugins/analysistabs/ClusteringModel.py",
        "poriscope/plugins/analysistabs/ConditioningModel.py",
        "poriscope/plugins/analysistabs/EventAnalysisModel.py",
        "poriscope/plugins/analysistabs/MetadataModel.py",
        "poriscope/plugins/analysistabs/ProteinModel.py",
        "poriscope/plugins/analysistabs/RawDataModel.py",
        "poriscope/utils/MetaModel.py",
        "poriscope/utils/MetaSubsetTabModel.py",
    ),
    "*controls.py": (
        "poriscope/plugins/analysistabs/utils/clusteringcontrols.py",
        "poriscope/plugins/analysistabs/utils/conditioningcontrols.py",
        "poriscope/plugins/analysistabs/utils/eventAnalysisControls.py",
        "poriscope/plugins/analysistabs/utils/metadatacontrols.py",
        "poriscope/plugins/analysistabs/utils/proteincontrols.py",
        "poriscope/plugins/analysistabs/utils/rawdatacontrols.py",
        "poriscope/utils/MetaControls.py",
        "poriscope/utils/MetaEventTabControls.py",
        "poriscope/utils/MetaSubsetTabControls.py",
    ),
    "eventfitters": (
        "poriscope/plugins/eventfitters/ClassicCUSUM.py",
        "poriscope/plugins/eventfitters/CUSUM.py",
        "poriscope/plugins/eventfitters/IntraCUSUM.py",
        "poriscope/plugins/eventfitters/NoFitter.py",
        "poriscope/utils/MetaEventFitter.py",
    ),
    "eventfinders": (
        "poriscope/plugins/eventfinders/BoundedBlockageFinder.py",
        "poriscope/plugins/eventfinders/ClassicBlockageFinder.py",
        "poriscope/plugins/eventfinders/ThresholdBlockageFinder.py",
        "poriscope/utils/MetaEventFinder.py",
    ),
    "datareaders": (
        "poriscope/plugins/datareaders/ABFReader.py",
        "poriscope/plugins/datareaders/BinaryReader1X.py",
        "poriscope/plugins/datareaders/ChimeraReaderVC400.py",
        "poriscope/plugins/datareaders/ChimeraReaderVC100.py",
        "poriscope/plugins/datareaders/LegacyElementsReader.py",
        "poriscope/plugins/datareaders/NIBinaryReader.py",
        "poriscope/plugins/datareaders/SingleBinaryDecoder.py",
        "poriscope/plugins/datareaders/TCossaLabABFReader.py",
        "poriscope/utils/MetaReader.py",
    ),
    "views/widgets": (
        "poriscope/views/widgets/add_subset_filter_dialog.py",
        "poriscope/views/widgets/base_widgets/base_subset_filter_dialog.py",
        "poriscope/views/widgets/clustering_settings_widget.py",
        "poriscope/views/widgets/dict_dialog_widget.py",
        "poriscope/views/widgets/dropdown_selection_widget.py",
        "poriscope/views/widgets/edit_subset_filter_dialog.py",
        "poriscope/views/widgets/icon_menu_widget.py",
        "poriscope/views/widgets/multiselect.py",
        "poriscope/views/widgets/multiselect_base.py",
        "poriscope/views/widgets/multiselect_filter.py",
        "poriscope/views/widgets/SelectionTree.py",
        "poriscope/views/widgets/text_menu_widget.py",
        "poriscope/views/widgets/time_widget.py",
        "poriscope/views/widgets/validators/numeric_validation.py",
        "poriscope/views/widgets/walkthrough.py",
        "poriscope/views/widgets/walkthrough_mixin.py",
    ),
    # Added 2026-09-27 with the completeness check. The two filters share
    # close_resources and reset_channel byte for byte, 16 removable lines on entry;
    # 0 since both moved onto the bases in 3.0.
    # Added with its first plugin, so nothing can be duplicated yet.
    "conditioningloaders": (
        "poriscope/plugins/conditioningloaders/NIConditioningLoader.py",
        "poriscope/utils/MetaConditioningLoader.py",
    ),
    "filters": (
        "poriscope/plugins/filters/BesselFilter.py",
        "poriscope/plugins/filters/WaveletFilter.py",
        "poriscope/utils/MetaFilter.py",
    ),
    # One family across five directories: each holds a single SQLite plugin, and
    # these are the files likely to copy from each other. 0 removable on entry.
    "SQLite plugins": (
        "poriscope/plugins/datawriters/SQLiteEventWriter.py",
        "poriscope/plugins/db_loaders/SQLiteDBLoader.py",
        "poriscope/plugins/db_loaders/SQLitePeakDBLoader.py",
        "poriscope/plugins/dbwriters/SQLiteDBWriter.py",
        "poriscope/plugins/eventloaders/SQLiteEventLoader.py",
        "poriscope/utils/MetaDatabaseLoader.py",
        "poriscope/utils/MetaDatabaseWriter.py",
        "poriscope/utils/MetaEventLoader.py",
        "poriscope/utils/MetaWriter.py",
    ),
}

#: Modules under the measured trees that are deliberately not measured, with the reason.
#: Everything else there must be in a family.
EXCLUDED: Dict[str, str] = {
    "poriscope/plugins/eventfitters/PeakFinder.py": (
        "owner-held: its logic is another developer's under standing policy, so a "
        "ratchet over it would fail on their commits and gate work that is not ours"
    ),
    "poriscope/plugins/eventfitters/Basic_PeakFinder.py": "owner-held, as PeakFinder",
    "poriscope/plugins/eventfitters/NanoTrees.py": (
        "left out with the two PeakFinders; no longer owner-held, so it can be "
        "measured once it is reworked"
    ),
}

BASELINE_PATH = REPO_ROOT / ".duplication-baseline.json"

#: The baseline key listing, per family, every function in a duplicate group as
#: ``file.py:Class.method`` - the file too, since a module-level function or a class
#: name can repeat across files. It is read only to name what a rise added, never
#: compared.
DUPLICATED_KEY = "duplicated_functions"

#: One family's baseline entry: its counts, plus the names under ``DUPLICATED_KEY``.
BaselineEntry = Dict[str, Union[int, List[str]]]

FUNCTION_NODES = (ast.FunctionDef, ast.AsyncFunctionDef)


def display(path: Path) -> str:
    """
    Render a path for the report, relative to the repository root where possible.

    :param path: the path to render
    :type path: Path
    :return: a repository-relative path, or the path unchanged if it lies outside
    :rtype: str
    """
    try:
        return path.resolve().relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return str(path)


def normalise(segment: str) -> str:
    """
    Strip a function's source down to a form that ignores its indentation depth.

    ``textwrap.dedent`` alone is not enough here. ``ast.get_source_segment``
    starts at the ``def`` token rather than at the start of its line, so the first
    line of a method carries no leading whitespace while its body carries the
    class indent. The common prefix across those lines is therefore ``""`` and
    dedent does nothing, leaving a method and an identically-bodied module-level
    function comparing unequal.

    Dedenting everything *after* the first line fixes that while preserving the
    body's internal structure.

    :param segment: the raw source segment for one function
    :type segment: str
    :return: the segment with its indentation depth normalised away
    :rtype: str
    """
    head, newline, tail = segment.partition("\n")
    if not newline:
        return head.strip()
    return (head.strip() + newline + textwrap.dedent(tail)).strip()


def collect_functions(source: str, filename: str) -> List[Tuple[str, str]]:
    """
    Collect every module-level function and method of a module-level class.

    Functions nested inside another function are deliberately skipped, because
    their source is already part of their parent's and counting both would
    double-count the same lines.

    :param source: the file's text
    :type source: str
    :param filename: the name to attribute syntax errors to
    :type filename: str
    :return: one (qualified name, dedented source text) pair per function
    :rtype: List[Tuple[str, str]]
    :raises SyntaxError: if the source cannot be parsed
    """
    tree = ast.parse(source, filename=filename)

    found: List[Tuple[str, ast.AST]] = []
    for node in tree.body:
        if isinstance(node, FUNCTION_NODES):
            found.append((node.name, node))
        elif isinstance(node, ast.ClassDef):
            for child in node.body:
                if isinstance(child, FUNCTION_NODES):
                    found.append((f"{node.name}.{child.name}", child))

    collected: List[Tuple[str, str]] = []
    for name, node in found:
        segment = ast.get_source_segment(source, node)
        if segment is None:
            continue
        collected.append((name, normalise(segment)))
    return collected


def measure_family(files: List[Path]) -> Dict[str, object]:
    """
    Measure duplicate function bodies across one family's files.

    :param files: the family's files, already resolved
    :type files: List[Path]
    :return: the family's counts plus its duplicate groups, largest first
    :rtype: Dict[str, object]
    :raises SyntaxError: if any of the files cannot be parsed
    """
    #: text -> {file display name -> the names it appears under in that file}
    by_text: Dict[str, Dict[str, List[str]]] = defaultdict(lambda: defaultdict(list))
    total_functions = 0

    for path in files:
        name = display(path)
        for func_name, text in collect_functions(
            path.read_text(encoding="utf-8"), name
        ):
            total_functions += 1
            by_text[text][name].append(func_name)

    groups = []
    for text, per_file in by_text.items():
        if len(per_file) < 2:
            continue
        lines = len(text.splitlines())
        groups.append(
            {
                "names": sorted({n for names in per_file.values() for n in names}),
                "locations": sorted(
                    f"{Path(file).name}:{n}"
                    for file, names in per_file.items()
                    for n in names
                ),
                "files": len(per_file),
                "lines": lines,
                "removable": (len(per_file) - 1) * lines,
            }
        )
    groups.sort(key=lambda g: (-int(g["removable"]), g["names"][0]))

    return {
        "files": len(files),
        "functions": total_functions,
        "identical_bodies": len(groups),
        "removable_lines": sum(int(g["removable"]) for g in groups),
        "groups": groups,
    }


def measure() -> Dict[str, Dict[str, object]]:
    """
    Measure every family.

    :return: one entry per family, keyed by the family's glob-style label
    :rtype: Dict[str, Dict[str, object]]
    :raises FileNotFoundError: if a file named in FAMILIES does not exist
    """
    results: Dict[str, Dict[str, object]] = {}
    for family, names in FAMILIES.items():
        files = [REPO_ROOT / name for name in names]
        for path in files:
            if not path.is_file():
                raise FileNotFoundError(
                    f"{display(path)} is named in FAMILIES but does not exist; "
                    f"the family list is deliberately explicit, so update it"
                )
        results[family] = measure_family(files)
    return results


def to_baseline(results: Dict[str, Dict[str, object]]) -> Dict[str, BaselineEntry]:
    """
    Reduce a measurement to the counts and names the baseline file records.

    Each group's line counts are left out: they are useful to read and useless to
    diff. The names of the duplicated functions are kept so that a rise can say which
    functions were newly copied; they are never compared, so a rename churns nothing.

    :param results: a full measurement
    :type results: Dict[str, Dict[str, object]]
    :return: per-family counts, plus the names of the family's duplicated functions
    :rtype: Dict[str, BaselineEntry]
    """
    baseline: Dict[str, BaselineEntry] = {}
    for family, data in results.items():
        groups: List[Dict[str, object]] = data["groups"]  # type: ignore[assignment]
        baseline[family] = {
            "files": int(data["files"]),
            "functions": int(data["functions"]),
            "identical_bodies": int(data["identical_bodies"]),
            "removable_lines": int(data["removable_lines"]),
            DUPLICATED_KEY: sorted(
                {str(at) for group in groups for at in group["locations"]}  # type: ignore[attr-defined]
            ),
        }
    return baseline


def load_baseline() -> Dict[str, BaselineEntry]:
    """
    Read the checked-in baseline.

    :return: the recorded per-family counts and duplicated-function names
    :rtype: Dict[str, BaselineEntry]
    :raises FileNotFoundError: if the baseline has not been written yet
    """
    if not BASELINE_PATH.is_file():
        raise FileNotFoundError(
            f"{display(BASELINE_PATH)} does not exist; run this script with --update"
        )
    loaded: Dict[str, BaselineEntry] = json.loads(
        BASELINE_PATH.read_text(encoding="utf-8")
    )
    return loaded


def counts(entry: BaselineEntry) -> Dict[str, int]:
    """
    The counts in one family's baseline entry, without the duplicated-function names.

    :param entry: one family's entry, measured or recorded
    :type entry: BaselineEntry
    :return: the entry's integer counts
    :rtype: Dict[str, int]
    """
    return {key: value for key, value in entry.items() if isinstance(value, int)}


def duplicated_names(entry: BaselineEntry) -> Set[str]:
    """
    The names of the duplicated functions one family's entry records.

    :param entry: one family's entry, measured or recorded
    :type entry: BaselineEntry
    :return: the names, empty if the entry records none
    :rtype: Set[str]
    """
    names = entry.get(DUPLICATED_KEY)
    return set(names) if isinstance(names, list) else set()


def compare(
    current: Dict[str, BaselineEntry], baseline: Dict[str, BaselineEntry]
) -> List[str]:
    """
    Report every way the current measurement disagrees with the baseline.

    Only the counts are compared. The duplicated-function names serve to name what a
    rise added (see ``_newly_duplicated``).

    :param current: the measurement just taken
    :type current: Dict[str, BaselineEntry]
    :param baseline: the checked-in counts and names
    :type baseline: Dict[str, BaselineEntry]
    :return: one human-readable message per disagreement, empty if they match
    :rtype: List[str]
    """
    problems = []
    for family in sorted(set(current) | set(baseline)):
        if family not in baseline:
            problems.append(f"{family}: measured but absent from the baseline")
            continue
        if family not in current:
            problems.append(f"{family}: in the baseline but no longer measured")
            continue
        now_counts = counts(current[family])
        was_counts = counts(baseline[family])
        for key in sorted(set(now_counts) | set(was_counts)):
            was = was_counts.get(key)
            now = now_counts.get(key)
            if was == now:
                continue
            if was is None or now is None:
                problems.append(f"{family}.{key}: baseline {was!r}, measured {now!r}")
            elif key in ("functions", "files"):
                # Neither count is itself duplication: adding an ordinary method, or
                # a file to the family's list, raises it, and deleting one lowers it.
                # Both are still checked exactly - `_divergence_warning` reads the
                # function count to tell a promotion from a copy edited into
                # divergence - so say what moved.
                direction = "gained" if now > was else "lost"
                problems.append(
                    f"{family}.{key}: {was} -> {now}, the family {direction} {key} "
                    f"- expected when a method or file is added or removed; rerun "
                    f"with --update in the same commit to record it"
                )
            elif now > was:
                problems.append(
                    f"{family}.{key}: rose from {was} to {now} - duplication was added"
                )
            else:
                problems.append(
                    f"{family}.{key}: fell from {was} to {now} - record the win by "
                    f"rerunning with --update in the same commit"
                )

        problems.extend(_divergence_warning(family, now_counts, was_counts))
        problems.extend(
            _newly_duplicated(
                family,
                now_counts,
                was_counts,
                duplicated_names(current[family]) - duplicated_names(baseline[family]),
            )
        )
    return problems


def _divergence_warning(
    family: str, now: Dict[str, int], was: Dict[str, int]
) -> List[str]:
    """
    Warn when removable lines fell but no function was actually deleted.

    Byte identity is brittle in one direction: editing a few characters in *one*
    copy of a five-way duplicate drops that copy out of its group, so the removable
    count falls by a whole copy's worth while nothing was deduplicated. The
    duplication is in fact worse - five near-identical bodies instead of five
    identical ones - and this repository has form for it, ``multiselect.py`` and
    ``multiselect_filter.py`` being ~90% duplicates where a fix demonstrably was
    applied to only one.

    The two cases are distinguishable without any similarity measure: promoting a
    method to a shared base **deletes** the copies, so the function count falls too.
    An edit into divergence leaves it untouched.

    :param family: the family being reported on
    :type family: str
    :param now: the family's counts just measured
    :type now: Dict[str, int]
    :param was: the family's checked-in counts
    :type was: Dict[str, int]
    :return: at most one warning, empty if the shape does not match
    :rtype: List[str]
    """
    removable_fell = now.get("removable_lines", 0) < was.get("removable_lines", 0)
    functions_fell = now.get("functions", 0) < was.get("functions", 0)
    if removable_fell and not functions_fell:
        return [
            f"{family}: removable lines fell but no function was deleted. A real "
            f"promotion removes the copies, so `functions` falls too. Check that a "
            f"copy was not simply edited into divergence before running --update - "
            f"that reads as progress here while making the duplication worse."
        ]
    return []


def _newly_duplicated(
    family: str, now: Dict[str, int], was: Dict[str, int], new_names: Set[str]
) -> List[str]:
    """
    Name the functions a rise in duplication added, and say what to do about them.

    A rise usually means a method was copied rather than shared, and ``--update``
    would record the copy as the new baseline - the one outcome the ratchet exists to
    prevent. The new names are the duplicated functions the baseline does not list.
    None are found when the copy coincides with a rename of an existing duplicate, so
    the message then points at ``--verbose``.

    :param family: the family being reported on
    :type family: str
    :param now: the family's counts just measured
    :type now: Dict[str, int]
    :param was: the family's checked-in counts
    :type was: Dict[str, int]
    :param new_names: the duplicated functions measured but not in the baseline
    :type new_names: Set[str]
    :return: at most one message, empty unless duplication rose
    :rtype: List[str]
    """
    rose = any(
        now.get(key, 0) > was.get(key, 0)
        for key in ("identical_bodies", "removable_lines")
    )
    if not rose:
        return []
    if new_names:
        named = f"newly duplicated: {', '.join(sorted(new_names))}"
    else:
        named = (
            "run `python scripts/measure_duplication.py --verbose` to list its "
            "duplicate groups"
        )
    return [
        f"{family}: {named}. A rise usually means a copy to remove - promote it to a "
        f"shared base or delete it. Rerun --update only if the duplication is "
        f"intentional."
    ]


def report(results: Dict[str, Dict[str, object]], verbose: bool) -> None:
    """
    Print the measurement as a table, optionally with each duplicate group.

    :param results: a full measurement
    :type results: Dict[str, Dict[str, object]]
    :param verbose: whether to list the duplicate groups under each family
    :type verbose: bool
    :return: None
    :rtype: None
    """
    header = (
        f"{'family':<16}{'files':>7}{'functions':>11}{'identical':>11}{'removable':>11}"
    )
    print(header)
    print("-" * len(header))

    totals = [0, 0, 0, 0]
    for family, data in results.items():
        row = [
            int(data["files"]),
            int(data["functions"]),
            int(data["identical_bodies"]),
            int(data["removable_lines"]),
        ]
        totals = [a + b for a, b in zip(totals, row, strict=True)]
        print(f"{family:<16}{row[0]:>7}{row[1]:>11}{row[2]:>11}{row[3]:>11}")

        if verbose:
            groups: List[Dict[str, object]] = data["groups"]  # type: ignore[assignment]
            for group in groups:
                names = ", ".join(str(n) for n in group["names"])  # type: ignore[union-attr]
                print(
                    f"    {group['removable']:>4} removable "
                    f"({group['lines']} lines x {group['files']} files)  {names}"
                )

    print("-" * len(header))
    print(f"{'total':<16}{totals[0]:>7}{totals[1]:>11}{totals[2]:>11}{totals[3]:>11}")


def main(argv: List[str]) -> int:
    """
    Measure the families and report, update the baseline, or check against it.

    :param argv: command-line arguments, excluding the program name
    :type argv: List[str]
    :return: 0 on success, 1 if --check found a disagreement or a file is missing
    :rtype: int
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="list every duplicate group, largest first",
    )
    parser.add_argument(
        "--update",
        action="store_true",
        help="write the measurement to .duplication-baseline.json",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="exit 1 if the measurement disagrees with the baseline",
    )
    args = parser.parse_args(argv)

    try:
        results = measure()
    except (FileNotFoundError, SyntaxError, OSError) as exc:
        print(f"Measurement failed: {exc}", file=sys.stderr)
        return 1

    report(results, args.verbose)

    if args.update:
        BASELINE_PATH.write_text(
            json.dumps(to_baseline(results), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        print(f"\nWrote {display(BASELINE_PATH)}.")

    if args.check:
        try:
            baseline = load_baseline()
        except (FileNotFoundError, ValueError) as exc:
            print(f"\nBaseline could not be read: {exc}", file=sys.stderr)
            return 1
        problems = compare(to_baseline(results), baseline)
        if problems:
            print(f"\n{len(problems)} disagreement(s) with the baseline:")
            for problem in problems:
                print(f"       {problem}")
            return 1
        print("\nMatches the baseline.")

    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
