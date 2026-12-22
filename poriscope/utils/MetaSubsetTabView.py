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
# Alejandra Carolina González González
# Kyle Briggs

import bisect
import copy
import logging
import os
import re
from abc import abstractmethod
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import numpy.typing as npt
import pandas as pd
from matplotlib.axes import Axes
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QCheckBox, QDialog, QFileDialog, QMessageBox

from poriscope.utils.LogDecorator import log
from poriscope.utils.MetaControls import MetaControls
from poriscope.utils.MetaSubsetTabControls import MetaSubsetTabControls
from poriscope.utils.MetaView import MetaView
from poriscope.utils.ReplayGuard import forbid_while_replaying
from poriscope.utils.scatter_palette import (
    SCATTER_POINT_SIZE,
    draw_scatter_legend,
    next_scatter_color,
)
from poriscope.views.widgets.add_subset_filter_dialog import AddSubsetFilterDialog
from poriscope.views.widgets.edit_subset_filter_dialog import EditSubsetFilterDialog
from poriscope.views.widgets.multiselect import MultiSelectComboBox
from poriscope.views.widgets.SelectionTree import SelectionTree


class MetaSubsetTabView(MetaView):
    """
    Shared base for the Views of the two subset-filtering analysis tabs.

    ``MetadataView`` and ``ProteinView`` both drive a tab whose data comes from a
    ``MetaDatabaseLoader``: the user picks an experiment and channels from a
    selection tree, builds a named subset filter over the queried columns, and plots
    or exports the rows that come back. The two were written by copy-paste and
    carried fifteen methods verbatim between them; this base holds that shared half
    so there is one copy to fix.

    What a subclass inherits:

    - **Query state.** ``set_query``, ``set_event_query`` and ``set_experiment_id``
      receive the SQL and the scope the Controller
      resolved, and optionally echo it to the status panel.
    - **Subset filters.** ``subset_filters`` is the store, and
      ``commit_filter``/``get_subset_filters`` are how the Controller reaches it -
      it asks rather than assigning into the dict (``DECISIONS.md``, 2026-09-13).
      ``_delete_filter``, ``replace_filter_item``, ``update_filter_name``,
      ``restore_subset_filters`` and ``on_raw_filter_validated`` keep the filter
      combobox in step with it, reaching the combobox through ``_subset_controls``,
      and ``_delete_filter_by_name`` and ``_show_filter_info_dialog`` are the
      combobox's own entry points into that set. ``_show_add_filter_dialog`` and
      ``show_edit_filter_dialog`` open the two filter dialogs and validate what they
      return, through ``_reject_non_select_raw_filter`` and the Controller;
      ``_save_filter`` and ``_load_filter`` write the filters to and read them back
      from a JSON file.
    - **Experiment selection.** ``show_selection_tree`` and
      ``request_experiment_structure`` drive the ``SelectionTree`` dialog and remember
      what was chosen per loader.
    - **The selected filters.** ``get_selected_filters`` reads the filter combobox
      through ``_subset_controls``, the property each tab implements below.
    - **The filtered event_id cache.** ``_rebuild_event_id_cache`` queries every
      event_id matching the current filter and scope, sorted, and keeps the four
      ``current_*``/``filtered_event_ids`` values the staleness checks compare.
    - **Event navigation.** ``_shift_range_and_update_plot`` steps the Event ID
      through that cache, wrapping at both ends, and re-plots through
      ``_replot_after_shift``; ``_snap_to_filtered`` finds where a plot of an entered
      Event ID starts.
    - **Event plots' clicks.** ``_resolve_events`` refuses a scope events cannot be
      plotted from (``_refuse_scope``), builds the cache, snaps the Event ID and names
      the events, which the tab's request then records.

    What a subclass owes it:

    - **Its own** ``logger = logging.getLogger(__name__)``, so that records made by
      the methods it defines itself stay attributed to its own module. Methods defined
      *here* log under this module, which is the convention ``MetaView`` already
      follows for its shared code.
    - **``_subset_controls``**, a one-line property returning whatever name the tab
      holds its controls panel under, so the shared methods here can reach it.
    - **``_replot_after_shift``**, which re-plots after navigation in whichever
      display the tab is showing.
    - **The five abstract methods ``MetaView`` declares**, unchanged - this base
      implements none of them.

    ``subset_filters`` lives here rather than on a Model, and the test is who reads it:
    no Model does - query construction takes a single filter's *text* as an argument -
    while sixteen reads on this side need it inside the same call, the eleven
    ``get_selected_filters`` on the plot paths among them. Moving it would install a
    field nothing below reads and turn those sixteen into round trips. See
    ``DECISIONS.md``, 2026-09-13, which also records what was rejected.

    :ivar logger: the module logger the shared methods below log under
    :ivar subset_filters: named subset filters, filter name to SQL WHERE clause
    :ivar selected_experiment_and_channels_by_loader: per-loader selection tree state
    """

    #: Asks the Controller for a loader's experiment-and-channel structure. The loader
    #: key is carried so the answer can be filed under it, which is what the bus used
    #: its ``ret_args`` for.
    experiment_structure_requested = Signal(str)

    #: Asks the Controller to validate an assisted subset filter: the loader's key,
    #: the filter expression, and which intent the answer serves
    #: (``validate_new_filter`` or ``validate_edited_filter``). The Controller calls the
    #: loader itself and invokes ``relay_query``, so a filter naming a column the
    #: database does not have is *reported* rather than vanishing with a log line.
    #:
    #: The columns the throwaway validation query selects are resolved by the
    #: Controller, not carried here - see ``MetaSubsetTabController.validate_filter``.
    #:
    #: It carries the filter's name and, on an edit, the name it replaces, rather than
    #: parking them on the widget until the answer returns. Anything held between asking
    #: and being answered is a value the next request can read by mistake.
    filter_validation_requested = Signal(str, str, str, str, object)

    #: The same for a raw filter, which is a complete SELECT the loader checks with
    #: ``validate_filter_query`` rather than building a query around. The answer
    #: arrives through ``on_raw_filter_validated``, carrying the same context back.
    raw_filter_validation_requested = Signal(str, str, str, object)

    #: Asks for the ``event_id`` values a subset holds, so the navigation cache can be
    #: rebuilt: the loader's key, the filter (``None`` for all rows) and the
    #: experiment/channel scope. The answer arrives through ``set_event_id_rows``.
    #:
    #: All five callers consume only the ``bool`` return and read ``filtered_event_ids``
    #: a statement later, which is what lets this be a request at all: clearing the
    #: answer, asking and reading it back leaves every one of them untouched.
    event_id_cache_requested = Signal(str, object, object, str)

    #: Asks for a saved filter file to be read: the path the user chose and the
    #: loader its filters will be validated against. Answered through
    #: ``set_loaded_filters``, or not at all if the file could not be read.
    filters_load_requested = Signal(str, str)

    #: Asks for the current filters to be written to the path the user chose.
    #: Fire and forget - a failure is reported on the status panel rather than
    #: answered.
    filters_save_requested = Signal(str, object)

    logger = logging.getLogger(__name__)

    #: Opacity of both tabs' 2D scatter points. Metadata's 3D scatter does not use it and
    #: keeps matplotlib's default opacity.
    SCATTER_ALPHA = 0.5

    #: Where the Controller leaves the ``event_id`` rows :py:meth:`_rebuild_event_id_cache`
    #: asked for, to be read back on the next statement over the direct connection.
    #: ``None`` means no answer was handed over - the query could not be run, and the
    #: Controller has said why; an empty frame means it ran and matched nothing.
    event_id_rows: Optional[pd.DataFrame]

    #: Assigned in each subclass's ``_init``, identically in both tabs today. The
    #: annotation moves here with the methods that read it; the assignment stays with
    #: the subclass, since ``MetaView`` gives this base no ``_init`` of its own.
    #: The four ``current_*``/``filtered_event_ids`` values are the filter-aware event
    #: navigation cache, rebuilt when the filter or the scope changes.
    current_channel: Optional[int]
    current_experiment: Optional[str]
    current_sql_filter: Optional[str]
    filtered_event_ids: List[int]
    #: Every experiment and channel each loader holds, as the selection tree shows
    #: them; filled by the controller's experiment-structure answer. Both subset tabs
    #: create it in ``_init``; declared here because the shared controller writes it.
    available_experiment_and_channels_by_loader: Dict[str, Dict[str, List[str]]]
    selected_experiment_and_channels_by_loader: Dict[str, Dict[str, List[str]]]
    subset_filters: Dict[str, str]

    #: Set by their own setters rather than in ``_init``, in both tabs today.
    #: Declared here without a value so the contract is visible and mypy can see it,
    #: while reading one before its setter has run stays the AttributeError it is now.
    experiment_id: Optional[int]
    event_query: str
    query: str
    selection_tree: SelectionTree
    table_name: str
    units: Dict[str, str]

    def _connect_control_signals(self, controls: MetaControls) -> None:
        """
        Connect the two filter signals only a subset tab's controls panel carries.

        ``MetaView._set_control_area`` wires the four every panel has; these two are
        declared on ``MetaSubsetTabControls`` and so belong to the subset tabs alone.
        The parameter keeps ``MetaView``'s type, as an override must; a subset tab's
        ``_build_controls`` always returns a ``MetaSubsetTabControls``, and anything
        else is refused rather than left without its filter signals.

        :param controls: the panel just built by ``_build_controls``
        :type controls: MetaControls
        :raises TypeError: if the panel is not a ``MetaSubsetTabControls``
        """
        if not isinstance(controls, MetaSubsetTabControls):
            raise TypeError(
                f"{type(self).__name__} needs a MetaSubsetTabControls panel, "
                f"got {type(controls).__name__}"
            )
        controls.edit_filter_requested.connect(self.show_edit_filter_dialog)
        controls.delete_filter_requested.connect(self._delete_filter_by_name)

    @log(logger=logger)
    def set_event_id_rows(self, rows: Optional[pd.DataFrame]) -> None:
        """
        Receive the ``event_id`` rows the filtered-event cache asked for.

        Called by ``MetaSubsetTabController.load_event_id_cache`` only once the query
        has run, so an ``event_id_rows`` still ``None`` means "that did not happen"
        rather than "the previous answer still stands".

        :param rows: the rows the loader returned
        :type rows: Optional[pd.DataFrame]
        :return: None
        :rtype: None
        """
        self.event_id_rows = rows

    @log(logger=logger)
    def _delete_filter(self, name: str) -> None:
        """
        Remove a named subset filter and take its row out of the combobox.

        Promoted from both subset tabs, and **no longer abstract**. The reason
        recorded for its abstractness - that each tab rebuilds its own filter
        widgets - was true only because each reached its panel under its own name;
        the two bodies were otherwise identical, and ``_subset_controls`` is what
        that reason reduced to.

        :param name: the filter to remove
        :type name: str
        :return: None
        :rtype: None
        """
        self.subset_filters.pop(name, None)

        list_widget = self._subset_controls.filter_comboBox.listWidget
        for i in reversed(range(list_widget.count())):
            widget = list_widget.itemWidget(list_widget.item(i))
            if widget:
                checkbox = widget.findChild(QCheckBox)
                if checkbox and checkbox.text() == name:
                    list_widget.takeItem(i)
                    break

        self._subset_controls.filter_comboBox.refreshDisplayText()

    @log(logger=logger)
    def commit_filter(
        self, name: str, filter_text: Optional[str], old_name: Optional[str] = None
    ) -> None:
        """
        Store a validated subset filter under ``name``, replacing ``old_name`` if given.

        The Controller used to do this by assigning into ``subset_filters``
        directly - three sites in ``relay_query``, plus a fourth reading the dict
        back in ``get_session_state``. The dict stays here, because nothing in the
        Model reads it and sixteen reads on this side need it synchronously
        (``DECISIONS.md``, 2026-09-13); what changes is that the Controller asks
        rather than mutates.

        Only the dict is touched. The combobox is a separate step, because the two
        commit paths update it differently - an added filter goes through
        ``replace_filter_item`` and an edited one through ``update_filter_name``.

        :param name: the name to store the filter under, suffix already applied
        :type name: str
        :param filter_text: the filter expression; None and "" both store ""
        :type filter_text: Optional[str]
        :param old_name: on an edit, the name being replaced; None when adding
        :type old_name: Optional[str]
        :return: None
        :rtype: None
        """
        if old_name is not None:
            self.subset_filters.pop(old_name, None)
        self.subset_filters[name] = filter_text or ""

    @log(logger=logger)
    def get_subset_filters(self) -> Dict[str, str]:
        """
        A copy of this tab's named subset filters.

        A copy rather than the live dict, because the caller is the session-state
        serializer and the filters go on changing after it has taken its snapshot.

        :return: filter name to SQL WHERE clause
        :rtype: Dict[str, str]
        """
        return dict(self.subset_filters)

    @log(logger=logger)
    def restore_subset_filters(self, filters: Dict[str, str]) -> None:
        """
        Restore subset filters captured in a saved session.

        Unlike ``_load_filter``, this does not re-validate the filters against a
        database loader, since they were already valid when the session was saved.

        One copy for both subset tabs, reached through ``_subset_controls`` rather than
        each tab's own name for its panel - which is the whole of what the two copies
        used to differ by.

        :param filters: Mapping of filter name to filter expression to restore.
        :type filters: Dict[str, str]
        :return: None
        :rtype: None
        """
        combo = self._subset_controls.filter_comboBox
        for name, filter_text in filters.items():
            if name in self.subset_filters:
                self.logger.warning(
                    f"Filter '{name}' already exists; skipping restore of duplicate."
                )
                continue
            self.subset_filters[name] = filter_text
            combo.addItem(name)
            combo.selectItem(name, select=True)
        combo.refreshDisplayText()

    @log(logger=logger)
    def replace_filter_item(self, name: str) -> None:
        """
        Remove any existing filter item with the same name and add the new one.

        Promoted from both subset tabs, whose copies differed only in the name each
        held its controls panel under.

        :param name: The name of the filter to (re)add.
        :type name: str
        :return: None
        :rtype: None
        """
        list_widget = self._subset_controls.filter_comboBox.listWidget
        for i in range(list_widget.count()):
            item = list_widget.item(i)
            widget = list_widget.itemWidget(item)
            checkbox = widget.findChild(QCheckBox)
            if checkbox and checkbox.text() == name:
                list_widget.takeItem(i)
                break

        self._subset_controls.filter_comboBox.addItem(name)
        self._subset_controls.filter_comboBox.selectItem(name, select=True)

    @log(logger=logger)
    def update_filter_name(self, old_name: str, new_name: str) -> None:
        """
        Replace old filter name with new one in the ComboBox, removing any duplicates.

        Promoted from both subset tabs, whose copies differed only in the name each
        held its controls panel under.

        :param old_name: The filter name being replaced.
        :type old_name: str
        :param new_name: The filter name to display instead.
        :type new_name: str
        :return: None
        :rtype: None
        """
        list_widget = self._subset_controls.filter_comboBox.listWidget

        # Remove old name
        for i in range(list_widget.count()):
            item = list_widget.item(i)
            widget = list_widget.itemWidget(item)
            checkbox = widget.findChild(QCheckBox)
            if checkbox and checkbox.text() == old_name:
                list_widget.takeItem(i)
                break

        # Remove new name if it already exists and is different
        if new_name != old_name:
            for i in range(list_widget.count()):
                item = list_widget.item(i)
                widget = list_widget.itemWidget(item)
                checkbox = widget.findChild(QCheckBox)
                if checkbox and checkbox.text() == new_name:
                    list_widget.takeItem(i)
                    break

        # Add updated name
        self._subset_controls.filter_comboBox.addItem(new_name)
        self._subset_controls.filter_comboBox.selectItem(new_name, select=True)
        self._subset_controls.filter_comboBox.refreshDisplayText()

    @log(logger=logger)
    def on_raw_filter_validated(
        self,
        valid: bool,
        error_msg: str,
        name: str,
        old_name: Optional[str],
        filter_text: str,
    ) -> None:
        """
        Commit a raw SQL filter once the loader has said the query is valid.

        Promoted from both subset tabs. Beyond the controls-panel name they
        diverged in one place, the same one the two filter dialogs diverged in and
        settled the same way: an invalid filter is reported in a **modal**, which
        was Metadata's behaviour, rather than on the status panel.

        :param valid: Whether the query is valid.
        :type valid: bool
        :param error_msg: Error message if invalid.
        :type error_msg: str
        :param name: the name to commit the filter under, carried from the request
        :type name: str
        :param old_name: on an edit, the name being replaced; None when adding
        :type old_name: Optional[str]
        :param filter_text: the raw SQL to commit under ``name``
        :type filter_text: str
        :return: None
        :rtype: None
        """
        if not valid:
            QMessageBox.warning(
                self,
                "Invalid Raw SQL Filter",
                f"The filter could not be validated:\n\n{error_msg}",
            )
            return

        if name is None:
            # Mirrors the guard the assisted-filter path already applies in
            # relay_query: with no name there is nothing to commit.
            self.logger.warning("Raw filter validated with no name, ignoring.")
            return

        if old_name is not None:  # edit path
            self.commit_filter(name, filter_text, old_name)
            self.update_filter_name(old_name, name)
            self.add_text_to_display.emit(
                f"Filter '{old_name}' updated to '{name}': {filter_text}",
                self.__class__.__name__,
            )
        else:  # add path
            self.commit_filter(name, filter_text)
            self._subset_controls.filter_comboBox.addItem(name)
            self._subset_controls.filter_comboBox.selectItem(name, select=True)
            self._subset_controls.filter_comboBox.refreshDisplayText()
            self.add_text_to_display.emit(
                f"Filter '{name}' added: {filter_text}",
                self.__class__.__name__,
            )

    @log(logger=logger)
    def _load_filter(self, parameters: Dict[str, Any]) -> None:
        """
        Ask for a saved filter file, having asked the user which one.

        Picking the path is the widget's - it is a file dialog - and reading it is
        not, so this half ends at the intent and ``set_loaded_filters`` does the
        rest.

        :param parameters: Dictionary with 'db_loader'.
        :type parameters: Dict[str, Any]
        """
        path, _ = QFileDialog.getOpenFileName(
            self, "Load Filters", os.path.expanduser("~"), "JSON Files (*.json)"
        )
        if not path:
            return

        self.filters_load_requested.emit(path, parameters.get("db_loader") or "")

    @log(logger=logger)
    def set_loaded_filters(self, new_filters: Dict[str, str], loader: str) -> None:
        """
        Append filters read from a file, rejecting the whole file on a name clash.

        A filter whose name ends in ``_raw`` is stored as it is instead of being sent
        through ``construct_metadata_query``, which builds a WHERE clause and so
        cannot validate a complete SELECT. Measured consequence of not bypassing it:
        the query is built anyway, with the raw SELECT spliced in after ``WHERE`` and
        an empty debug message, so the validation *succeeds* and the filter is
        committed as ``<name>_raw_assisted`` - renamed, and reclassified as an
        assisted filter.

        :param new_filters: the filters the file held, keyed by name
        :type new_filters: Dict[str, str]
        :param loader: the loader to validate against, empty if none is selected
        :type loader: str
        :return: None
        :rtype: None
        """
        # All or nothing: a partial load would leave the user guessing which half
        # of the file arrived.
        existing_names = set(self.subset_filters.keys())
        duplicate_names = existing_names & set(new_filters.keys())
        if duplicate_names:
            message = (
                "Duplicate filter names found when loading: "
                f"{', '.join(duplicate_names)}. No filters were loaded."
            )
            self.logger.warning(message)
            self.add_text_to_display.emit(message, self.__class__.__name__)
            return

        combo = self._subset_controls.filter_comboBox

        if not loader:
            self.logger.warning("No loader found - filters loaded but not validated.")

        for name, filter_text in new_filters.items():
            # A raw filter is a complete SELECT the loader runs verbatim, and it
            # was already validated when it was created, so it goes straight in.
            if loader and not name.endswith("_raw"):
                self.filter_validation_requested.emit(
                    loader, filter_text, "validate_new_filter", name, None
                )
            else:
                self.subset_filters[name] = filter_text
                combo.addItem(name)
                combo.selectItem(name, select=True)

        combo.refreshDisplayText()

    @log(logger=logger)
    def offer_event_id(self, subset_name: str, new_text: str) -> bool:
        """
        Ask whether to start a raw filter's column list with ``event_id``, and do it on yes.

        Asked when a plot needs ``event_id`` and the filter does not return it, with the
        new text shown so the user sees exactly what the filter becomes. The change is to
        the filter in the open tab, which the session keeps when the app quits; Save Filter
        writes it to a filters file. A no only closes the question: the panel message says
        what to do instead, and the question is asked again the next time a plot needs it.

        :param subset_name: the filter's name
        :type subset_name: str
        :param new_text: the filter text with ``event_id`` added
        :type new_text: str
        :return: True if the filter was changed
        :rtype: bool
        """
        answer = QMessageBox.question(
            self,
            "Add event_id to this filter?",
            f"{subset_name} does not return event_id, which this plot needs."
            "\n\nChange the filter to:\n\n"
            f"{new_text}\n\n"
            "This is an automatic check, offered for convenience. If adding event_id "
            "could change what your query means, choose No and edit the filter or create "
            "a new, more appropriate one yourself."
            "\n\n"
            "This changes the filter in the app, and it is kept with your session when "
            "you quit. Use Save Filter to also update your filters file.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if answer != QMessageBox.Yes:
            return False
        self.subset_filters[subset_name] = new_text
        self.add_text_to_display.emit(
            f"{subset_name} now starts with event_id", self.__class__.__name__
        )
        return True

    @log(logger=logger)
    def revert_event_id_offer(self, subset_name: str, old_text: str) -> None:
        """
        Put a filter back to what it was before ``event_id`` was added, and say so.

        Used when the query with ``event_id`` added could not be used, so that saying yes
        to the offer can never leave a filter worse than it was.

        :param subset_name: the filter's name
        :type subset_name: str
        :param old_text: the filter text before the offer was accepted
        :type old_text: str
        """
        self.subset_filters[subset_name] = old_text
        self.add_text_to_display.emit(
            f"{subset_name} was changed back: the query with event_id added could not "
            "be used",
            self.__class__.__name__,
        )

    @log(logger=logger)
    def _reject_non_select_raw_filter(self, filter_text: str) -> bool:
        """
        Report a raw filter that is not a complete SELECT, and say whether it was.

        A raw filter is handed to the loader verbatim, so anything that is not a
        SELECT cannot be validated and must not be saved. Reported in a modal
        rather than on the status panel, which is ``MetadataView``'s behaviour of
        the two and the one chosen: the dialog has just closed, and a line on the
        status panel is easy to miss at that moment.

        :param filter_text: the raw filter text the dialog returned
        :type filter_text: str
        :return: True if the filter was rejected and the caller should stop
        :rtype: bool
        """
        if filter_text.strip().upper().startswith("SELECT"):
            return False
        first = (re.findall(r"[A-Za-z_]+", filter_text) or ["nothing"])[0].upper()
        QMessageBox.warning(
            self,
            "Invalid Raw SQL Filter",
            f"This raw filter starts with {first}. A raw SQL filter has to start with "
            "SELECT, and can only read the database. For example: SELECT event_id, "
            "duration FROM events WHERE duration > 150 AND experiment_id = "
            ":experiment_id AND channel_id = :channel_id",
        )
        return True

    @log(logger=logger)
    def _show_add_filter_dialog(self, parameters: dict) -> None:
        """
        Open the dialog that adds a subset filter, and validate what it returns.

        One copy for both subset tabs. They had diverged twice, in
        the same two places as ``show_edit_filter_dialog``: the columns the
        validation query is built from, which the Controller now chooses along with
        making the call, and how an invalid raw filter is reported, which is
        ``_reject_non_select_raw_filter``.

        :param parameters: Dictionary with 'db_loader'.
        :type parameters: dict
        """
        dialog = AddSubsetFilterDialog(
            self, existing_names=list(self.subset_filters.keys())
        )

        if self._walkthrough_active:
            self.logger.info("Launching walkthrough from _show_add_filter_dialog()")
            dialog._init_walkthrough()
            dialog.launch_walkthrough()
            if dialog.walkthrough_dialog:
                # Finishing the tutorial clears walkthrough_dialog before the dialog
                # closes, so there may be nothing left to close by then.
                dialog.finished.connect(
                    lambda _: (
                        dialog.walkthrough_dialog.force_close()
                        if dialog.walkthrough_dialog
                        else None
                    )
                )

        if dialog.exec() == QDialog.Accepted:
            # These are Optional[str] until the dialog's try_accept/accept
            # fills them, and exec() cannot return Accepted without that
            # having run - but the guarantee travels through a signal
            # connection mypy cannot follow, so it is asserted here once
            # rather than guarded at each of the six downstream uses.
            name: str = dialog.name  # type: ignore[assignment]
            filter_text: str = dialog.filter_text  # type: ignore[assignment]
            loader = parameters["db_loader"]

            if not loader:
                self.add_text_to_display.emit(
                    "No event database selected", self.__class__.__name__
                )
                return

            if dialog.is_raw:
                # Raw SQL is validated by validate_filter_query, not by
                # construct_metadata_query, which builds its own SQL. The filter goes
                # out as the user wrote it, trailing semicolon aside.
                if self._reject_non_select_raw_filter(filter_text):
                    return
                name = f"{name}_raw" if not name.endswith("_raw") else name
                self.raw_filter_validation_requested.emit(
                    loader, filter_text.strip().rstrip(";"), name, None
                )
                return

            self.filter_validation_requested.emit(
                loader, filter_text, "validate_new_filter", name, None
            )

    @log(logger=logger)
    def show_edit_filter_dialog(self, name: str, loader: str) -> None:
        """
        Open the dialog that edits a subset filter, and validate what it returns.

        One copy for both subset tabs, and not abstract. The
        reason recorded for its being abstract - that each tab rebuilds its own
        filter widgets afterwards - was ``_delete_filter``'s, not this method's:
        neither copy touched a filter widget. They diverged in the same two places
        as ``_show_add_filter_dialog``, resolved the same way.

        :param name: the filter to edit
        :type name: str
        :param loader: the database loader the filter applies to
        :type loader: str
        """
        self.logger.debug(f"Editing filter: {name}")
        self.logger.debug(f"Filters available: {self.subset_filters}")

        dialog = EditSubsetFilterDialog(self, name, self.subset_filters)

        if dialog.exec():
            # Optional[str] until the dialog fills them; see _show_add_filter_dialog.
            new_name: str = dialog.new_name  # type: ignore[assignment]
            new_filter: str = dialog.new_filter  # type: ignore[assignment]

            self.logger.debug(f"Updated filter: {name} -> {new_name}: {new_filter}")

            if not loader:
                self.add_text_to_display.emit(
                    "No event database selected", self.__class__.__name__
                )
                return

            if dialog.is_raw:
                if self._reject_non_select_raw_filter(new_filter):
                    return
                new_name = (
                    f"{new_name}_raw" if not new_name.endswith("_raw") else new_name
                )
                self.raw_filter_validation_requested.emit(
                    loader, new_filter.strip().rstrip(";"), new_name, name
                )
                return

            self.filter_validation_requested.emit(
                loader, new_filter, "validate_edited_filter", new_name, name
            )

    @log(logger=logger)
    def _rebuild_event_id_cache(
        self,
        loader: str,
        sql_filter: str,
        exp: Optional[str],
        channel: Optional[int],
        subset_name: str,
    ) -> bool:
        """
        Fetch every event_id matching the current filter, sorted, in one query.

        Also updates ``current_sql_filter``, ``current_experiment`` and
        ``current_channel``, which is what the staleness checks in
        ``_shift_range_and_update_plot`` and the plot handlers compare against to
        decide whether the scope has moved, and reports the resulting total and
        bounds on the status panel.

        Goes through ``load_metadata`` rather than querying the events table
        directly, so that the filter is evaluated against the same joins the
        subset and scatter paths give it. A filter on a sublevels column -
        ``filtered = 5``, meaning every event with at least one sublevel that
        matches - is only meaningful against ``events JOIN sublevels``, and the
        hand-built ``SELECT event_id FROM events`` this replaces made every such
        filter fail as an unknown column and then report itself as an empty
        subset.

        One copy for both subset tabs. They had diverged three ways
        and each was resolved to ``ProteinView``'s: it also rejects a result with
        no ``event_id`` column, where Metadata indexed straight into it and would
        have raised; its empty-subset message names the scope; and when a filter
        is active but no filter name is selected it labels the subset with the
        filter expression rather than the bare word "Filter". The order of the
        first two checks is reversed from either copy, so that a result with no
        rows is an empty subset whether or not the loader returned columns with
        it, and only a *populated* result missing ``event_id`` is an error.

        :param loader: Name of the active database loader.
        :type loader: str
        :param sql_filter: Raw filter expression without WHERE, used for the label and for staleness tracking.
        :type sql_filter: str
        :param exp: Current experiment name.
        :type exp: Optional[str]
        :param channel: Current channel identifier.
        :type channel: Optional[int]
        :param subset_name: the selected filter's name, whose ``_raw`` suffix marks a raw filter
        :type subset_name: str
        :return: True if the cache was populated, False if it could not be or no events matched.
        :rtype: bool
        """
        # event_id is only unique within an experiment/channel, so without this
        # scoping the cache mixes duplicate ids from every channel, navigation
        # jumps to ids the active channel does not have, and the reported total
        # is inflated.
        exp_and_ch: Optional[Dict[str, Optional[List[int]]]] = None
        if exp is not None:
            exp_and_ch = {exp: [channel] if channel is not None else None}

        # Cleared first: the Controller sets it only once the query has run, so
        # without this the read below would see the previous call's value and treat
        # it as this call's answer.
        self.event_id_rows = None
        self.event_id_cache_requested.emit(
            loader, sql_filter or None, exp_and_ch, subset_name
        )
        result = self.event_id_rows
        if result is not None and result.empty:
            self.add_text_to_display.emit(
                "No filtered events found for the current scope.",
                self.__class__.__name__,
            )
            return False
        if result is None:
            # The query could not be built or run at all. The Controller has said why
            # on the status panel, so this is logged below the level that raises a
            # dialog rather than reporting the same failure twice.
            self.logger.warning(
                f"Could not query event ids for filter {sql_filter!r} - check that "
                "the columns it names exist in the database"
            )
            return False
        if "event_id" not in result.columns:
            # A populated result with no event_id means the loader did not honour
            # its own contract, which is a real problem rather than an empty subset.
            # Logged at ERROR so QtHandler raises its dialog from the place that can
            # tell the two apart.
            self.logger.error(
                f"Could not query event ids for filter {sql_filter!r} - check that "
                "the columns it names exist in the database"
            )
            return False

        # load_metadata applies no ORDER BY of its own, and the navigation that
        # reads this list bisects it.
        self.filtered_event_ids = sorted(result["event_id"].tolist())
        # The text the list was read for is the filter as it now stands, not the text
        # this call was given: accepting the offer to add event_id changes the filter
        # while the list is read, and the staleness checks compare against the stored
        # filter, so recording the old text would let a filter put back to it reuse
        # this list.
        selected = self.get_selected_filters()
        self.current_sql_filter = next(iter(selected.values()), sql_filter)
        self.current_experiment = exp
        self.current_channel = channel

        total = len(self.filtered_event_ids)
        first_id = self.filtered_event_ids[0]
        last_id = self.filtered_event_ids[-1]
        if sql_filter:
            # Falls back to the expression itself rather than a placeholder, so
            # the panel still says which subset it is reporting on.
            selected_filters = self.get_selected_filters()
            filter_name = next(iter(selected_filters.keys()), sql_filter)
            label = f'"{filter_name}" subset'
        else:
            label = "All events"
        self.add_text_to_display.emit(
            f"{label}: {total} total | first event_id: {first_id} | last event_id: {last_id}",
            self.__class__.__name__,
        )
        return True

    @log(logger=logger)
    def _shift_range_and_update_plot(
        self, parameters: Dict[str, Any], direction: str
    ) -> None:
        """
        Step the Event ID through the cached filtered event_ids, then re-plot.

        Navigation starts from the first cached event_id at or after the one entered,
        and moves ``n_events`` places, wrapping at both ends: right past the last id
        goes to the first, left past the first goes to the last ``n_events``. An
        entered id past every cached one sits just past the end, so right goes to the
        first id and left to the last. Plotting that same id, rather than navigating
        from it, snaps it to the first id instead (``_snap_to_filtered``). The cache is
        rebuilt first if the filter or the scope no longer match it.

        Navigation re-plots events, so it refuses what the event plots refuse - more
        than one filter, experiment or channel, in that order - before the cache is read
        or the Event ID field written.

        :param parameters: the controls panel's parameters; reads ``db_loader``, ``event_id`` and ``n_events``
        :type parameters: Dict[str, Any]
        :param direction: ``"left"`` or ``"right"``
        :type direction: str
        """
        loader = parameters.get("db_loader", "")
        event_id = parameters.get("event_id") or 0
        n_events = parameters.get("n_events") or 1

        selected_filters = self.get_selected_filters()
        if not selected_filters:
            selected_filters = {"Full Dataset": ""}
        sql_filter = next(iter(selected_filters.values()))

        exp_and_ch = self.selected_experiment_and_channels_by_loader.get(loader)
        if not exp_and_ch:
            self.add_text_to_display.emit(
                "No experiments or channels are in scope, select at least one to "
                "navigate events",
                self.__class__.__name__,
            )
            return

        refusal = None
        if len(selected_filters) > 1:
            refusal = (
                "Unable to navigate more than one subset at a time, select only one "
                "filter to apply"
            )
        elif len(exp_and_ch) > 1 or any(
            len(channels) > 1 for channels in exp_and_ch.values()
        ):
            refusal = (
                "Only a single experiment and channel can be used for navigating events"
            )
        if refusal is not None:
            self.add_text_to_display.emit(refusal, self.__class__.__name__)
            return

        exp = next(iter(exp_and_ch.keys()))
        selected_channel = next(iter(exp_and_ch.values()))[0]
        channel = int(selected_channel) if selected_channel is not None else None

        if (
            not self.filtered_event_ids
            or sql_filter != self.current_sql_filter
            or exp != self.current_experiment
            or channel != self.current_channel
        ):
            subset_name = next(iter(selected_filters))
            if not self._rebuild_event_id_cache(
                loader, sql_filter, exp, channel, subset_name
            ):
                return

        ids = self.filtered_event_ids
        n = len(ids)

        current_idx = bisect.bisect_left(ids, event_id)

        if direction == "right":
            next_idx = current_idx + n_events
            if next_idx >= n:
                next_idx = 0
        else:
            next_idx = current_idx - n_events
            if next_idx < 0:
                next_idx = max(0, n - n_events)

        new_event_id = ids[next_idx]
        self._subset_controls.set_event_id_input(new_event_id)

        new_params = parameters.copy()
        new_params["event_id"] = new_event_id
        self._replot_after_shift(new_params)

    @log(logger=logger)
    def _refuse_scope(self, loader_name: str, action_label: str) -> bool:
        """
        Say on the status panel why the selected filters and scope cannot be plotted from, if so.

        Events are plotted from one subset of one channel of one experiment.

        :param loader_name: the database loader plugin's key
        :type loader_name: str
        :param action_label: what the caller is plotting, for its messages
        :type action_label: str
        :return: True if refused, after saying why
        :rtype: bool
        """
        selected_filters = self.get_selected_filters()
        experiments_and_channels = self.selected_experiment_and_channels_by_loader.get(
            loader_name
        )

        if experiments_and_channels is None:
            self.add_text_to_display.emit(
                f"No experiments or channels are in scope, select at least one to plot {action_label}",
                self.__class__.__name__,
            )
            return True

        if selected_filters is not None and len(selected_filters) > 1:
            self.add_text_to_display.emit(
                "Unable to plot more than one subset at a time, select only one filter to apply",
                self.__class__.__name__,
            )
            return True

        if (
            self.selected_experiment_and_channels_by_loader[loader_name] is None
            or len(self.selected_experiment_and_channels_by_loader[loader_name]) == 0
        ):
            self.add_text_to_display.emit(
                f"No experiments or channels are in scope, select at least one to plot {action_label}",
                self.__class__.__name__,
            )
            return True

        if len(experiments_and_channels) > 1:
            self.add_text_to_display.emit(
                f"Only a single experiment can be used for plotting {action_label}",
                self.__class__.__name__,
            )
            return True

        for channels in experiments_and_channels.values():
            if len(channels) > 1:
                self.add_text_to_display.emit(
                    f"Only a single channel can be used for plotting {action_label}",
                    self.__class__.__name__,
                )
                return True

        return False

    @log(logger=logger)
    def _resolve_events(
        self, parameters: Dict[str, Any], action_label: str
    ) -> Optional[Tuple[str, List[int], Any, Any, str, str]]:
        """
        Resolve the Event ID to events through the filtered-event cache, or say why not.

        Refuses a scope events cannot be plotted from before building the cache, then
        snaps the Event ID to the cache and writes it back to the panel. The Controller
        records the request with the events this names.

        :param parameters: Dictionary containing db_loader, event_id (int) and n_events (int).
        :type parameters: Dict[str, Any]
        :param action_label: what is being plotted, for the messages
        :type action_label: str
        :return: the loader, the event ids, the experiment, the channel as the selection
            tree reports it, the filter's name and its SQL; or None after saying why
        :rtype: Optional[Tuple[str, List[int], Any, Any, str, str]]
        """
        loader = parameters.get("db_loader")
        if not loader:
            self.add_text_to_display.emit(
                f"No experiments or channels are in scope, select at least one to plot {action_label}",
                self.__class__.__name__,
            )
            return None
        if self._refuse_scope(loader, action_label):
            return None

        selected_filters = self.get_selected_filters()
        if not selected_filters:
            selected_filters = {"Full Dataset": ""}
        subset_name = next(iter(selected_filters))
        sql_filter = selected_filters[subset_name]
        experiments_and_channels = self.selected_experiment_and_channels_by_loader[
            loader
        ]
        exp = next(iter(experiments_and_channels.keys()))
        selected_channel = next(iter(experiments_and_channels.values()))[0]
        channel = int(selected_channel) if selected_channel is not None else None

        # Rebuild the event_id cache if the filter or scope has changed
        if (
            not self.filtered_event_ids
            or sql_filter != self.current_sql_filter
            or exp != self.current_experiment
            or channel != self.current_channel
        ):
            if not self._rebuild_event_id_cache(
                loader, sql_filter, exp, channel, subset_name
            ):
                return None
            # Accepting the offer to add event_id rewrites the filter while the list is read;
            # the entry records the text that ran.
            sql_filter = self.current_sql_filter

        cache = self.filtered_event_ids
        n_events = parameters.get("n_events") or 1
        idx = self._snap_to_filtered(parameters.get("event_id") or 0)
        self._subset_controls.set_event_id_input(cache[idx])
        event_ids = [cache[i] for i in range(idx, min(idx + n_events, len(cache)))]
        return loader, event_ids, exp, selected_channel, subset_name, sql_filter

    @log(logger=logger)
    def _snap_to_filtered(self, event_id: int) -> int:
        """
        The cache position of the first filtered event_id at or after ``event_id``.

        An ``event_id`` past every cached one has no such event, so it snaps to the
        first, and the status panel says so, since the plot then starts somewhere other
        than the Event ID the user entered. Reads ``filtered_event_ids``, which the
        caller has made current and non-empty.

        :param event_id: the Event ID the user entered
        :type event_id: int
        :return: an index into ``filtered_event_ids``
        :rtype: int
        """
        ids = self.filtered_event_ids
        idx = bisect.bisect_left(ids, event_id)
        if idx < len(ids):
            return idx
        self.add_text_to_display.emit(
            f"Event ID {event_id} is past the last filtered event ({ids[-1]}); "
            f"wrapped around to the first filtered event ({ids[0]})",
            self.__class__.__name__,
        )
        return 0

    @log(logger=logger)
    def _record_selection(self, parameters: Dict[str, Any]) -> None:
        """
        Put the current filter and channel selection into a plot's parameters.

        A plot's parameters are what its recorded action replays, so the selection has to
        travel in them: read from the widgets inside the plot, a replay by Undo or from a
        saved configuration drew with whatever was selected at replay time. The filters
        go in by name and SQL, so a replay does not depend on the filter still existing.

        :param parameters: the plot's parameters, from the controls panel, updated in place
        :type parameters: Dict[str, Any]
        """
        parameters["selected_filters"] = self.get_selected_filters()
        parameters["experiments_and_channels"] = copy.deepcopy(
            self.selected_experiment_and_channels_by_loader.get(parameters["db_loader"])
            or {}
        )

    @log(logger=logger)
    def get_selected_filters(self) -> dict:
        """
        The filters the user has selected for the current plotting or export task.

        Promoted from both subset tabs, whose copies differed only in the name each
        held its controls panel under, and otherwise verbatim - including reaching
        past the panel to its combobox.

        :return: selected filter names mapped to their SQL WHERE clauses
        :rtype: dict
        """
        forbid_while_replaying("get_selected_filters")
        return {
            name: self.subset_filters.get(name, "")
            for name in self._subset_controls.filter_comboBox.getSelectedItems()
        }

    @log(logger=logger)
    def _write_back_filters(self, filters: Dict[str, str]) -> None:
        """
        Select the recorded filters that still exist under their name with the same SQL.

        No filter is recorded either as the full dataset with no SQL or as no filter at
        all; both clear the selection.

        :param filters: the recorded filters, name to SQL
        :type filters: Dict[str, str]
        """
        names = []
        for name, sql in filters.items():
            if self.subset_filters.get(name) == sql:
                names.append(name)
            elif not (name == "Full Dataset" and not sql):
                self._say_not_shown("filter", name)
        self._subset_controls.set_filters(names)

    @property
    @abstractmethod
    def _subset_controls(self) -> MetaSubsetTabControls:
        """
        This tab's controls panel, under a name the shared methods here can use.

        Each tab stores the panel under a name of its own inside ``_build_controls``
        and uses that name throughout, which is fine for tab-specific code; a method
        promoted up to this base cannot know it. A property rather than a second
        attribute assigned alongside, so there is still exactly one place the panel
        is held and no chance of the two names drifting apart.

        :return: the panel built by ``_build_controls``
        :rtype: MetaSubsetTabControls
        """

    @abstractmethod
    def _replot_after_shift(self, parameters: Dict[str, Any]) -> None:
        """
        Re-plot after event navigation, in whichever display the tab is showing.

        :param parameters: the navigation parameters, with ``event_id`` moved to the new event
        :type parameters: Dict[str, Any]
        """

    @log(logger=logger)
    def set_scatterplot(
        self,
        columns: Sequence[npt.NDArray[np.float64]],
        ax: Axes,
        axis_labels: Sequence[str],
        dataset_label: str,
    ) -> None:
        """
        Draw a scatterplot of two filtered columns on the given axes.

        Shared by both subset tabs' scatterplots. The NaN and log filtering belongs to the
        Model, done before this is called: the values it drops never reach the axes, and
        the ones it keeps are exported with the plot.

        :param columns: the filtered x and y values
        :type columns: Sequence[npt.NDArray[np.float64]]
        :param ax: the axis object on which to plot
        :type ax: Axes
        :param axis_labels: the x and y axis labels, already formatted
        :type axis_labels: Sequence[str]
        :param dataset_label: Label for the dataset.
        :type dataset_label: str
        :return: None
        :rtype: None
        """
        xdata, ydata = columns
        x_label, y_label = axis_labels

        ax.scatter(
            xdata,
            ydata,
            s=SCATTER_POINT_SIZE,
            color=next_scatter_color(ax),
            alpha=self.SCATTER_ALPHA,
            label=dataset_label,
        )
        ax.set_xlabel(x_label)
        ax.set_ylabel(y_label)

        self._update_cache((xdata, x_label), (ydata, y_label))
        draw_scatter_legend(ax)

    @log(logger=logger)
    def _save_filter(self) -> None:
        """
        Ask for the current filters to be written, having asked the user where.

        Picking the path is the widget's and writing the file is not, so this half
        ends at the intent. Nothing comes back: there is nothing to draw, and a
        failure is reported on the status panel by the half that can see it.

        :return: None
        :rtype: None
        """
        if not self.subset_filters:
            self.logger.info("There are no filters to save.")
            return

        path, _ = QFileDialog.getSaveFileName(
            self, "Save Filters", os.path.expanduser("~"), "JSON Files (*.json)"
        )
        if not path:
            return

        self.filters_save_requested.emit(path, dict(self.subset_filters))

    @log(logger=logger)
    def set_query(self, query: str, table_name: str) -> None:
        """
        Set the SQL query and table name used in plotting.

        This does not echo the query to the status panel. What it received
        at filter-creation time was the *validation* query, which is not the query
        that pulls the subset - ``MetadataController._echo_applied_query`` shows that
        one instead, when the filter is actually applied.

        :param query: SQL query string.
        :type query: str
        :param table_name: Name of the database table.
        :type table_name: str
        """
        self.query = query
        self.table_name = table_name

    @log(logger=logger)
    def set_event_query(self, query: str) -> None:
        """
        Store the SQL query used to fetch event data for this tab's subset.

        :param query: SQL query string for fetching event data.
        :type query: str
        """
        self.event_query = query

    @log(logger=logger)
    def request_experiment_structure(self, loader_name: str) -> None:
        """
        Get a dict of all experiments and channels available in a specified MetaDatabaseLoader object.

        :param loader_name: the key of the loader
        :type loader_name: str
        """
        if not loader_name or loader_name == "No Event Database":
            return

        self.logger.debug(
            f"Requesting experiment-channel structure from loader: {loader_name}"
        )

        self.experiment_structure_requested.emit(loader_name)

    @log(logger=logger)
    def show_selection_tree(
        self,
        structure: dict[str, list[str]],
        loader_name: str,
        selection: Optional[dict[str, list[str]]] = None,
    ) -> None:
        """
        Displays the selection tree for a given loader using the full structure and current selection.

        What is ticked when the tree closes becomes the loader's scope. Closing it with
        nothing ticked keeps the previous scope, absent included, and says so on the
        status panel, because an empty scope can never produce anything; a database with
        no experiments, where there was nothing to tick, says that instead.

        :param structure: every experiment and its channels the loader holds
        :type structure: dict[str, list[str]]
        :param loader_name: the key of the loader
        :type loader_name: str
        :param selection: the scope to show ticked when the tree opens
        :type selection: Optional[dict[str, list[str]]]
        """
        self.logger.debug(
            f"Displaying selection tree with structure: {structure} for loader: {loader_name}"
        )

        if not hasattr(self, "selection_tree"):
            self.selection_tree = SelectionTree()

        selected = self.selection_tree.show_dialog(
            structure,
            loader_name,
            title="Select Experiment and Channels",
            selected=selection,
        )

        if not selected:
            self.add_text_to_display.emit(
                (
                    "Scope unchanged: at least one experiment or channel must stay "
                    "selected"
                    if structure
                    else "This database has no experiments to select"
                ),
                self.__class__.__name__,
            )
            return

        self.selected_experiment_and_channels_by_loader[loader_name] = selected
        self.logger.debug(f"Updated selection for {loader_name}: {selected}")

    @log(logger=logger)
    def _show_filter_info_dialog(
        self, comboBox: MultiSelectComboBox, parameters: Dict[str, Any]
    ) -> None:
        """
        Called when clicking the edit button for filters with multiple selection.

        Validates that exactly one filter is selected and delegates to the edit dialog.

        :param comboBox: The combo box containing the list of selectable filters.
        :type comboBox: MultiSelectComboBox
        :param parameters: Dictionary with 'db_loader'.
        :type parameters: Dict[str, Any]
        """
        loader = parameters["db_loader"]
        selected = comboBox.getSelectedItems()
        if len(selected) != 1:
            self.add_text_to_display.emit(
                "Tick exactly one filter to edit it, or use the pencil on its row in "
                "the list",
                self.__class__.__name__,
            )
            return

        self.show_edit_filter_dialog(selected[0], loader)

    @log(logger=logger)
    def _delete_filter_by_name(self, name: str) -> None:
        """
        Deletes a single filter by name.

        :param name: The name of the filter to delete.
        :type name: str
        """
        self._delete_filter(name)
