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

# MIT License
#
# Copyright (c) 2025 TCossaLab
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# ... [License Header Preserved] ...
# Contributors:
# Kyle Briggs

import logging
import os
import re
import sys  ### FIX: Imported sys to check the operating system
from typing import Any, Dict, Optional, Set, Tuple

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QGridLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QWidget,
)

from poriscope.utils.LogDecorator import log
from poriscope.views.widgets.validators.numeric_validation import NumericLineEdit


class DictDialog(QDialog):
    logger = logging.getLogger(__name__)

    def __init__(
        self,
        params: dict,
        name: str,
        title: str = "",
        data_server: str = "",
        editable: bool = True,
        show_delete: bool = False,
        editable_source_plugins: bool = True,
        source_plugins: Optional[list] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        """
        :param params: Plugin parameters to edit.
        :type params: dict
        :param name: Name of the plugin.
        :type name: str
        :param title: Dialog title.
        :type title: str
        :param data_server: Base path for folder/file selection.
        :type data_server: str
        :param editable: If True, allow editing of the plugin name.
        :type editable: bool
        :param show_delete: If True, show the Delete button (used for edit settings).
        :type show_delete: bool
        :param editable_source_plugins: If True, allow editing of the source plugins list.
        :type editable_source_plugins: bool
        :param source_plugins: List of available source plugin keys.
        :type source_plugins: Optional[list]
        :param parent: Parent widget.
        :type parent: Optional[QWidget]
        """
        super().__init__(parent)
        self.title = title
        self.setWindowTitle(title)
        self.data_server = data_server
        self.editable = editable
        self.params = params
        self.show_delete = show_delete
        # one shape: (params, name) on OK, (None, None) on cancel, on delete,
        # and on dismissal via Esc or the window close button, neither of which
        # runs a button handler. Delete is reported separately by
        # _delete_requested rather than by a sentinel value in _result.
        self._result: Tuple[Optional[dict], Optional[str]] = (None, None)
        self._delete_requested: bool = False
        self.source_plugins = source_plugins if source_plugins is not None else []
        self.editable_source_plugins = editable_source_plugins
        self.init_ui(params, name)

    @log(logger=logger)
    def init_ui(self, params: dict, name: str) -> None:
        layout = QGridLayout(self)
        labels: Dict[str, QLabel] = {}
        self.entrywidgets: Dict[str, Any] = {}
        self.unitwidgets: Dict[str, Any] = {}
        # Settings shown but not editable here, which OK must leave as they came.
        self._read_only: Set[str] = set()
        # Numbers carrying "Optional": True, which may be left empty. A session saved
        # by a later release can hold one this version does not know, with no value.
        self._optional: Set[str] = set()
        self.ok_button = QPushButton("OK", self)
        self.ok_button.setEnabled(False)  # Initially disable the OK button
        cancel_button = QPushButton("Cancel", self)

        name_label = QLabel("Name")
        self.name_entry = QLineEdit()
        self.name_entry.setText(name)
        self.name_entry.setEnabled(self.editable)
        layout.addWidget(name_label, 0, 0)
        layout.addWidget(self.name_entry, 0, 1)

        i = 1
        for key, val in params.items():
            labels[key] = QLabel(key)

            if key == "Input File":
                starting_file_path = val.get("Value")
                file_types = val.get("Options")
                if not starting_file_path:
                    starting_file_path = ""
                if file_types is not None:
                    ### Options are already full filter strings e.g "SQLite3 Files (*.sqlite3)"
                    filter_str = ";;".join(file_types)
                else:
                    filter_str = "All Files (*)"
                self.entrywidgets[key] = QPushButton("Select Input File")

                ### FIX: explicit variable capture in lambda
                self.entrywidgets[key].clicked.connect(
                    lambda checked=False, s=starting_file_path, f=filter_str: self.get_input_file(
                        starting_file_path=s, file_types=f
                    )
                )

            elif key == "Output File":
                starting_file_path = val.get("Value")
                file_types = val.get("Options")
                if not starting_file_path:
                    starting_file_path = ""
                if file_types is not None:
                    filter_str = ";;".join(file_types)
                else:
                    filter_str = "All Files (*)"

                self.entrywidgets[key] = QPushButton("Select Output File")

                ### FIX: explicit variable capture in lambda
                self.entrywidgets[key].clicked.connect(
                    lambda checked=False, s=starting_file_path, f=filter_str: self.get_output_file(
                        starting_file_path=s, file_types=f
                    )
                )

            elif key == "Folder":
                starting_path = val.get("Value")
                if not starting_path:
                    starting_path = self.data_server
                self.entrywidgets[key] = QPushButton("Select Folder")

                ### FIX: explicit variable capture in lambda
                self.entrywidgets[key].clicked.connect(
                    lambda checked=False, s=starting_path: self.get_folder(
                        starting_path=s
                    )
                )
            else:
                val_type = val.get("Type")
                if val.get("Options") is not None and val_type is not bool:
                    self.entrywidgets[key] = QComboBox(self)
                    if val.get("Optional") is True:
                        # An empty first entry stands for "no value".
                        self.entrywidgets[key].addItem("")
                        self._optional.add(key)
                    self.entrywidgets[key].addItems(
                        [str(v) for v in val.get("Options")]
                    )
                    if val.get("Value") is not None:
                        self.entrywidgets[key].setCurrentText(str(val.get("Value")))
                    if (
                        key in self.source_plugins
                        and self.editable_source_plugins is False
                    ):
                        self.entrywidgets[key].setEnabled(False)
                elif val_type in (int, float):
                    self.entrywidgets[key] = NumericLineEdit()
                    self.entrywidgets[key].setRange(
                        val.get("Min"), val.get("Max"), val.get("Type")
                    )
                    self.entrywidgets[key].textChanged.connect(self.check_validity)
                    if val.get("Value") is not None:
                        self.entrywidgets[key].setText(str(val.get("Value")))
                    if val.get("Optional") is True:
                        self._optional.add(key)
                elif val.get("Type") is str:
                    self.entrywidgets[key] = QLineEdit()
                    if val.get("Value") is not None:
                        self.entrywidgets[key].setText(str(val.get("Value")))
                    if val.get("Optional") is True:
                        self._optional.add(key)
                elif val.get("Type") is bool:
                    self.entrywidgets[key] = QCheckBox()
                    if val.get("Optional") is True:
                        # The third state of the box stands for "no value".
                        self.entrywidgets[key].setTristate(True)
                        self._optional.add(key)
                    if key in self._optional and val.get("Value") is None:
                        self.entrywidgets[key].setCheckState(
                            Qt.CheckState.PartiallyChecked
                        )
                    else:
                        self.entrywidgets[key].setChecked(val.get("Value"))
                else:
                    # A type this dialog has no field for, which a session saved by a
                    # later release can hold. Shown so it is not silently dropped,
                    # greyed out because it cannot be edited here; on_ok leaves its
                    # value as it came.
                    self.entrywidgets[key] = QLineEdit(str(val.get("Value")))
                    self.entrywidgets[key].setEnabled(False)
                    self.entrywidgets[key].setToolTip(
                        "This version of Poriscope cannot edit this setting; "
                        "its value is kept as it is."
                    )
                    self._read_only.add(key)

            if key not in ["Input File", "Output File", "Folder"]:
                self.unitwidgets[key] = QLabel(val.get("Units"))
            else:
                self.unitwidgets[key] = QCheckBox()
                # Already has a valid value from a prior configuration (e.g. when
                # editing an existing plugin) - no need to re-run the file picker
                # just to enable OK, unless the user actually wants to change it.
                self.unitwidgets[key].setChecked(bool(val.get("Value")))
                self.unitwidgets[key].setEnabled(False)

            layout.addWidget(labels[key], i, 0)
            layout.addWidget(self.entrywidgets[key], i, 1)
            layout.addWidget(self.unitwidgets[key], i, 2)
            i += 1

        # OK and Cancel buttons
        layout.addWidget(self.ok_button, i, 0)
        layout.addWidget(cancel_button, i, 1)

        # Add Delete button conditionally
        if self.show_delete:
            self.delete_button = QPushButton("Delete", self)
            layout.addWidget(self.delete_button, i, 2)
            self.delete_button.clicked.connect(self.on_delete)

        self.ok_button.clicked.connect(self.on_ok)
        cancel_button.clicked.connect(self.on_cancel)

        QTimer.singleShot(0, self.check_validity)

    @log(logger=logger)
    def get_input_file(
        self,
        starting_file_path: Optional[str] = None,
        file_types: str = "All Files (*)",
    ) -> None:
        """
        Get the name of the file to be opened as the basis for a raw data set.

        :param starting_file_path: The starting file path, defaults to None.
        :type starting_file_path: Optional[str]
        :param file_types: The types of files to filter, defaults to "All Files (*)".
        :type file_types: str
        :raises Exception: If there is an error determining the file path location.
        """
        loc = ""
        if starting_file_path is not None:
            try:
                loc = os.path.dirname(starting_file_path)
            except Exception:
                raise

        options = QFileDialog.Options()
        ### FIX: Only apply the non-native flag if the OS is Linux
        if sys.platform.startswith("linux"):
            options |= QFileDialog.DontUseNativeDialog

        input_file, _ = QFileDialog.getOpenFileName(
            self, "Select File", loc, file_types, options=options
        )
        if input_file:
            self.params["Input File"]["Value"] = input_file
            self.unitwidgets["Input File"].setChecked(True)
            self.check_validity()

    @log(logger=logger)
    def get_output_file(
        self,
        starting_file_path: Optional[str] = None,
        file_types: str = "All Files (*)",
    ) -> None:
        """
        Get the name of the file to save to.

        :param starting_file_path: The starting file path, defaults to None.
        :type starting_file_path: Optional[str]
        :param file_types: The types of files to filter, defaults to "All Files (*)".
        :type file_types: str
        :raises Exception: If there is an error determining the file path location.
        """
        loc = ""
        if starting_file_path is not None:
            try:
                loc = os.path.dirname(starting_file_path)
            except Exception:
                raise

        options = QFileDialog.Options()
        options |= QFileDialog.DontConfirmOverwrite
        ### Only apply the non-native flag if the OS is Linux
        if sys.platform.startswith("linux"):
            options |= QFileDialog.DontUseNativeDialog

        output_file, _ = QFileDialog.getSaveFileName(
            self, "Select File", loc, file_types, options=options
        )
        if output_file:
            # On Linux, file dialogs do not automatically append extensions (add it manually if missing) - caveat, always append first extension found in filter, even if user selected a different filter option (e.g. "All Files")
            if not os.path.splitext(output_file)[1]:
                match = re.search(r"\(\*\.([a-zA-Z0-9]+)\)", file_types)
                if match:
                    output_file += "." + match.group(1)
            self.params["Output File"]["Value"] = output_file
            self.unitwidgets["Output File"].setChecked(True)
            self.check_validity()

    @log(logger=logger)
    def get_folder(self, starting_path: Optional[str] = None) -> None:
        """
        Get the name of the output folder to save to

        :param starting_path: The starting file path, defaults to None.
        :type starting_path: Optional[str]
        """
        loc = starting_path if starting_path else ""

        options = QFileDialog.Options()
        options |= QFileDialog.ShowDirsOnly
        ### FIX: Only apply the non-native flag if the OS is Linux
        if sys.platform.startswith("linux"):
            options |= QFileDialog.DontUseNativeDialog

        folder = QFileDialog.getExistingDirectory(
            self, "Select or Create Experiment Folder", loc, options=options
        )

        if folder:
            self.params["Folder"]["Value"] = folder
            self.unitwidgets["Folder"].setChecked(True)
            self.check_validity()

    def check_validity(self) -> None:
        all_valid = True
        for key, widget in self.entrywidgets.items():
            if isinstance(widget, NumericLineEdit):
                if key in self._optional and widget.text() == "":
                    continue
                if not widget.isValid():
                    all_valid = False
                    break
        if self.name_entry.text() == "":
            all_valid = False
        if "Input File" in self.entrywidgets.keys():
            if not self.unitwidgets["Input File"].isChecked():
                all_valid = False
        if "Output File" in self.entrywidgets.keys():
            if not self.unitwidgets["Output File"].isChecked():
                all_valid = False
        if "Folder" in self.entrywidgets.keys():
            if not self.unitwidgets["Folder"].isChecked():
                all_valid = False
        self.ok_button.setEnabled(all_valid)

    @log(logger=logger)
    def on_ok(self) -> None:
        for key in self.params:
            if key in self._read_only:
                continue
            if key in self._optional and self._holds_no_value(self.entrywidgets[key]):
                self.params[key]["Value"] = None
                continue
            if key not in ["Input File", "Output File", "Folder"]:
                try:
                    self.params[key]["Value"] = self.params[key]["Type"](
                        self.entrywidgets[key].isChecked()
                    )
                except AttributeError:
                    try:
                        self.params[key]["Value"] = self.params[key]["Type"](
                            self.entrywidgets[key].currentText()
                        )  # files and folders are already saved on click events
                    except AttributeError:
                        self.params[key]["Value"] = self.params[key]["Type"](
                            self.entrywidgets[key].text()
                        )

        self._result = (self.params, self.name_entry.text())
        self.accept()

    def _holds_no_value(self, widget: QWidget) -> bool:
        """
        Whether an optional setting's field shows no value.

        :param widget: the field of a setting carrying ``"Optional": True``
        :type widget: QWidget
        :return: True for a box in its third state, the empty first entry of a choice, or an empty text field
        :rtype: bool
        """
        if isinstance(widget, QCheckBox):
            return widget.checkState() == Qt.CheckState.PartiallyChecked
        if isinstance(widget, QComboBox):
            return widget.currentText() == ""
        return isinstance(widget, QLineEdit) and widget.text() == ""

    @log(logger=logger)
    def on_cancel(self) -> None:
        self._result = (None, None)
        self.reject()

    @log(logger=logger)
    def on_delete(self) -> None:
        """Handle Delete button click."""
        self._delete_requested = True  # Mark delete request
        self.reject()  # Close dialog

    @log(logger=logger)
    def get_result(self) -> Tuple[Optional[dict], Optional[str]]:
        return self._result

    @log(logger=logger)
    def delete_requested(self) -> bool:
        """
        Report whether the user asked to delete the plugin rather than edit it.

        :return: True if the Delete button was clicked, False otherwise.
        :rtype: bool
        """
        return self._delete_requested
