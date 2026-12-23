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
# Alejandra Carolina González González

import copy
import functools
import logging
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Union

from PySide6.QtCore import QObject, Slot

from poriscope.controllers.DataPluginController import DataPluginController
from poriscope.models.main_model import (
    TAB_METACLASS,
    LoadedSession,
    MainModel,
    SessionRefused,
)
from poriscope.utils.LogDecorator import log
from poriscope.utils.MetaController import MetaController
from poriscope.views.main_view import MainView


class MainController(QObject):
    """
    App-shell controller: owns the DataPluginController and every instantiated analysis-tab controller, and wires their signals together. A tab reaches a data plugin through MetaModel.call rather than through this class; what is wired here is the typed create/edit/delete trio onto the DataPluginController singleton, plus the display, progress and history signals. Also drives session/plugin-history persistence and restore.
    """

    logger = logging.getLogger(__name__)

    def __init__(self, main_model: MainModel, main_view: MainView) -> None:
        super().__init__()
        self.main_model = main_model
        self.main_view = main_view

        # analysis tab managers
        self.analysis_tabs: Dict[str, Any] = (
            {}
        )  # a dict keyed by subclass of controllers for analysis tabs, with the instance of that tab
        # The tab whose line show_tab_text is putting on the status panel right now.
        self._tab_writing: Optional[MetaController] = None

        # data plugin managers
        self.data_plugins: Dict[str, List[str]] = (
            {}
        )  # a dict keyed by metaclass with lists of keys for instances of subclasses of that metaclass

        # keyed by metaclass, same key set as available_plugin_classes
        # history_lookup is a bound method, so it resolves self.plugin_history and
        # self.previous_plugin_history (set below) lazily at call time, not here
        self.data_plugin_controller = DataPluginController(
            {
                metaclass: self.main_model.get_plugin_classes(metaclass)
                for metaclass in self.main_model.get_available_plugins()
            },
            self.main_model.get_data_server_location(),
            self._lookup_historical_settings,
        )

        self.plugin_history: Dict[str, Any] = {}
        #: The analysis tab whose history changed last, saved with the session.
        self.last_tab: str = ""
        #: Set while a plugin change rewrites the tabs' entries, which is not where the
        #: user acted, so it leaves last_tab alone.
        self._rewriting_plugins = False
        #: The tabs whose history has changed since the session was loaded. Until it
        #: does, a tab saves the actions it was loaded with; after, what it ran.
        self._changed_since_load: Set[str] = set()

        # Both histories persist themselves on every change. Reset Session
        # empties them on its way to a clean workspace, and without this guard
        # that teardown would write an empty session over the file the user
        # expects Restore Session to read back.
        self._suppress_session_save: bool = False

        # Read for the settings a new plugin of a known type starts from, and applied
        # only if the user chooses Restore Session.
        self.previous_plugin_history: Dict[str, Any] = {}
        try:
            self.previous_plugin_history = self.main_model.load_session(
                None
            ).plugin_history
        except SessionRefused as e:
            self.logger.debug(f"No previous session to take settings from: {e}")

        self.setup_connections()

    @log(logger=logger)
    def setup_connections(self) -> None:
        # data plugin signal connections

        self.main_view.instantiate_plugin.connect(
            self.data_plugin_controller.validate_and_instantiate_plugin
        )
        self.data_plugin_controller.update_available_plugins.connect(
            self.update_available_plugins
        )
        self.data_plugin_controller.update_plugin_history.connect(
            self.update_plugin_history
        )
        self.data_plugin_controller.add_text_to_display.connect(
            self.main_view.add_text_to_display
        )
        self.main_model.add_text_to_display.connect(self.main_view.add_text_to_display)

        # main component connections
        self.main_view.instantiate_analysis_tab.connect(self.instantiate_analysis_tab)
        self.main_view.text_displayed.connect(self._panel_moved_on)
        self.main_view.save_session.connect(self.save_session)
        self.main_view.load_session.connect(self.load_session)
        self.main_view.get_shared_data_server.connect(self.send_curent_data_server)
        self.main_view.get_user_plugin_location.connect(
            self.send_curent_user_plugin_location
        )
        self.main_view.get_shared_logging_level.connect(self.send_curent_logging_level)
        self.main_view.update_data_server_location.connect(
            self.update_data_server_location
        )
        self.main_view.update_user_plugin_location.connect(
            self.update_user_plugin_location
        )
        self.main_view.update_logging_level.connect(
            self.main_model.update_logging_level
        )
        self.main_view.clear_cache.connect(self.main_model.clear_cache)
        self.main_view.abort_all_analysis.connect(self.handle_abort_all_analysis)
        self.main_view.replay_actions_requested.connect(self.replay_tab_actions)
        self.main_view.reset_app_config.connect(self.reset_app_config)
        self.main_view.reset_session.connect(self.reset_session)
        self.main_view.request_analysis_tabs.connect(self.send_analysis_tabs)

    @log(logger=logger)
    @Slot()
    def handle_abort_all_analysis(self) -> None:
        """
        Stop running operations in every open analysis tab.

        Backs the Analysis -> Abort Analysis menu item, which previously emitted a
        signal that was connected to nothing and named a single hard-coded tab, so
        it never aborted anything. Each tab reports its own outcome on the display
        panel, so nothing is emitted here unless no tab is open, which is said there.
        """
        if not self.analysis_tabs:
            self.logger.info("Abort requested with no analysis tabs instantiated.")
            self.main_view.add_text_to_display(
                "Nothing to abort: no analysis tab is open", self.__class__.__name__
            )
            return
        for key, val in self.analysis_tabs.items():
            if val:
                val.handle_kill_all_workers(key)

    @log(logger=logger)
    @Slot()
    def handle_about_to_quit(self) -> None:
        # Flush tab state (e.g. Metadata/Protein subset filters) that only lives on the
        # view and is otherwise persisted lazily, only when some other plugin-history
        # event happens to fire. Without this, editing filters and quitting without
        # touching a data plugin or clicking Save Session would silently lose them.
        # Skipped when nothing is open: an empty history is either already saved (every
        # delete autosaves) or means nothing happened since launch or Reset Session, and
        # saving it wrote {} over the session the next Restore would have loaded.
        if self.plugin_history:
            self.save_session()
        for key, val in self.analysis_tabs.items():
            if val:
                val.handle_kill_all_workers(key, exiting=True)
        self.data_plugin_controller.handle_exit()

    @log(logger=logger)
    @Slot()
    def send_curent_data_server(self) -> None:
        data_server = self.main_model.get_app_config("Parent Folder")
        self.main_view.set_data_server(data_server)

    @log(logger=logger)
    @Slot()
    def send_curent_user_plugin_location(self) -> None:
        data_server = self.main_model.get_app_config("User Plugin Folder")
        self.main_view.set_user_plugin_location(data_server)

    @log(logger=logger)
    @Slot()
    def send_curent_logging_level(self) -> None:
        level = self.main_model.get_logging_level()
        self.main_view.set_logging_level(level)

    @log(logger=logger)
    @Slot(str)
    def update_data_server_location(self, data_server: str) -> None:
        self.main_model.update_app_config("Parent Folder", data_server)
        self.data_plugin_controller.update_data_server_location(data_server)

    @log(logger=logger)
    @Slot(str)
    def update_user_plugin_location(self, user_plugin_loc: str) -> None:
        self.main_model.update_app_config("User Plugin Folder", user_plugin_loc)
        # The folder as well as its parent - see the same loop in `main_app`, which
        # runs at startup where this runs when the folder is changed.
        plugin_path = Path(user_plugin_loc).resolve()
        for importable in (plugin_path.parent, plugin_path):
            if str(importable) not in sys.path:
                sys.path.append(str(importable))
        self.refresh_available_plugins()

    @log(logger=logger)
    def refresh_available_plugins(self) -> None:
        """
        Re-scan the plugin directories and push the result to everyone holding it.

        The scan ran once, in ``MainModel``'s constructor, and its results were
        copied into three places at construction: this controller's data plugin
        controller, that controller's model, and the view's menus. Changing the
        user plugin folder therefore had no visible effect until the next launch.

        Instantiated plugins are untouched. ``self.data_plugins`` is the list of
        *instantiated* plugins rather than available classes, so it is not part
        of this refresh, and an existing instance keeps working through its own
        class reference regardless - see ``MainModel.refresh_available_plugins``
        for why a re-scan does not hand back the same class object it did
        before.
        """
        self.main_model.refresh_available_plugins()
        available_classes = {
            metaclass: self.main_model.get_plugin_classes(metaclass)
            for metaclass in self.main_model.get_available_plugins()
        }
        self.data_plugin_controller.set_available_plugins(available_classes)
        self.main_view.refresh_available_plugins(
            self.main_model.get_available_plugins()
        )

    @log(logger=logger)
    @Slot()
    def reset_app_config(self) -> None:
        """
        Restore the stored settings to their defaults and apply them live.

        The model persists the defaults; each is then routed back through the
        same path a manual edit takes, because rewriting ``config.json`` alone
        would leave the running application on the old values until restart -
        data plugins keep the previous parent folder, and the logger keeps the
        previous level. Finally the settings window is refreshed, which would
        otherwise go on displaying what the user had before.

        Saved sessions and log files are not affected.

        Resetting the user plugin folder re-scans it immediately, the same way
        editing it in Settings does: this routes through
        ``update_user_plugin_location`` below, which already calls
        ``refresh_available_plugins()`` at the end of its own path. The plugin
        menus reflect the default folder right away rather than waiting for
        the next launch.
        """
        defaults = self.main_model.reset_app_config()

        self.update_data_server_location(defaults["Parent Folder"])
        self.update_user_plugin_location(defaults["User Plugin Folder"])
        self.main_model.update_logging_level(defaults["Log Level"])

        self.main_view.set_data_server(defaults["Parent Folder"])
        self.main_view.set_user_plugin_location(defaults["User Plugin Folder"])
        self.main_view.set_logging_level(defaults["Log Level"])

    @log(logger=logger)
    @Slot()
    def reset_session(self) -> None:
        """
        Return the application to the state it has when launched from scratch.

        Deletes every instantiated data plugin, closes every analysis tab, drops
        both in-memory histories and returns to the landing page - so the user
        gets a clean workspace without quitting and starting the app again.

        The saved session files are deliberately left on disk, because that is
        what launching from scratch does: ``load_session`` reads them at startup
        and nothing applies them until the user chooses Restore Session. Leaving
        them means this is reversible - reset, then Restore, and the workspace
        comes back.

        Keeping them takes active effort. Both histories save themselves on every
        change, and deleting a plugin emits a history update per plugin, so the
        teardown below would otherwise write an empty session over the file
        before the user ever got the chance to restore it. ``_suppress_session_save``
        holds that off for the duration.

        Anything that refuses to delete is reported rather than passed over, so
        a partial clear is never announced as a complete one.

        The Settings page, if it was open, is removed too rather than kept
        around - a freshly launched application has never opened it either.
        Its widget is a singleton rather than something disposable, though, so
        ``close_settings_page()`` detaches it first; see that method for why.

        Running workers are stopped first, as they are on quit - deleting a
        plugin closes its resources, so a worker still running against one would
        be reading from a handle that has just been closed.

        The sidebar highlight, the sidebar layout, the status/log panel and the
        floating Help window are reset too. None of those follow from tearing
        down tabs and plugins on their own: the sidebar only ever gains a
        checked button, never loses one; an expanded sidebar stays expanded;
        the log panel only ever grows; and Help is a separate top-level window
        that closing tabs never touches. Left alone, the landing page would
        still show whichever section was last open, whichever sidebar layout
        was last chosen, everything logged before the reset, and a Help window
        a fresh launch would never have open.

        The plugin menus are re-scanned too, the same way changing the user
        plugin folder already does. ``populate_available_plugins()`` otherwise
        only ever runs once, in ``MainModel``'s constructor, so a plugin file
        dropped into the plugin folder mid-session would be invisible in the
        menus after a reset even though a genuine relaunch would pick it up.
        """
        self._suppress_session_save = True
        try:
            # Stop workers before deleting anything they run against. exiting=True
            # blocks until each thread actually finishes, which is needed here for
            # a stronger reason than on quit: the teardown below closes every
            # plugin's resources, and a worker still reading a file handle that
            # has just been closed is a use-after-close. The flag is named for the
            # exit path, but the semantics wanted are simply "wait for the thread".
            for tab_key, tab in list(self.analysis_tabs.items()):
                if tab:
                    tab.handle_kill_all_workers(tab_key, exiting=True)

            undeleted = self.data_plugin_controller.delete_all_plugins()

            self.analysis_tabs.clear()
            self.plugin_history.clear()
            self.last_tab = ""
            self._changed_since_load.clear()
        finally:
            self._suppress_session_save = False

        # A walkthrough or milestone in progress makes switch_to_page refuse to
        # move, so the return to the landing page below would be silently ignored
        # and the user left on a page that has just been destroyed. A freshly
        # launched application has neither active.
        self.main_view.cancel_walkthrough()
        # Settings' widget is a singleton, not a disposable per-open instance
        # like an analysis tab's view, so it has to be detached from its page
        # wrapper before that wrapper is destroyed below - otherwise Qt would
        # destroy the singleton along with it. A freshly launched application
        # has never opened Settings, so this is a no-op if it wasn't open.
        self.main_view.close_settings_page()
        # Everything but the landing page is an analysis tab or Settings, both
        # of which a freshly launched application starts without.
        self.main_view.remove_pages_except(["MainView"])
        self.main_view.received_analysis_tabs.emit(self.analysis_tabs)
        self.main_view.switch_to_page("MainView")
        # switch_to_page only ever checks a sidebar button, it never unchecks
        # the one it replaces, so whichever section was open before the reset
        # would otherwise stay highlighted on a landing page with nothing open.
        self.main_view.clear_sidebar_highlight()
        # An expanded sidebar stays expanded otherwise - nothing about tearing
        # down tabs collapses it back to the default icon-only layout.
        self.main_view.reset_sidebar_layout()
        # A fresh launch starts with an empty panel; without this the reset
        # message would just be appended under everything logged before it.
        self.main_view.clear_display()
        # Help is a separate top-level window; closing tabs never touches it,
        # and a fresh launch never has it open.
        self.main_view.close_help_window()
        # populate_available_plugins() otherwise only ever runs once, at
        # startup, so a plugin file added since would stay invisible in the
        # menus here even though a genuine relaunch would pick it up.
        self.refresh_available_plugins()

        if undeleted:
            message = (
                f"Partial reset - {', '.join(undeleted)} could not be removed "
                "and are still loaded. Everything else was cleared."
            )
            self.logger.warning(message)
        else:
            message = "Session reset. Saved session files are untouched."
            self.logger.info(message)
        self.main_view.add_text_to_display(message, "MainController")

    @log(logger=logger)
    def _lookup_historical_settings(
        self, metaclass: str, subclass: str
    ) -> Optional[Dict[str, Any]]:
        """
        Look up the most recently used settings for a plugin type, called directly by
        DataPluginController.validate_and_instantiate_plugin rather than over the signal
        bus, so the result comes back as a genuine return value instead of a signal
        relay that the caller reads back off an attribute on trust.

        :param metaclass: The metaclass of the plugin.
        :type metaclass: str
        :param subclass: The subclass of the plugin.
        :type subclass: str
        :return: The historical settings dict for this plugin type, or None if none exists.
        :rtype: Optional[Dict[str, Any]]
        """
        for val in self.plugin_history.values():
            if val.get("subclass") == subclass and val.get("metaclass") == metaclass:
                return val.get("settings")
        for val in self.previous_plugin_history.values():
            if val.get("subclass") == subclass and val.get("metaclass") == metaclass:
                return val.get("settings")
        return None

    @log(logger=logger)
    @Slot(str, list)
    def update_available_plugins(
        self, metaclass: str, available_plugins: List[str]
    ) -> None:
        self.logger.debug(
            f"Available {metaclass} plugins updates to {available_plugins}"
        )
        self.data_plugins[metaclass] = available_plugins
        instances = self.data_plugin_controller.get_plugin_instances()
        for val in self.analysis_tabs.values():
            if val:
                # Instances BEFORE names, and the order is load-bearing.
                # Handing a tab the names populates its comboboxes, and populating a
                # combobox fires a selection change *synchronously* - which is when the
                # tab asks the selected loader for its columns. Push the names first and
                # that call finds an empty instance map, so the tab reports a plugin it
                # is displaying as not registered. Both come from the same registry, so
                # they cannot disagree about what exists; only the order can be wrong.
                val.set_plugin_instances(instances)
                val.update_available_plugins(self.data_plugins)

    @log(logger=logger)
    @Slot(dict, str)
    def update_plugin_history(
        self, history: Optional[Dict[str, Any]], delete_key: Optional[str]
    ) -> None:
        """
        Record a plugin being added, removed or renamed, then persist the session.

        The two arguments form a small truth table. `history` alone adds or
        replaces an entry; `delete_key` alone removes one; both together are a
        rename, where the entry named by `delete_key` becomes the one `history`
        describes. Neither is not an error - it still re-syncs and saves, which
        is how a change to a tab's own state reaches the session file without any
        plugin having changed.

        :param history: The plugin's saved state, or None when only deleting.
        :type history: Optional[Dict[str, Any]]
        :param delete_key: The key being removed, or renamed away from, or None.
        :type delete_key: Optional[str]
        """
        self._keep_tab_entries_true(history, delete_key)
        if history and not delete_key:
            self.plugin_history[history.pop("key")] = history
        elif not history and delete_key:
            self.plugin_history.pop(delete_key, None)
        elif history and delete_key:
            self.plugin_history = self._renamed_history(delete_key, history)

        self._sync_tab_session_state_into_history()
        if not self._suppress_session_save:
            self.main_model.save_session(self.plugin_history, last_tab=self.last_tab)

    def _keep_tab_entries_true(
        self, history: Optional[Dict[str, Any]], delete_key: Optional[str]
    ) -> None:
        """
        Before a plugin change is stored, keep every tab's recorded entries true to it.

        A deleted plugin's entries are dropped; an edited or renamed one is followed by
        :py:meth:`_follow_plugin_change`. A tab's own entry changes nothing.

        :param history: the plugin's saved state, or None when only deleting
        :type history: Optional[Dict[str, Any]]
        :param delete_key: the key being removed, or renamed away from, or None
        :type delete_key: Optional[str]
        """
        if history and history.get("metaclass") != TAB_METACLASS:
            self._follow_plugin_change(history, delete_key)
        elif not history and delete_key:
            self._rewrite_tab_entries(delete_key, None)

    def _follow_plugin_change(
        self, history: Dict[str, Any], delete_key: Optional[str]
    ) -> None:
        """
        Keep every tab's recorded entries true to a plugin that was edited or renamed.

        Told apart by comparing the incoming settings with the ones stored for the plugin,
        leaving out the settings that name another plugin: the Edit dialog cannot change
        those, so they differ only for a plugin whose parent was renamed. A real change is
        an edit, and the entries naming the plugin and every plugin built on it are dropped,
        since they would replay with settings they never ran with; the status panel says
        so. No change but a new key is a rename, and the entries follow it. A new plugin
        changes nothing.

        :param history: the plugin's saved state, carrying its key
        :type history: Dict[str, Any]
        :param delete_key: the key it had before a rename, or "" or None
        :type delete_key: Optional[str]
        """
        key = history["key"]
        old_key = delete_key or key
        stored = self.plugin_history.get(old_key)
        if stored is None:
            return
        if self._settings_differ(stored.get("settings"), history.get("settings")):
            dropped = [
                self._rewrite_tab_entries(plugin, None)
                for plugin in [
                    old_key,
                    *self._plugins_built_on(history["metaclass"], key),
                ]
            ]
            if any(dropped):
                self.main_view.add_text_to_display(
                    f"{key} was edited, so its earlier runs are removed from the "
                    "history: run them again to save them in the session.",
                    self.__class__.__name__,
                )
        elif delete_key and delete_key != key:
            self._rewrite_tab_entries(delete_key, key)

    def _settings_differ(self, stored: Any, incoming: Any) -> bool:
        """
        Do two plugin settings differ in anything but the plugins they name?

        :param stored: the settings stored for the plugin
        :type stored: Any
        :param incoming: the settings it reports now
        :type incoming: Any
        :return: True if a setting other than a plugin reference differs
        :rtype: bool
        """
        if not isinstance(stored, dict) or not isinstance(incoming, dict):
            return stored != incoming
        references = set(self.main_model.get_available_plugins())
        return {k: v for k, v in stored.items() if k not in references} != {
            k: v for k, v in incoming.items() if k not in references
        }

    def _plugins_built_on(self, metaclass: str, key: str) -> List[str]:
        """
        Every plugin that depends on this one, directly or through another.

        :param metaclass: the plugin's family
        :type metaclass: str
        :param key: the plugin's key
        :type key: str
        :return: the dependents' keys
        :rtype: List[str]
        """
        instances = self.data_plugin_controller.get_plugin_instances()
        found: List[str] = []
        waiting = [(metaclass, key)]
        while waiting:
            family, name = waiting.pop()
            instance = instances.get(family, {}).get(name)
            if instance is None:
                continue
            for dependent in instance.get_dependents():
                if dependent[1] not in found:
                    found.append(dependent[1])
                    waiting.append(dependent)
        return found

    def _rewrite_tab_entries(self, key: str, new_key: Optional[str]) -> bool:
        """
        Drop or rename, in every open tab, the recorded entries naming a plugin.

        :param key: the plugin's key
        :type key: str
        :param new_key: its new key, or None to drop the entries
        :type new_key: Optional[str]
        :return: True if any tab changed
        :rtype: bool
        """
        changed = False
        self._rewriting_plugins = True
        try:
            for tab in self.analysis_tabs.values():
                if tab is not None and tab.rewrite_plugin_entries(key, new_key):
                    changed = True
        finally:
            self._rewriting_plugins = False
        return changed

    @log(logger=logger)
    def _renamed_history(
        self, delete_key: str, history: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Rebuild the plugin history with one entry renamed, keeping its position.

        Rebuilt rather than popped and reinserted, because a plugin's place in
        the history is its place in the session file and in everything restored
        from it. Popping the old key and adding the new one would move the
        renamed plugin to the end, so a rename would silently reorder the user's
        workspace.

        :param delete_key: The key being renamed away from.
        :type delete_key: str
        :param history: The renamed plugin's state, carrying its new key.
        :type history: Dict[str, Any]
        :return: A new history with the entry replaced where the old one sat.
        :rtype: Dict[str, Any]
        """
        renamed: Dict[str, Any] = {}
        for key, val in self.plugin_history.items():
            if key == delete_key:
                renamed[history.pop("key")] = history
            else:
                renamed[key] = val
        return renamed

    @log(logger=logger)
    def _sync_tab_session_state_into_history(self) -> None:
        """
        Snapshot each open analysis tab's state and actions into its plugin history entry.

        A tab may keep state beyond what MainController already tracks (e.g. Metadata
        and Protein build a filter list entirely on their own view) via
        ``MetaController.get_session_state()``, which defaults to returning nothing.
        This merges whatever a tab does return into its corresponding history entry so
        it round-trips through session save/load along with the rest of the tab's state.

        The tab's kept actions go in the entry as ``actions``, written here rather than
        through ``get_session_state``, which a tab may override without calling the base.
        """
        for subclass, tab in self.analysis_tabs.items():
            if tab is None:
                continue
            entry = self.plugin_history.get(subclass)
            if entry is None:
                continue
            state = tab.get_session_state()
            if state:
                entry.update(copy.deepcopy(state))
            entry["actions"] = self._actions_to_save(subclass, tab)

    def _actions_to_save(self, subclass: str, tab: MetaController) -> List[Any]:
        """
        The actions a tab's entry saves: what it was loaded with, until its history changes.

        A tab loaded from a session that the user has not replayed or worked in saves the
        session's actions, not yet replayed, so a Restore after a crash still offers them.
        Once its history changes, it saves what it ran, as the kept history.

        :param subclass: the tab's class name
        :type subclass: str
        :param tab: the tab
        :type tab: MetaController
        :return: the entries to save
        :rtype: List[Any]
        """
        loaded = tab.session_actions()
        if loaded is not None and subclass not in self._changed_since_load:
            return loaded
        return tab.kept_actions()

    @Slot(str, str, str)
    def handle_plugin_state_changed(
        self, metaclass: str, plugin_key: str, reason: str
    ) -> None:
        for val in self.analysis_tabs.values():
            if val:
                val.view.notify_plugin_state_changed(metaclass, plugin_key, reason)

    @log(logger=logger)
    @Slot(str, object)
    def update_tab_action_history(self, key: str, history: Any) -> None:
        """
        Save the session after a tab's history changed, with that tab as the last one.

        The history itself is read from the tab when the session is written
        (``_sync_tab_session_state_into_history``).

        :param key: the tab whose history changed
        :type key: str
        :param history: its live history, as the tab sends it
        :type history: Any
        """
        tab = self.analysis_tabs.get(key)
        made_for_the_user = self._rewriting_plugins or (
            tab is not None and tab.history_change_from_restore_replay()
        )
        if not made_for_the_user:
            self.last_tab = key
        self._changed_since_load.add(key)
        self._sync_tab_session_state_into_history()
        if not self._suppress_session_save:
            self.main_model.save_session(self.plugin_history, last_tab=self.last_tab)

    @log(logger=logger)
    @Slot(str)
    def instantiate_analysis_tab(self, subclass: str) -> None:
        """
        Instantiate a new analysis-tab controller of the given subclass and wire it into the app
        (add its page, sync the sidebar highlight to it, connect its signals, register it in
        plugin history), or reuse the existing instance if a tab of that type has already been
        instantiated.

        A subclass that is not installed is said on the status panel and nothing is opened.
        Exceptions raised while instantiating the controller itself are caught and logged here.
        Exceptions raised afterward, while wiring up or registering the new tab, are not caught
        by this method and will propagate to the caller.

        :param subclass: The class name of the MetaController subclass to instantiate (e.g. "RawDataController").
        :type subclass: str
        """
        new_analysis_tab = None
        history = {}

        if subclass in self.analysis_tabs.keys():
            self.logger.info(
                f"Analysis tab of type {subclass} already exists, use that one"
            )
        else:
            try:
                tab_class = self.main_model.get_plugin_classes("MetaController")[
                    subclass
                ]
            except KeyError:
                # A session saved by a later release, or one naming a user tab that
                # is no longer installed. Not an error of this run, so it is said on
                # the panel rather than raised as a dialog naming only the class.
                self.main_view.add_text_to_display(
                    f"The analysis tab {subclass} is not available in this version "
                    "of Poriscope.",
                    "MainController",
                )
                return
            try:
                # Instantiate the analysis tab
                new_analysis_tab = tab_class(self.main_model.get_available_plugins())
            except Exception as e:
                self.logger.error(f"Error instantiating analysis tab: {e}")
                return

        if new_analysis_tab is not None:
            history["key"] = subclass
            history["metaclass"] = "MetaController"
            history["subclass"] = subclass
            self.analysis_tabs[subclass] = new_analysis_tab

            view_name = new_analysis_tab.view.__class__.__name__
            self.main_view.add_page(view_name, self.analysis_tabs[subclass].view)
            # The button-click handlers that normally open a tab
            # (on_raw_data_view_click and friends) sync the sidebar highlight
            # themselves alongside emitting the signal that reaches here, so
            # this looks redundant for that path - but callers that reach this
            # method directly, like load_session restoring a saved session,
            # never go through a click handler at all, and the sidebar was
            # left showing nothing (or whatever was highlighted before) with no
            # tab actually behind it.
            self.main_view.sync_sidebar_highlight(view_name)

            # Connect other necessary signals and update plugins
            self.analysis_tabs[subclass].create_plugin.connect(
                self.data_plugin_controller.validate_and_instantiate_plugin
            )
            # Straight to the singleton, as create_plugin already was. There is no
            # return value to carry back - the old bus passed "", () as its return
            # function for both of these - and DataPluginController is constructed
            # once and never reassigned, so there is nothing for a relay to resolve.
            self.analysis_tabs[subclass].edit_plugin.connect(
                self.data_plugin_controller.edit_plugin_settings
            )
            self.analysis_tabs[subclass].delete_plugin.connect(
                self.data_plugin_controller.delete_plugin
            )
            self.analysis_tabs[subclass].plugin_state_changed.connect(
                self.handle_plugin_state_changed
            )
            self.analysis_tabs[subclass].add_text_to_display.connect(self.show_tab_text)
            self.analysis_tabs[subclass].replay_state_changed.connect(
                functools.partial(self.main_view.set_replay_available, view_name)
            )
            self.analysis_tabs[subclass].update_tab_action_history.connect(
                self.update_tab_action_history
            )
            # Instances before names, for the reason given in
            # update_available_plugins. A tab created after the plugins already exist -
            # which is what restoring a session does - would otherwise get a populated
            # combobox and an empty instance map.
            self.analysis_tabs[subclass].set_plugin_instances(
                self.data_plugin_controller.get_plugin_instances()
            )
            self.analysis_tabs[subclass].update_available_plugins(self.data_plugins)
            self.logger.debug(f"New analysis tab of type {subclass} added")
            self.update_plugin_history(history, "")

    @log(logger=logger)
    @Slot(str)
    def replay_tab_actions(self, page_name: str) -> None:
        """
        Continue the replay of the tab whose page is showing; Replay Actions' click.

        :param page_name: the page showing
        :type page_name: str
        """
        for tab in self.analysis_tabs.values():
            if tab.view.__class__.__name__ == page_name:
                tab.start_replay()
                return

    @log(logger=logger)
    @Slot(str, str)
    def show_tab_text(self, text: str, source: str) -> None:
        """
        Put an analysis tab's line on the status panel, unless the tab holds it back.

        Each tab's ``add_text_to_display`` is connected here, and the tab that sent the
        line says what to show: nothing while it replays, then its held lines together.
        The tab is found as the signal's sender rather than bound into the connection,
        because a connection is held on the Qt side, out of reach of Python's garbage
        collector: one that held the tab or this controller would keep both alive for good.

        :param text: the line
        :type text: str
        :param source: who sent it
        :type source: str
        """
        tab = self.sender()
        if not isinstance(tab, MetaController):
            return
        self._tab_writing = tab
        try:
            for line, line_source in tab.panel_text_to_show(text, source):
                self.main_view.add_text_to_display(line, line_source)
        finally:
            self._tab_writing = None

    @Slot()
    def _panel_moved_on(self) -> None:
        """
        Tell every tab but the one writing that the status panel has a new last line.

        A subset tab leaves out a repeat of its own last line; once another tab or the
        shell has written below it, that repeat has to be shown again.
        """
        for tab in self.analysis_tabs.values():
            if tab is not None and tab is not self._tab_writing:
                tab.panel_moved_on()

    @log(logger=logger)
    @Slot(str)
    def save_session(self, save_file: Optional[Union[str, Path]] = None) -> None:
        self._sync_tab_session_state_into_history()
        self.main_model.save_session(self.plugin_history, save_file, self.last_tab)

    def _report_unloadable_session(
        self, file_name: Optional[Union[str, Path]], refused: SessionRefused
    ) -> None:
        """
        Tell the user a session could not be loaded and why, at the level that fits who asked.

        A file the user picked logs ERROR, so a dialog says it did not load. Restore with
        nothing saved is routine, so it logs WARNING and says so on the status panel; a
        saved session Restore cannot read is said there with its reason.

        :param file_name: the file the user chose, or None for Restore Session
        :type file_name: Optional[Union[str, Path]]
        :param refused: what the model refused the file for
        :type refused: SessionRefused
        """
        if file_name:
            self.logger.error(f"{file_name} was not loaded: {refused.reason}")
            return
        if refused.missing:
            text = "There is no saved session to restore"
        else:
            text = f"The last saved session was not restored: {refused.reason}"
        self.logger.warning(text)
        self.main_view.add_text_to_display(text, self.__class__.__name__)

    def _show_what_reading_changed(self, loaded: LoadedSession) -> None:
        """
        Show the notes a session was read with, such as a plugin class renamed since.

        :param loaded: the session as the model read it
        :type loaded: LoadedSession
        """
        for note in loaded.notes:
            self.main_view.add_text_to_display(note, self.__class__.__name__)

    @log(logger=logger)
    @Slot(str)
    def load_session(self, file_name: Optional[Union[str, Path]] = None) -> None:
        """
        Load a saved session, replacing whatever is currently instantiated.

        Applying the loaded plugin history on top of an already-populated
        workspace collided with anything the current session already held
        under the same key or name - a plugin key already registered, a
        named filter already added - and surfaced as an "already exists"
        error for state the user never meant to keep. ``reset_session()``
        clears the workspace first, the same as it does for its own menu
        action, so a load always starts from nothing regardless of what was
        open before it. Both "Load Session" (a chosen file) and "Restore
        Session" (``file_name=None``, the last saved session) route through
        this same method.

        A message naming what was loaded is left on the status/log panel,
        since ``reset_session()`` above already leaves one there of its own -
        without this, the user would see that the workspace was cleared but
        not what, if anything, replaced it.

        :param file_name: Path to the session file to load, or None to
            restore the last saved session.
        :type file_name: Optional[Union[str, Path]]
        """
        self.logger.debug(f"Loading session from file {file_name}")
        try:
            loaded = self.main_model.load_session(file_name)
        except SessionRefused as refused:
            # Refused before reset_session(), so the workspace and the autosave are
            # left as they were.
            self._report_unloadable_session(file_name, refused)
            return
        self.reset_session()
        self._show_what_reading_changed(loaded)
        self.plugin_history = loaded.plugin_history
        self.last_tab = loaded.last_tab
        self.main_model.save_session(self.plugin_history, last_tab=self.last_tab)

        # Counted before the loop, which emits update_plugin_history and so can
        # change the dict it is iterating a copy of.
        entries = len(self.plugin_history)
        unrestored: List[str] = []
        # The entries as loaded: opening a tab replaces its entry in the history.
        loaded_entries = list(self.plugin_history.values())
        for key, plugin in list(self.plugin_history.items()):
            metaclass = plugin["metaclass"]
            subclass = plugin["subclass"]
            if metaclass == "MetaController":
                # reset_session() above has already cleared every tab, so this
                # is always a fresh instantiation - never one already open
                # whose live state should be left alone.
                try:
                    self.instantiate_analysis_tab(subclass)
                except Exception as e:
                    self.logger.error(
                        f"Unable to restore Analysis Tab {key} of type {subclass} due to {str(e)}"
                    )
                    unrestored.append(key)
                    continue
                tab = self.analysis_tabs.get(subclass)
                if tab is None:
                    # It did not open, and instantiate_analysis_tab has said why.
                    unrestored.append(key)
                    continue
                self._restore_tab(tab, plugin, file_name)
            else:
                settings = plugin.get("settings")
                try:
                    # No dialog can appear here - restore supplies both settings
                    # and key - so False means a reported failure, never a
                    # cancellation.
                    if not self.data_plugin_controller.validate_and_instantiate_plugin(
                        metaclass=metaclass,
                        subclass=subclass,
                        settings=settings,
                        key=key,
                    ):
                        unrestored.append(key)
                except Exception as e:
                    self.logger.error(
                        f"Unable to restore plugin {key} of type {metaclass}/{subclass} due to {str(e)}"
                    )
                    unrestored.append(key)

        # Write the restored workspace back out before announcing it. Restoring a
        # tab is two steps - instantiate_analysis_tab, then restore_session_state -
        # and only the first of them refreshes plugin_history, via the
        # update_plugin_history call it ends on. Each tab's entry is therefore
        # snapshotted while its filter list is still empty, and is only corrected by
        # the sync that the *next* tab's instantiation happens to trigger. The last
        # tab restored has no next tab, so the session saved during this loop
        # recorded it with no subset filters at all, and the restore after that one
        # lost them: Metadata kept its filters and Protein did not, purely because
        # Protein was opened second and so is restored second. Anything a tab
        # recorded while it was being restored is part of the load, not the user's work.
        self._changed_since_load.clear()
        self._sync_tab_session_state_into_history()
        self.main_model.save_session(self.plugin_history, last_tab=self.last_tab)
        self._show_last_tab()

        if file_name:
            message = f"Loaded session from {file_name}."
        else:
            message = "Restored last saved session."
        message += self._no_actions_note(loaded_entries, file_name)
        if unrestored:
            # Each failure has already been reported individually, but those
            # messages scroll and several of them are usually consequences of one
            # or two root causes - a parent that never instantiated takes its
            # dependents down with it. Without this the panel signed off with an
            # unqualified success line under ten error messages.
            message += (
                f" {len(unrestored)} of {entries} entries could not be restored "
                f"({', '.join(unrestored)}); see the messages above."
            )
        self.main_view.add_text_to_display(message, "MainController")
        self._offer_restore_replays()

    def _offer_restore_replays(self) -> None:
        """
        Ask which of the loaded tabs with saved actions to replay now, and start those.

        Every tab with actions is offered, ticked; the ticked ones start at once, each on
        its own, as Replay Actions starts one. A tab left out keeps its Replay Actions.
        """
        pages = [
            tab.view.__class__.__name__
            for tab in self.analysis_tabs.values()
            if tab.replay_available()
        ]
        if not pages:
            return
        for page in self.main_view.ask_which_tabs_to_replay(pages):
            self._start_restore_replay(page)

    def _start_restore_replay(self, page: str) -> None:
        """
        Start the replay of the tab whose page this is, as the restore dialog asked.

        :param page: the tab's page name
        :type page: str
        """
        for tab in self.analysis_tabs.values():
            if tab.view.__class__.__name__ == page:
                tab.start_replay(restore=True)
                return

    def _show_last_tab(self) -> None:
        """
        Show the tab the user last worked in before the session was saved.

        Restoring opens the tabs one after another, and each opening shows its page, so the
        last tab restored would otherwise be the one showing. With no last tab, or one that
        did not restore, the page is left as the restore left it. The highlight goes first:
        a page switch a walkthrough refuses puts it back on the page showing.
        """
        tab = self.analysis_tabs.get(self.last_tab)
        if tab is None:
            return
        page = tab.view.__class__.__name__
        self.main_view.sync_sidebar_highlight(page)
        self.main_view.switch_to_page(page)

    def _restore_tab(
        self,
        tab: MetaController,
        entry: Dict[str, Any],
        file_name: Optional[Union[str, Path]],
    ) -> None:
        """
        Give a freshly opened tab its saved state and, once, its saved actions.

        Read from the loaded entry: opening the tab replaced its entry in
        ``plugin_history`` with a bare one.

        :param tab: the tab just opened
        :type tab: MetaController
        :param entry: its entry as loaded
        :type entry: Dict[str, Any]
        :param file_name: the session file, or None for the autosave
        :type file_name: Optional[Union[str, Path]]
        """
        tab.restore_session_state(entry)
        tab.hold_session_actions(
            entry.get("actions"), str(file_name) if file_name else None
        )

    def _no_actions_note(
        self,
        loaded_entries: List[Dict[str, Any]],
        file_name: Optional[Union[str, Path]],
    ) -> str:
        """
        What the load message adds when the session's tabs hold no saved actions.

        A session saved before actions were kept says so. On Restore, the action history
        2.0 kept in its own file is said to be unreplayable, if it is there, and the line
        says the autosave has been saved in this version's format: this restore wrote each
        tab's ``actions`` into it, so the note does not come back. A file the user loaded is
        not rewritten, so a load says neither.

        :param loaded_entries: the session's entries as loaded
        :type loaded_entries: List[Dict[str, Any]]
        :param file_name: the session file, or None for Restore
        :type file_name: Optional[Union[str, Path]]
        :return: the sentences to add, or ""
        :rtype: str
        """
        loaded_tabs = [
            entry for entry in loaded_entries if entry["metaclass"] == TAB_METACLASS
        ]
        if not loaded_tabs or any("actions" in entry for entry in loaded_tabs):
            return ""
        note = " This session has no saved actions to replay."
        if file_name:
            return note
        if self.main_model.old_action_history_exists():
            note += (
                " The action history saved by an earlier version "
                "(tab_action_history.json) cannot be replayed."
            )
        return note + (
            " The autosave has been saved in this version's format, so this note will "
            "not appear again."
        )

    @log(logger=logger)
    @Slot()
    def send_analysis_tabs(self) -> None:
        """Send the list of instantiated analysis tabs to MainView."""
        self.logger.debug("Sending instantiated analysis tabs to MainView.")

        if not self.analysis_tabs:
            # Normal at startup and after a session reset, so debug: nothing for the
            # user to act on.
            self.logger.debug("No instantiated analysis tabs in MainController.")

        # Emit the correct signal with the current analysis tabs
        self.main_view.received_analysis_tabs.emit(self.analysis_tabs)
