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

import logging
import re
import sys
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from PySide6.QtCore import QRect, QSize, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QAction, QCloseEvent, QResizeEvent, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from poriscope.constants import __VERSION__
from poriscope.utils.LogDecorator import log
from poriscope.views.help import HelpCentre
from poriscope.views.settings_window import SettingsWindow
from poriscope.views.widgets.icon_menu_widget import IconMenuWidget
from poriscope.views.widgets.text_menu_widget import IconTextMenuWidget
from poriscope.views.widgets.walkthrough import (
    IntroDialog,
    NoTutorialDialog,
    Overlay,
    StepDialog,
)
from poriscope.views.widgets.walkthrough_mixin import (
    WalkthroughMixin,
    WalkthroughStep,
)


def tab_display_name(view_name: str) -> str:
    """
    Name an analysis tab as users read it, from its View's class name.

    The camel case is split into words and the ``View`` suffix dropped, so there is no
    list of names to keep: ``RawDataView`` is "Raw Data".

    :param view_name: the tab's View class name, which is also its page's name
    :type view_name: str
    :return: the tab's name in words
    :rtype: str
    """
    return re.sub(r"(?<!^)(?=[A-Z])", " ", view_name.removesuffix("View"))


class MainView(QMainWindow, WalkthroughMixin):
    """
    App-shell main window: hosts the menu bar, sidebar navigation, and the stacked pages for each instantiated analysis tab, and exposes the signals MainController relays to instantiate tabs/plugins, open Settings, and run the app-wide walkthrough.
    """

    # Signals
    instantiate_plugin = Signal(str, str)
    instantiate_analysis_tab = Signal(str)
    help_window_closed = Signal()
    #: A line has just been added to the status panel, whoever sent it.
    text_displayed = Signal()
    save_session = Signal(str)
    load_session = Signal(object)
    update_logging_level = Signal(int)
    get_shared_data_server = Signal()
    get_user_plugin_location = Signal()
    get_shared_logging_level = Signal()
    update_data_server_location = Signal(str)
    update_user_plugin_location = Signal(str)
    clear_cache = Signal()
    abort_all_analysis = Signal()
    reset_app_config = Signal()
    reset_session = Signal()
    request_analysis_tabs = Signal()
    received_analysis_tabs = Signal(dict)
    #: The page showing, when Replay Actions is clicked.
    replay_actions_requested = Signal(str)

    logger = logging.getLogger(__name__)

    # Constructor and Initial Setup
    def __init__(self, available_plugins: Dict[str, List[str]]) -> None:
        super().__init__()
        self._init_walkthrough()
        self.setWindowTitle(f"Poriscope {__VERSION__}")
        self.setGeometry(100, 100, 1200, 750)
        self.setMinimumSize(QSize(1150, 750))
        self.available_plugins = available_plugins
        self.pages: Dict[str, Dict[str, Any]] = {}
        self.received_analysis_tabs.connect(self.populate_plugins_menu)
        self.setup_menubar()
        self._milestone_dialog: Optional[QWidget] = None
        self._expected_next_view: Optional[str] = None
        self._plugins_menu_anchor: Optional[QWidget] = None
        self.setup_ui()
        self.toggle_in_progress = False
        self.help_window: Optional[HelpCentre] = None
        self.settings_window: Optional[SettingsWindow] = None
        self._analysis_proxy: Optional[QWidget] = None
        self.setup_settings_window_connections()

    # UI Setup Methods
    @log(logger=logger)
    def setup_ui(self) -> None:
        central_widget = QWidget(self)
        self.setCentralWidget(central_widget)
        self.gridLayout = QGridLayout(central_widget)
        self.gridLayout.setContentsMargins(0, 0, 0, 0)
        self.gridLayout.setSpacing(0)

        # Sidebar
        self.icon_menu_container = self.create_container(65, "black")
        self.icon_menu_widget = IconMenuWidget(self)
        self.icon_menu_container.layout().addWidget(self.icon_menu_widget)
        self.gridLayout.addWidget(self.icon_menu_container, 0, 0)

        self.text_menu_container = self.create_container(200, "white")
        self.text_menu_widget = IconTextMenuWidget(self)
        self.text_menu_container.layout().addWidget(self.text_menu_widget)
        self.gridLayout.addWidget(self.text_menu_container, 0, 1)

        # Text Display
        self.text_display_container = self.create_container(300)
        self.text_display_widget = QTextEdit(self)
        self.text_display_widget.setReadOnly(True)
        self.text_display_widget.setStyleSheet(
            """
            QTextEdit {
                background: transparent;
                border: none;
                font: 14px;
                padding: 5px;
                outline: none;
            }
        """
        )
        self.text_display_widget.setPlainText("")

        scroll_area = QScrollArea(self)
        scroll_area.setWidget(self.text_display_widget)
        scroll_area.setWidgetResizable(True)
        self.text_display_container.layout().addWidget(scroll_area)
        # Continues the replay of the tab showing; enabled only for a tab that has one
        # to continue, per page.
        self.replay_actions_button = QPushButton("Replay Actions", self)
        self.replay_actions_button.setEnabled(False)
        self.replay_actions_button.clicked.connect(self.on_replay_actions_click)
        self.text_display_container.layout().addWidget(self.replay_actions_button)
        self._replay_available: Dict[str, bool] = {}
        self.gridLayout.addWidget(self.text_display_container, 0, 3)

        # Ensure menu is visible
        self.text_menu_container.setVisible(False)
        self.icon_menu_container.setVisible(True)
        self.menuBar().setVisible(True)

        self.setup_stacked_widget(self.gridLayout)
        self.connect_signals()

    # Add custom logic to built-in Qt method resizeEvent -reason why setColumnStretch does not work
    @log(logger=logger)
    def resizeEvent(self, event: QResizeEvent) -> None:
        """
        Ensures that the text display container always takes 20% of the screen width.

        event : QResizeEvent

        The event containing the new and old window sizes. It is automatically created
        and dispatched by Qt's event system whenever a widget (such as a QMainWindow) is resized.
        """
        total_width = self.width()
        text_display_width = int(total_width * 0.2)  # 20% of total width
        self.text_display_container.setFixedWidth(
            text_display_width
        )  # Set width dynamically
        super().resizeEvent(event)  # ensur standard resizing behavior is not broken

    @log(logger=logger)
    @Slot(str, str)
    def add_text_to_display(self, text: str, source: str) -> None:
        """
        Append a status message to the panel and scroll to it.

        Each line is stamped with the wall-clock time it arrived. Without it two
        identical messages are indistinguishable from one: a refused plot reported
        twice looks exactly like the panel not having changed at all, which is
        precisely how one was read as never having been reported.

        :param text: the message to show; an empty one is ignored
        :type text: str
        :param source: the class that raised it, shown before the message
        :type source: str
        :return: None
        :rtype: None
        """
        if text:
            stamp = datetime.now().strftime("%H:%M:%S")
            self.text_display_widget.append(f"[{stamp}] {source}: {text}\n")
            cursor = self.text_display_widget.textCursor()  # Get current text cursor
            cursor.movePosition(
                QTextCursor.MoveOperation.End
            )  # Move cursor to the end of the text
            self.text_display_widget.setTextCursor(cursor)  # Set the cursor position
            self.text_display_widget.ensureCursorVisible()  # Ensure the cursor is visible (scroll down)
            self.text_displayed.emit()

    @log(logger=logger)
    def clear_display(self) -> None:
        """Empty the status/log panel, as it is on a fresh launch."""
        self.text_display_widget.setPlainText("")

    @log(logger=logger)
    def close_help_window(self) -> None:
        """Close the floating Help window if it is open, as none is on a fresh launch."""
        if self.help_window is not None:
            self.help_window.close()

    # Signal Connection Setup
    @log(logger=logger)
    def connect_signals(self) -> None:
        icon_text_signals = [
            ("rawDataToggled", self.text_menu_widget.setRawDataChecked),
            ("eventAnalysisToggled", self.text_menu_widget.setEventAnalysisChecked),
            ("metadataToggled", self.text_menu_widget.setMetadataChecked),
            ("pluginsToggled", self.text_menu_widget.setPluginsChecked),
            ("helpToggled", self.text_menu_widget.setHelpChecked),
            ("settingsToggled", self.text_menu_widget.setSettingsChecked),
            ("menuToggled", self.toggle_menu_widgets),
        ]

        for signal, slot in icon_text_signals:
            getattr(self.icon_menu_widget, signal).connect(slot)
            getattr(self.text_menu_widget, signal).connect(slot)

        self.text_menu_widget.menuToggled.connect(
            lambda: QTimer.singleShot(100, self.icon_menu_widget.uncheckMenuButton)
        )

        page_switch_signals = [
            ("switchToRawData", self.on_raw_data_view_click),
            ("switchToEventAnalysis", self.on_event_analysis_click),
            ("switchToMetadata", self.on_metadata_click),
            ("switchToSettings", self.on_settings_button_click),
            ("switchToHelp", self.on_help_button_click),
            ("switchToPlugins", self.on_plugins_button_click),
        ]
        for signal, handler in page_switch_signals:
            getattr(self.text_menu_widget, signal).connect(handler)
            getattr(self.icon_menu_widget, signal).connect(handler)

        # Connect help window close event to emit signal
        self.help_window_closed.connect(self.icon_menu_widget.setHelpUnchecked)
        self.help_window_closed.connect(self.text_menu_widget.setHelpUnchecked)

    @log(logger=logger)
    def setup_settings_window_connections(self) -> None:
        self.settings_window = SettingsWindow()
        self.settings_window.get_shared_server_location.connect(self.get_data_server)
        self.settings_window.update_data_server_location.connect(
            self.update_data_server
        )
        self.settings_window.get_user_plugin_folder_location.connect(
            self.get_user_plugin_folder
        )
        self.settings_window.update_user_plugin_location.connect(
            self.update_user_plugin_folder
        )
        self.settings_window.get_shared_logging_level.connect(self.get_logging_level)
        self.settings_window.update_log_level.connect(self.update_log_level)
        self.settings_window.clear_cache.connect(self.handle_clear_cache)
        self.settings_window.reset_app_config.connect(self.handle_reset_app_config)

    # Event Handling Methods
    @log(logger=logger)
    @Slot()
    def handle_clear_cache(self) -> None:
        self.clear_cache.emit()

    @log(logger=logger)
    @Slot()
    def handle_reset_app_config(self) -> None:
        """Relay the settings window's reset request to the controller."""
        self.reset_app_config.emit()

    @log(logger=logger)
    def on_reset_session_button_click(self) -> None:
        """
        Confirm, then ask for the workspace to be returned to a fresh start.

        Confirmed because it closes every open tab and deletes every configured
        plugin. The saved session files are untouched, so Restore Session brings
        the workspace back - but only until something replaces it. plugin_history
        .json is a live mirror rewritten on every plugin or tab change, and the
        in-memory history is empty after a reset, so the next thing the user sets
        up overwrites what Restore would have read. That is equally true after
        launching the application, and is not introduced here; the prompt states
        the condition rather than the code papering over it.
        """
        reply = QMessageBox.question(
            self,
            "Reset Session",
            "Close all tabs and remove all configured plugins?\n\n"
            "This gives you the same clean workspace as restarting "
            "Poriscope, without restarting it. Your already saved sessions "
            "stay intact.\n\n"
            "Restore Session still reloads your last workspace, so long as "
            "it is your next action - opening a tab or adding a plugin "
            "replaces it.",
            QMessageBox.Ok | QMessageBox.Cancel,
        )
        if reply == QMessageBox.Ok:
            self.reset_session.emit()

    @log(logger=logger)
    @Slot(int)
    def update_log_level(self, level: int) -> None:
        self.logger.debug("Emitting update_logging_level with new level: %s", level)
        self.update_logging_level.emit(level)

    @log(logger=logger)
    @Slot()
    def get_data_server(self) -> None:
        self.get_shared_data_server.emit()

    @log(logger=logger)
    @Slot()
    def get_user_plugin_folder(self) -> None:
        self.get_user_plugin_location.emit()

    @log(logger=logger)
    @Slot()
    def get_logging_level(self) -> None:
        self.get_shared_logging_level.emit()

    @log(logger=logger)
    def set_data_server(self, data_server: str) -> None:
        if self.settings_window is not None:
            self.settings_window.set_data_server(data_server)
        else:
            raise AttributeError("Cannot set data server without a settings winddow!")

    @log(logger=logger)
    def set_user_plugin_location(self, user_plugin_loc: str) -> None:
        if self.settings_window is not None:
            self.settings_window.set_user_plugin_location(user_plugin_loc)
        else:
            raise AttributeError(
                "Cannot set user plugin folder without a settings winddow!"
            )

    @log(logger=logger)
    def set_logging_level(self, level: int) -> None:
        if self.settings_window is not None:
            self.settings_window.set_logging_level(level)
        else:
            raise AttributeError("Cannot set logging level without a settings winddow!")

    @log(logger=logger)
    @Slot(str)
    def update_data_server(self, data_server: str) -> None:
        self.update_data_server_location.emit(data_server)

    @log(logger=logger)
    @Slot(str)
    def update_user_plugin_folder(self, user_plugin_loc: str) -> None:
        self.update_user_plugin_location.emit(user_plugin_loc)

    # Menus
    @Slot()
    def toggle_menu_widgets(self) -> None:
        if self.toggle_in_progress:
            return
        self.toggle_in_progress = True

        self.icon_menu_container.setVisible(not self.icon_menu_container.isVisible())
        self.text_menu_container.setVisible(not self.text_menu_container.isVisible())

        QTimer.singleShot(300, self.reset_toggle_flag)

    @log(logger=logger)
    def reset_toggle_flag(self) -> None:
        self.toggle_in_progress = False

    @log(logger=logger)
    def reset_sidebar_layout(self) -> None:
        """Collapse the sidebar back to its default icon-only layout, as it is on a fresh launch."""
        self.icon_menu_container.setVisible(True)
        self.text_menu_container.setVisible(False)

    @log(logger=logger)
    def setup_menubar(self) -> None:
        self.menu = self.menuBar()
        file_menu = self.menu.addMenu("File")
        data_menu = self.menu.addMenu("Data")
        analysis_menu = self.menu.addMenu("Analysis")
        help_menu = self.menu.addMenu("Help")

        self.add_menu_action(
            file_menu, "Restore Session", self.on_restore_session_button_click
        )
        self.add_menu_action(
            file_menu, "Save Session", self.on_save_session_button_click
        )
        self.add_menu_action(
            file_menu, "Load Session", self.on_load_session_button_click
        )
        self.add_menu_action(
            file_menu, "Reset Session", self.on_reset_session_button_click
        )
        self.add_menu_action(file_menu, "Settings", self.on_settings_button_click)

        self.add_menu_action(help_menu, "Help", self.on_help_button_click)
        self.add_menu_action(help_menu, "Tutorial", self.show_walkthrough_intro)

        data_submenu = data_menu.addMenu("Load Timeseries")
        self.add_plugin_actions(
            data_submenu, "MetaReader", self.on_load_timeseries_button_click
        )

        data_submenu = data_menu.addMenu("Load Events")
        self.add_plugin_actions(
            data_submenu, "MetaEventLoader", self.on_load_events_button_click
        )

        data_submenu = data_menu.addMenu("Load Event Database")
        self.add_plugin_actions(
            data_submenu, "MetaDatabaseLoader", self.on_load_metadata_button_click
        )

        data_submenu = data_menu.addMenu("Load Conditioning Experiment")
        self.add_plugin_actions(
            data_submenu,
            "MetaConditioningLoader",
            self.on_load_conditioning_button_click,
        )

        filter_submenu = analysis_menu.addMenu("New Filter")
        self.add_plugin_actions(
            filter_submenu, "MetaFilter", self.on_load_filter_button_click
        )

        writer_submenu = data_menu.addMenu("Load Writer")
        self.add_plugin_actions(
            writer_submenu, "MetaWriter", self.on_load_writer_button_click
        )

        db_writer_submenu = data_menu.addMenu("Load Database Writer")
        self.add_plugin_actions(
            db_writer_submenu, "MetaDatabaseWriter", self.on_load_db_writer_button_click
        )

        analysis_submenu = analysis_menu.addMenu("New Analysis Tab")
        self.add_plugin_actions(
            analysis_submenu, "MetaController", self.on_load_analysis_tab_button_click
        )

        eventfinder_submenu = analysis_menu.addMenu("New Event Finder")
        self.add_plugin_actions(
            eventfinder_submenu,
            "MetaEventFinder",
            self.on_load_eventfinder_button_click,
        )

        eventfitter_submenu = analysis_menu.addMenu("New Event Fitter")
        self.add_plugin_actions(
            eventfitter_submenu,
            "MetaEventFitter",
            self.on_load_eventfitter_button_click,
        )

        self.add_menu_action(
            analysis_menu, "Abort Analysis", self.on_abort_analysis_click
        )

    @log(logger=logger)
    def add_menu_action(
        self, menu: QMenu, action_name: str, slot: Callable[..., Any]
    ) -> None:
        # Parented to the menu, not the window: a menu destroys the actions it
        # owns, so rebuilding the menu bar cannot leave them behind.
        action = QAction(action_name, menu)
        action.setStatusTip(action_name)
        action.triggered.connect(slot)
        menu.addAction(action)

    @log(logger=logger)
    def refresh_available_plugins(
        self, available_plugins: Dict[str, List[str]]
    ) -> None:
        """
        Replace the plugin lists behind the menus and rebuild the menu bar.

        The menus are built once from the list handed in at construction, so a
        re-scan is invisible until they are rebuilt. Rebuilding is the whole
        menu bar rather than the plugin submenus alone: the submenus are created
        inline by ``setup_menubar`` and are not held anywhere that would let them
        be refilled individually.

        :param available_plugins: Plugin names keyed by metaclass.
        :type available_plugins: Dict[str, List[str]]
        """
        # clear() destroys the top-level menus it owns and, now that actions are
        # parented to their menu, the actions with them. It does not take the
        # submenus built by addMenu(), which linger as children of this window -
        # measured at 13 per rebuild. Collect the menus first and destroy
        # whatever clear() left behind; the ones it did destroy raise
        # RuntimeError, which is the signal that there is nothing left to do.
        stale_menus = self.findChildren(QMenu)

        self.available_plugins = available_plugins
        self.menuBar().clear()
        self.setup_menubar()

        for menu in stale_menus:
            try:
                menu.deleteLater()
            except RuntimeError:
                pass  # already destroyed by clear()

    @log(logger=logger)
    def add_plugin_actions(
        self, menu: QMenu, plugin_type: str, slot: Callable[..., Any]
    ) -> None:
        for name in self.available_plugins[plugin_type]:
            # Parented to the menu, not the window - see add_menu_action.
            action = QAction(name, menu)
            action.setStatusTip(f"Load a new {name}")
            action.triggered.connect(
                lambda checked=False, name=name: slot(subclass=name)
            )
            menu.addAction(action)

    # Widgets

    @log(logger=logger)
    def create_container(self, width: int, color: Optional[str] = None) -> QWidget:
        container = QWidget()
        if color is not None:
            container.setStyleSheet(f"background-color: {color}; border-radius: 8px;")
        container.setFixedWidth(width)
        container.setLayout(QVBoxLayout())
        container.layout().setContentsMargins(0, 0, 0, 0)
        return container

    # Button Actions
    @log(logger=logger)
    def on_help_button_click(self) -> None:
        if self._guided_tour_active():
            self._refuse_page_switch(
                "Walkthrough or milestone active. The Help window is blocked."
            )
            # The Help icon is not in the page group, so it does not go off by itself.
            self.icon_menu_widget.setHelpUnchecked()
            self.text_menu_widget.setHelpUnchecked()
            return
        if self.help_window is None:
            self.help_window = HelpCentre()
            self.help_window.show()
            self.help_window.closeEvent = self.on_help_window_closed
        else:
            # Already open: bring it to the front rather than doing nothing.
            self.help_window.raise_()
            self.help_window.activateWindow()
        # Highlighted for as long as the window is open, however it was opened.
        self.icon_menu_widget.setHelpChecked(True)
        self.text_menu_widget.setHelpChecked(True)

    @log(logger=logger)
    def on_help_window_closed(self, event: QCloseEvent) -> None:
        self.help_window = None
        self.help_window_closed.emit()
        event.accept()

    @log(logger=logger)
    def on_load_timeseries_button_click(self, subclass: str) -> None:
        self.logger.info(f"Loading timeseries for subclass: {subclass}")
        self.instantiate_plugin.emit("MetaReader", subclass)
        # self.instantiate_analysis_tab.emit(subclass)

    @log(logger=logger)
    def on_load_events_button_click(self, subclass: str) -> None:
        self.logger.info(f"Loading events for subclass: {subclass}")
        self.instantiate_plugin.emit("MetaEventLoader", subclass)
        # self.instantiate_analysis_tab.emit(subclass)

    @log(logger=logger)
    def on_load_conditioning_button_click(self, subclass: str) -> None:
        self.instantiate_plugin.emit("MetaConditioningLoader", subclass)

    @log(logger=logger)
    def on_load_metadata_button_click(self, subclass: str) -> None:
        self.logger.info(f"Loading events for subclass: {subclass}")
        self.instantiate_plugin.emit("MetaDatabaseLoader", subclass)
        # self.instantiate_analysis_tab.emit(subclass)

    @log(logger=logger)
    def on_load_eventfinder_button_click(self, subclass: str) -> None:
        self.logger.info("Loading eventfinder")
        self.instantiate_plugin.emit("MetaEventFinder", subclass)

    @log(logger=logger)
    def on_load_eventfitter_button_click(self, subclass: str) -> None:
        self.logger.info("Loading eventfitter")
        self.instantiate_plugin.emit("MetaEventFitter", subclass)

    @log(logger=logger)
    def on_save_session_button_click(self) -> None:
        save_file = self.get_save_file_name()
        if save_file:
            self.save_session.emit(save_file)

    @log(logger=logger)
    def on_load_session_button_click(self) -> None:
        starting_loc = ""
        file_path = None
        file_path, _ = QFileDialog.getOpenFileName(
            self, "Select File", starting_loc, "JSON Files (*.json);;All Files (*)"
        )
        if file_path:
            self.load_session.emit(file_path)

    @log(logger=logger)
    def on_restore_session_button_click(self) -> None:
        self.load_session.emit(None)

    @log(logger=logger)
    def on_load_filter_button_click(self, subclass: str) -> None:
        self.logger.info(f"Loading filter {subclass}")
        self.instantiate_plugin.emit("MetaFilter", subclass)

    @log(logger=logger)
    def on_raw_data_view_click(self) -> None:
        self.on_load_analysis_tab_button_click("RawDataController")
        self._request_page_switch("RawDataView")

    @log(logger=logger)
    def on_event_analysis_click(self) -> None:
        self.on_load_analysis_tab_button_click("EventAnalysisController")
        self._request_page_switch("EventAnalysisView")

    @log(logger=logger)
    def on_metadata_click(self) -> None:
        self.on_load_analysis_tab_button_click("MetadataController")
        self._request_page_switch("MetadataView")

    @log(logger=logger)
    def on_plugins_button_click(self) -> None:
        """Emit signal to request analysis tabs from MainController."""
        if self._guided_tour_active():
            self._refuse_page_switch(
                "Walkthrough or milestone active. The analysis tabs list is blocked."
            )
            return
        self.logger.info("Plugins button clicked - requesting analysis tabs.")
        # Capture the widget that triggered this click now, since by the time
        # populate_plugins_menu runs (after an async round-trip through
        # MainController via received_analysis_tabs), self.sender() there
        # would resolve to this MainView instance instead of the button.
        self._plugins_menu_anchor = self.sender()
        self.request_analysis_tabs.emit()  # Ask MainController for the list of instantiated tabs
        self.logger.info("request_analysis_tabs signal emitted.")

    @log(logger=logger)
    def populate_plugins_menu(self, analysis_tabs: Dict[str, Any]) -> None:
        """Dynamically generates a dropdown menu when MainController responds."""
        self.logger.info(
            f"populate_plugins_menu called with {len(analysis_tabs)} analysis tabs."
        )

        menu = QMenu(self)

        if not analysis_tabs:
            # Normal at startup and after a session reset, so not a warning.
            self.logger.debug("No analysis tabs available.")
            no_tabs_action = QAction("No analysis tabs available", self)
            no_tabs_action.setEnabled(False)
            menu.addAction(no_tabs_action)
        else:
            for subclass, tab_instance in analysis_tabs.items():
                view_name = (
                    tab_instance.view.__class__.__name__
                )  # Get corresponding view name
                self.logger.debug(
                    f"Adding analysis tab to menu: {subclass} -> {view_name}"
                )

                action = QAction(subclass, self)
                action.triggered.connect(
                    lambda checked=False, p=view_name: self.handle_menu_click(p)
                )
                menu.addAction(action)

        button = self._plugins_menu_anchor
        if button:
            menu_pos = button.mapToGlobal(
                button.rect().topLeft()
            )  # Start from the top left of the button
            horizontal_shift = 10  # Shift the menu to the right by 10 pixels
            menu_pos.setX(menu_pos.x() + horizontal_shift)  # Apply the horizontal shift

            vertical_shift = (
                button.rect().height() // 2
            )  # Adjust vertically to align with the middle of the button
            menu_height = (
                menu.sizeHint().height()
            )  # Get menu's height for further adjustments
            menu_pos.setY(
                menu_pos.y() + vertical_shift - (menu_height // 2)
            )  # Center the menu vertically relative to the button

            menu.exec(menu_pos)
            # exec() returns once the menu closes, whether or not an item was chosen.
            self._restore_sidebar_highlight()

    @log(logger=logger)
    def handle_menu_click(self, page_name: str) -> None:
        """Handles clicks on the menu items and switches to the correct view page."""
        self.logger.info(f"Menu item clicked: {page_name}")
        self._request_page_switch(page_name)

    @log(logger=logger)
    def on_settings_button_click(self) -> None:
        allowed, reason = self._check_page_switch("Settings")
        if not allowed:
            self._refuse_page_switch(reason)
            return
        self.add_page("Settings", self.settings_window)
        self.switch_to_page("Settings")
        self.get_logging_level()
        self.logger.info("Settings button pressed")

    @log(logger=logger)
    def on_load_writer_button_click(self, subclass: str) -> None:
        self.instantiate_plugin.emit("MetaWriter", subclass)

    @log(logger=logger)
    def on_load_db_writer_button_click(self, subclass: str) -> None:
        self.instantiate_plugin.emit("MetaDatabaseWriter", subclass)

    @log(logger=logger)
    def on_load_analysis_tab_button_click(self, subclass: str) -> None:
        dedicated_view_for_subclass = {
            "RawDataController": "RawDataView",
            "EventAnalysisController": "EventAnalysisView",
            "MetadataController": "MetadataView",
        }
        page_name = dedicated_view_for_subclass.get(subclass, "Plugins")
        # A tab without a dedicated sidebar button opens a page named after its
        # view class, which follows the controller's name (ClusteringController
        # -> ClusteringView); "Plugins" is only the highlight key, not a page.
        target_page = dedicated_view_for_subclass.get(
            subclass, subclass.removesuffix("Controller") + "View"
        )
        allowed, reason = self._check_page_switch(target_page)
        if not allowed:
            self._refuse_page_switch(reason)
            return
        already_open = target_page in self.pages
        self.instantiate_analysis_tab.emit(subclass)
        self.sync_sidebar_highlight(page_name)
        if already_open:
            # A new tab's page is shown as it is added; an open one has to be gone to,
            # or the highlight moves and the page stays where it was.
            self.switch_to_page(target_page)

    # Page management
    @log(logger=logger)
    def setup_stacked_widget(self, gridLayout: QGridLayout) -> None:
        combined_widgets_frame = QFrame()
        combined_widgets_frame.setMinimumWidth(300)
        gridLayout.addWidget(combined_widgets_frame, 0, 2)

        combined_layout = QVBoxLayout(combined_widgets_frame)
        combined_layout.setContentsMargins(0, 0, 0, 0)
        combined_layout.setSpacing(0)

        container_widget = QWidget()
        container_layout = QVBoxLayout(container_widget)
        container_layout.setContentsMargins(0, 0, 0, 0)
        container_layout.setSpacing(0)

        self.stacked_widget_frame = QFrame()
        stacked_widget_layout = QVBoxLayout(self.stacked_widget_frame)
        # self.stacked_widget_frame.setStyleSheet("background-color: red;")
        stacked_widget_layout.setContentsMargins(10, 0, 10, 10)

        self.stackedWidget = QStackedWidget()
        stacked_widget_layout.addWidget(self.stackedWidget)
        stacked_widget_layout.setSpacing(0)

        self.page_title_label = QLabel("Home", self)
        self.page_title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.page_title_label.setStyleSheet(
            """
            font-weight: bold;
            font-size: 12px;
            margin: 0px;
            padding: 0px;
        """
        )
        self.page_title_label.setFixedHeight(20)
        self.page_title_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        container_layout.addWidget(self.page_title_label)

        container_layout.addWidget(self.stacked_widget_frame)
        combined_layout.addWidget(container_widget)

        # Ensure an initial valid page
        default_page = QLabel("", self)
        default_page.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.add_page("MainView", default_page)

        self.switch_to_page("MainView")

    @log(logger=logger)
    def add_page(self, page_name: str, widget_instance: QWidget) -> None:
        existing_page_info = self.pages.get(page_name)
        if existing_page_info is not None:
            # Reusing page_name would otherwise leak the previous wrapper
            # QWidget: addWidget() below always creates a new one, and
            # reparenting widget_instance into it empties the old wrapper
            # without ever removing it from the stack.
            old_page = self.stackedWidget.widget(existing_page_info["index"])
            if old_page is not None:
                self.stackedWidget.removeWidget(old_page)
                old_page.deleteLater()
                # The stack renumbers every page after the one removed.
                self._reindex_pages()

        page = QWidget()
        page.setObjectName(page_name)
        page_layout = QVBoxLayout(page)
        page.setLayout(page_layout)
        page.layout().setContentsMargins(0, 0, 0, 0)
        page.layout().addWidget(widget_instance)

        self.pages[page_name] = {
            "index": self.stackedWidget.addWidget(page),
            "widget": widget_instance,
        }
        self.switch_to_page(page_name)  # Switch to the newly added page
        self.logger.info(f"Leaving addPage for '{page_name}'")

    @log(logger=logger)
    def remove_pages_except(self, keep: Sequence[str]) -> None:
        """
        Remove every registered page except those named, and reindex the rest.

        Used to return the window to its just-launched state without restarting.
        Anything not named to keep is destroyed along with its wrapper - see
        ``close_settings_page()`` first if Settings' page is among them, since
        its widget is a reusable singleton rather than something disposable.

        :param keep: Page names to leave in place.
        :type keep: Sequence[str]
        """
        keep_names = set(keep)
        doomed = {n for n in self.pages if n not in keep_names}

        # Every widget is resolved before any is removed. removeWidget()
        # renumbers the stack, so a cached index read after the first removal
        # points at the wrong widget - which removes the wrong page silently
        # rather than failing.
        for page in self._pages_named(doomed):
            self.stackedWidget.removeWidget(page)
            page.deleteLater()

        for page_name in doomed:
            del self.pages[page_name]
            self._replay_available.pop(page_name, None)
            self.logger.debug(f"Removed page '{page_name}'")

        self._reindex_pages()

    def _pages_named(self, names: Set[str]) -> List[QWidget]:
        """
        Find the stacked widgets whose page names are in the given set.

        Matching on the wrapper's ``objectName`` rather than on a cached index,
        because indices are exactly what stops being trustworthy the moment a
        widget is removed. Returns a list rather than a generator so the caller
        holds every widget before it removes any.

        :param names: The page names to find.
        :type names: Set[str]
        :return: The matching page wrappers, in stack order.
        :rtype: List[QWidget]
        """
        found = []
        for index in range(self.stackedWidget.count()):
            page = self.stackedWidget.widget(index)
            if page is not None and page.objectName() in names:
                found.append(page)
        return found

    def _reindex_pages(self) -> None:
        """
        Re-derive every cached page index from the stack's current order.

        Not optional after a removal. ``self.pages`` caches each page's index
        into the QStackedWidget, and the stack renumbers whatever follows a
        widget it removes - so without this, every page after the first removal
        would switch to the wrong widget. The indices are read back off the
        stack and matched by name, rather than being arithmetic guesses about
        what shifted.
        """
        for index in range(self.stackedWidget.count()):
            page = self.stackedWidget.widget(index)
            if page is not None and page.objectName() in self.pages:
                self.pages[page.objectName()]["index"] = index

    @log(logger=logger)
    def close_settings_page(self) -> None:
        """
        Detach the Settings widget from its page wrapper, if it is currently open.

        ``self.settings_window`` is a MainView-level singleton created once in
        ``__init__``, not a per-open instance the way an analysis tab's view
        is. ``add_page`` reparents it as a Qt child of a disposable page
        wrapper, so destroying that wrapper (e.g. via ``remove_pages_except``)
        without detaching first would destroy the singleton along with it -
        leaving every other reference to it (``set_data_server``,
        ``set_user_plugin_location``, ``set_logging_level``, and the reopen
        path itself, all guarded only with an ``is not None`` check) pointing
        at a deleted C++ object. Detaching first keeps it alive and reusable
        the next time Settings is opened - ``add_page`` builds it a fresh
        wrapper either way, the same as if Settings had never been opened.
        """
        if "Settings" not in self.pages or self.settings_window is None:
            return
        wrapper = self.settings_window.parentWidget()
        if wrapper is not None and wrapper.layout() is not None:
            wrapper.layout().removeWidget(self.settings_window)
        self.settings_window.setParent(None)

    def _check_page_switch(self, page_name: str) -> Tuple[bool, Optional[str]]:
        """
        Decide whether switch_to_page(page_name) would currently proceed.

        Pure predicate - never touches walkthrough or milestone state. A caller that performs
        work before invoking switch_to_page (instantiating an analysis tab, syncing the
        sidebar highlight) should check this first and skip that work entirely when it
        refuses, rather than doing it and then discovering the refusal only inside
        switch_to_page itself.

        :param page_name: Name of the page a switch is being considered for.
        :type page_name: str
        :return: Whether the switch would proceed, and the log message to emit if not.
        :rtype: Tuple[bool, Optional[str]]
        """
        if getattr(self, "_walkthrough_active", False):
            if not (self._expected_next_view and page_name == self._expected_next_view):
                return (
                    False,
                    f"Walkthrough is active. Page switch to '{page_name}' blocked.",
                )
        if self._milestone_dialog is not None:
            if self._expected_next_view != page_name:
                return False, (
                    f"Milestone active. Cannot switch to '{page_name}' "
                    f"(expected: '{self._expected_next_view}')."
                )
        return True, None

    def _guided_tour_active(self) -> bool:
        """
        Tell whether a walkthrough or milestone dialog is currently holding the app.

        :return: True while a walkthrough is active or a milestone dialog is showing.
        :rtype: bool
        """
        return (
            getattr(self, "_walkthrough_active", False)
            or self._milestone_dialog is not None
        )

    @log(logger=logger)
    def _refuse_page_switch(self, reason: Optional[str]) -> None:
        """
        Log why a page switch was refused and put the sidebar back on the visible page.

        A sidebar button is checkable, so Qt moves its highlight at the moment of the
        click, before any handler can refuse. Without this the highlight would sit on a
        page that never opened.

        :param reason: The refusal message from _check_page_switch.
        :type reason: Optional[str]
        """
        self.logger.info(reason)
        self._restore_sidebar_highlight()

    @log(logger=logger)
    def _restore_sidebar_highlight(self) -> None:
        """
        Point the sidebar highlight at the page that is showing.

        For a click that does not switch pages (the analysis-tabs dropdown) or whose
        switch was refused, Qt has already moved the highlight to the clicked button. A main page or a page with no button leaves nothing highlighted.
        """
        current_page = self.get_current_view()
        if current_page not in self.pages or current_page == "MainView":
            self.clear_sidebar_highlight()
        elif current_page == "Settings":
            self.icon_menu_widget.setSettingsChecked(True)
            self.text_menu_widget.setSettingsChecked(True)
        else:
            self.sync_sidebar_highlight(current_page)

    @log(logger=logger)
    def _request_page_switch(self, page_name: str) -> None:
        """
        Sync the sidebar highlight to page_name and switch to it, unless currently refused.

        The single place every caller that wants to highlight-and-switch goes through,
        rather than calling sync_sidebar_highlight and switch_to_page separately, so a new
        caller cannot forget the guard - it doesn't have one of its own to forget.

        :param page_name: Name of the page to switch to.
        :type page_name: str
        """
        allowed, reason = self._check_page_switch(page_name)
        if not allowed:
            self._refuse_page_switch(reason)
            return
        self.sync_sidebar_highlight(page_name)
        self.switch_to_page(page_name)

    @log(logger=logger)
    def switch_to_page(self, page_name: str) -> None:
        """Switch to a different view while enforcing walkthrough and milestone constraints."""

        allowed, reason = self._check_page_switch(page_name)
        if not allowed:
            self._refuse_page_switch(reason)
            return

        if getattr(self, "_walkthrough_active", False):
            self.logger.info(
                f"Walkthrough is active and switching to expected view: {page_name}"
            )

        # Handle milestone enforcement
        if self._milestone_dialog is not None:
            self.logger.info(f"Switching to expected milestone target: {page_name}")
            self.clear_milestone_dialog()
            self._clear_analysis_proxy()
            self._expected_next_view = None

            # Delay walkthrough until after switch
            QTimer.singleShot(100, self.launch_walkthrough_if_needed)

        # Final page switch logic
        if page_name in self.pages:
            page_info = self.pages[page_name]
            self.stackedWidget.setCurrentIndex(page_info["index"])
            self.page_title_label.setText(page_name)
            self.replay_actions_button.setEnabled(
                self._replay_available.get(page_name, False)
            )
            self.logger.info(f"Switched to page: {page_name}")
        else:
            self.logger.warning(
                f"Attempted to switch to non-existent page: {page_name}"
            )

    @log(logger=logger)
    def sync_sidebar_highlight(self, page_name: str) -> None:
        """Ensure the correct sidebar/menu button is checked for the given page."""
        dedicated = {
            "RawDataView": "setRawDataChecked",
            "EventAnalysisView": "setEventAnalysisChecked",
            "MetadataView": "setMetadataChecked",
        }
        setter_name = dedicated.get(page_name, "setPluginsChecked")
        getattr(self.icon_menu_widget, setter_name)(True)
        getattr(self.text_menu_widget, setter_name)(True)

    @log(logger=logger)
    def clear_sidebar_highlight(self) -> None:
        """Uncheck whichever sidebar/menu button is currently highlighted, as none are on a fresh launch."""
        self.icon_menu_widget.uncheckAll()
        self.text_menu_widget.uncheckAll()

    @log(logger=logger)
    def on_abort_analysis_click(self) -> None:
        """
        Ask MainController to stop running operations in every open analysis tab.

        This used to emit a ``kill_all_workers`` signal that was connected to
        nothing - MetaController connects the identically-named signal on a *tab's*
        MetaView, which is a different object - and it hard-coded
        ``"RawDataController"`` as the recipient, so even had it been connected it
        would only ever have reached one tab. The menu item logged a line and did
        nothing.
        """
        self.logger.info("Aborting Analysis")
        self.abort_all_analysis.emit()

    @log(logger=logger)
    def closeEvent(self, event: QCloseEvent) -> None:
        self.close_help_window()

        # Call the base class implementation
        super().closeEvent(event)

    def get_save_file_name(
        self,
        starting_file_path: str = "",
        title: str = "Save Session",
        file_types: str = "JSON Files (*.json);;All Files (*)",
    ) -> str:
        file_name, _ = QFileDialog.getSaveFileName(
            self, title, starting_file_path, file_types
        )
        return file_name

    def get_analysis_highlight(self) -> QWidget:
        if not hasattr(self, "analysis_action_ref"):
            self.analysis_action_ref = next(
                (a for a in self.menuBar().actions() if a.text() == "Analysis"), None
            )

        if not self.analysis_action_ref:
            return self.menuBar()

        rect = self.menuBar().actionGeometry(self.analysis_action_ref)
        local_pos = self.mapFromGlobal(self.menuBar().mapToGlobal(rect.topLeft()))

        self._analysis_proxy = QWidget(self)
        self._analysis_proxy.setGeometry(QRect(local_pos, rect.size()))
        self._analysis_proxy.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._analysis_proxy.setStyleSheet("background: rgba(0,0,0,0);")
        self._analysis_proxy.show()
        return self._analysis_proxy

    def get_walkthrough_steps(self) -> List[WalkthroughStep]:
        current_view = self.page_title_label.text()
        if current_view in self.pages:
            view_widget = self.pages[current_view]["widget"]
            if isinstance(view_widget, WalkthroughMixin):
                return view_widget.get_walkthrough_steps()
        return []

    def get_intro_text(self, view_name: str) -> str:
        step_mapping = {
            "MainView": "Welcome aboard! You're on the landing page. This tutorial will walk you through the whole process of Nanopore's Data Analysis.",
            "RawDataView": "You are currently in the Raw Data Tab. Here, you can load your data and perform baseline analysis to find events.",
            "EventAnalysisView": "You're in the Event Analysis Tab. This section allows you to view, evaluate and fit your events before saving them.",
            "MetadataView": "This is the Metadata Tab. Here, you can analyze your fitted data through different plot types and filters.",
            "ClusteringView": "You're currently in the Clustering Tab. Here you can group related events based on feature similarities to discover patterns and trace molecule backs.",
        }
        return step_mapping.get(view_name, "You're starting a guided tutorial.")

    def _core_tour_tab_names(self) -> List[str]:
        """
        Name the tabs the guided tour walks through, in order, as users read them.

        The names come from the tour's own chain (``get_expected_next_view``) with the
        camel case of each view name split into words, so there is no second list to keep.

        :return: Display names such as ``"Raw Data"``, ``"Event Analysis"``.
        :rtype: List[str]
        """
        names = []
        view = self.get_expected_next_view("MainView")
        while view is not None:
            names.append(tab_display_name(view))
            view = self.get_expected_next_view(view)
        return names

    def _has_walkthrough(self, view_name: str) -> bool:
        """
        Tell whether the page called view_name can run a tutorial.

        The landing page always can, through the milestone that starts the tour. Any other
        page needs a view that provides walkthrough steps for its own name.

        :param view_name: Name of the page the tutorial was asked for.
        :type view_name: str
        :return: True if a tutorial can start on that page.
        :rtype: bool
        """
        if view_name == "MainView":
            return True
        page = self.pages.get(view_name)
        if page is None or not isinstance(page["widget"], WalkthroughMixin):
            return False
        widget = page["widget"]
        try:
            steps = widget.get_walkthrough_steps()
            return widget.get_current_view() in [step[2] for step in steps]
        except NotImplementedError:
            return False

    def show_walkthrough_intro(self, current_view: str = "") -> None:
        if self._walkthrough_active:
            self.logger.info("Walkthrough is already active, skipping intro.")
            return  # Exit if the walkthrough is already active

        # The Tutorial menu action's ``triggered`` signal passes its checked flag
        # here and other callers pass nothing, so anything falsy means the page
        # showing now.
        if not current_view:
            current_view = self.get_current_view()
        if not self._has_walkthrough(current_view):
            self.logger.info(f"{current_view} has no walkthrough, skipping intro.")
            NoTutorialDialog(self, self._core_tour_tab_names()).exec()
            return
        intro = IntroDialog(self, current_step=current_view)
        intro.start_walkthrough.connect(lambda: self._on_intro_finished(current_view))
        intro.exec()

    def _on_intro_finished(self, view_name: str) -> None:
        """
        Handle logic after the intro dialog is closed.
        """
        if view_name == "MainView":
            # Exceptionally show the first milestone
            self.logger.info("Intro finished on MainView — showing first milestone.")
            self.show_milestone_step("MainView")
        else:
            self.logger.info(
                f"Intro finished on {view_name} — launching walkthrough immediately."
            )
            self.launch_walkthrough_if_needed()

    def launch_walkthrough_if_needed(self) -> None:
        """Helper method to check the current view and launch walkthrough if eligible."""
        current_view = self.get_current_view()  # Get the current view dynamically

        # Dynamically check if the current view has the walkthrough feature
        if current_view in self.pages:
            view_widget = self.pages[current_view]["widget"]

            # Check if the current view widget is a subclass of WalkthroughMixin
            if isinstance(view_widget, WalkthroughMixin):
                if not self._walkthrough_active:
                    self.logger.info(f"Launching walkthrough for {current_view}.")
                    self._walkthrough_active = True
                    view_widget.walkthrough_finished.connect(
                        self._reset_walkthrough_flag
                    )
                    try:
                        view_widget.launch_walkthrough()
                    except NotImplementedError:
                        # A tab that never wrote a walkthrough inherits mixin defaults
                        # that raise; without this the flag above would stay set.
                        self.logger.info(f"{current_view} has no walkthrough.")
                        self._walkthrough_active = False
                else:
                    self.logger.info(
                        "Walkthrough already active. Ignoring new request."
                    )
            else:
                self.logger.info(
                    f"Current view {current_view} does not support walkthrough."
                )
        elif current_view != "MainView":
            self.logger.info(
                f"Current view {current_view} does not support walkthrough."
            )

    def get_current_view(self) -> str:
        return self.page_title_label.text()

    @log(logger=logger)
    def set_replay_available(self, page_name: str, available: bool) -> None:
        """
        Record whether a tab's page has a replay Replay Actions would continue.

        The button follows the page showing: it is updated now if that page is showing,
        and whenever a page is switched to.

        :param page_name: the tab's page
        :type page_name: str
        :param available: True if the tab has a replay to continue
        :type available: bool
        """
        self._replay_available[page_name] = available
        if page_name == self.get_current_view():
            self.replay_actions_button.setEnabled(available)

    @log(logger=logger)
    def on_replay_actions_click(self) -> None:
        """Ask for the replay of the page showing to be continued."""
        self.replay_actions_requested.emit(self.get_current_view())

    @log(logger=logger)
    def ask_which_tabs_to_replay(self, pages: Sequence[str]) -> List[str]:
        """
        Ask which of a loaded session's tabs to replay now; every one is ticked at first.

        Not now, Escape and closing the dialog replay none. Replay is disabled while no
        tab is ticked, since it would then do what Not now does.

        :param pages: the pages of the tabs with saved actions to replay, in their order
        :type pages: Sequence[str]
        :return: the pages of the ticked tabs, in the same order, or [] for none
        :rtype: List[str]
        """
        dialog = QDialog(self)
        dialog.setWindowTitle("Replay the session")
        layout = QVBoxLayout(dialog)
        intro = QLabel(
            "These tabs have saved actions. The ticked tabs replay now, all at the same "
            "time. You can switch between tabs while they run.",
            dialog,
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        boxes: List[Tuple[str, QCheckBox]] = []
        for page in pages:
            box = QCheckBox(tab_display_name(page), dialog)
            box.setChecked(True)
            layout.addWidget(box)
            boxes.append((page, box))
        for text in (
            "Replaying runs the finders, fitters and plots again. Nothing is committed, "
            "exported or saved to a file or database.",
            "A tab you leave unticked can be replayed later with Replay Actions, under "
            "the message panel.",
        ):
            note = QLabel(text, dialog)
            note.setWordWrap(True)
            layout.addWidget(note)
        buttons = QDialogButtonBox(dialog)
        buttons.addButton("Not now", QDialogButtonBox.ButtonRole.RejectRole)
        replay = buttons.addButton("Replay", QDialogButtonBox.ButtonRole.AcceptRole)
        replay.setDefault(True)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        def enable_replay() -> None:
            replay.setEnabled(any(box.isChecked() for _, box in boxes))

        for _, box in boxes:
            box.toggled.connect(enable_replay)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return []
        return [page for page, box in boxes if box.isChecked()]

    def _reset_walkthrough_flag(
        self, view_name: str, completed_successfully: bool
    ) -> None:
        self.logger.info(
            f"Walkthrough finished for {view_name}, completed: {completed_successfully}"
        )
        self._walkthrough_active = False

        if completed_successfully:
            self.show_milestone_step(view_name)

    def clear_milestone_dialog(self) -> None:
        """Safely clear the milestone dialog and its overlay."""
        dialog = self._milestone_dialog
        self._milestone_dialog = None  # Set to None first to avoid re-cleanup

        if dialog:
            try:
                if hasattr(dialog, "overlay") and dialog.overlay:
                    overlay = dialog.overlay
                    dialog.overlay = None  # Prevent re-cleanup
                    overlay.close()
                    overlay.deleteLater()
            except Exception as e:
                self.logger.debug(f"Overlay cleanup error: {e}")

            try:
                dialog.close()
                dialog.deleteLater()
            except Exception as e:
                self.logger.debug(f"Milestone dialog cleanup error: {e}")
        else:
            self.logger.debug("Milestone dialog was already None during cleanup.")

    def show_milestone_step(self, previous_view: str) -> None:
        """Show milestone StepDialog after a walkthrough finishes."""
        self.clear_milestone_dialog()
        milestone = self.get_milestone_step(previous_view)

        if milestone:
            label, desc, widget = milestone
            overlay = Overlay(self)
            overlay.show()

            self._milestone_dialog = StepDialog(
                self, steps=[(label, desc, widget)], overlay=overlay
            )

            def delayed_show() -> None:
                # self._reposition_step_dialog(self._milestone_dialog, [widget])
                if self._milestone_dialog is not None:
                    self._milestone_dialog.show()

            QTimer.singleShot(0, delayed_show)  # Delay .show() to next event loop

            self._milestone_dialog.finished.connect(self._on_milestone_closed)
            self._expected_next_view = self.get_expected_next_view(previous_view)
            self.logger.debug(
                f"Milestone shown for {previous_view}, expecting {self._expected_next_view} next"
            )

    @log(logger=logger)
    def cancel_walkthrough(self) -> None:
        """
        Tear down any active walkthrough or milestone overlay.

        ``switch_to_page`` refuses to move while a walkthrough or milestone is
        active, so anything that returns the window to a known page has to clear
        this first or be silently ignored - leaving the user on a page that may
        no longer exist, with a stale title.
        """
        self.clear_milestone_dialog()
        self._clear_analysis_proxy()
        self._expected_next_view = None
        self._walkthrough_active = False

    @Slot()
    def _on_milestone_closed(self) -> None:
        """Called when the milestone dialog is closed manually (e.g., via 'Done' or 'X')."""
        self.logger.info("Milestone manually closed by user (X or Done clicked).")
        self.cancel_walkthrough()

    def _clear_analysis_proxy(self) -> None:
        """Clean up the transparent 'Analysis' menu highlight overlay, if any."""
        if hasattr(self, "_analysis_proxy") and self._analysis_proxy is not None:
            self._analysis_proxy.hide()
            self._analysis_proxy.deleteLater()
            self._analysis_proxy = None

    def get_expected_next_view(self, previous_view: str) -> Optional[str]:
        expected_transitions = {
            "MainView": "RawDataView",
            "RawDataView": "EventAnalysisView",
            "EventAnalysisView": "MetadataView",
            "MetadataView": "ClusteringView",
        }
        return expected_transitions.get(previous_view)

    def get_milestone_step(self, view_name: str) -> Optional[Tuple[str, str, QWidget]]:
        """Return the label, description, and highlight widget for the given view."""

        milestone_map = {
            "MainView": (
                "New Analysis Tab",
                "Click on 'Analysis' → 'New Analysis Tab' → 'RawDataController' to continue.",
                lambda: [self.get_analysis_highlight()],
            ),
            "RawDataView": (
                "Ready to analyze your events ?",
                "Click on 'Analysis' → 'New Analysis Tab' → 'EventAnalysisController' to continue.",
                lambda: [self.get_analysis_highlight()],
            ),
            "EventAnalysisView": (
                "Let's proceed to visualize your data !",
                "Click on 'Analysis' → 'New Analysis Tab' → 'MetadataController' to continue.",
                lambda: [self.get_analysis_highlight()],
            ),
            "MetadataView": (
                "Now, let's cluster!",
                "Click on 'Analysis' → 'New Analysis Tab' → 'ClusteringController' to continue.",
                lambda: [self.get_analysis_highlight()],
            ),
        }

        step = milestone_map.get(view_name)
        if step:
            label, desc, widget_lambda = step
            return label, desc, widget_lambda()[0]

        return None


# If the widget needs to be run standalone for testing
if __name__ == "__main__":
    app = QApplication(sys.argv)
    available_plugins: Dict[str, List[str]] = {
        "MetaFilter": [],
        "MetaEventFinder": [],
        "MetaWriter": [],
    }
    main_view = MainView(available_plugins)
    main_view.show()
    sys.exit(app.exec())
