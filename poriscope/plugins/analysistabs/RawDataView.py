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
import math
import warnings
from typing import (
    Any,
    Dict,
    List,
    Mapping,
    Optional,
    Sequence,
    Tuple,
    Union,
    override,
)

import numpy as np
import numpy.typing as npt
from PySide6.QtCore import Signal, Slot
from PySide6.QtWidgets import QMessageBox

from poriscope.plugins.analysistabs.utils.rawdatacontrols import RawDataControls
from poriscope.utils.DocstringDecorator import inherit_docstrings
from poriscope.utils.LogDecorator import log
from poriscope.utils.MetaEventTabControls import MetaEventTabControls
from poriscope.utils.MetaEventTabView import MetaEventTabView
from poriscope.views.widgets.dict_dialog_widget import DictDialog
from poriscope.views.widgets.time_widget import TimeWidget
from poriscope.views.widgets.walkthrough_mixin import (
    WalkthroughStep,
)


@inherit_docstrings
class RawDataView(MetaEventTabView):
    """
    Subclass of MetaEventTabView for visualizing raw signal data and PSD plots.

    Handles plot rendering, signal responses, and interactions with readers, filters, and event finders.
    """

    #: Asks the Controller for the baseline statistics of the channels about to be
    #: plotted. The fitting is ``RawDataModel``'s, and the answer arrives as the
    #: ``baseline_stats`` argument of ``update_plot``.
    baseline_stats_requested = Signal(object, list, list, object)

    #: Asks the Controller for a reader's channel list, answered through
    #: ``update_channels``. The Controller calls the reader itself, so one that cannot be
    #: read is reported rather than failing silently on the way back.
    reader_channels_requested = Signal(str)

    #: Asks the Controller to load a trace and optionally filter it, for plotting.
    #: reader, channels, start, length, filter key ("" for none), baseline wanted.
    #: The answer arrives as ``set_trace_data``.
    trace_data_requested = Signal(str, list, float, float, str, bool)

    #: The same request, for the PSD path. Separate rather than a mode flag so each
    #: intent names what it is for and carries only what that tail needs. The answer
    #: arrives as ``set_trace_for_psd``.
    psd_data_requested = Signal(str, list, float, float, str, dict)

    #: Asks the Controller for one channel's events, ready to plot. eventfinder,
    #: channel, the event range as text ("0-4,7"), filter key ("" for none). The
    #: Controller checks the finder's state, expands and bounds the range, resolves
    #: the filter and loads each event; the answer arrives as ``set_event_plot_data``.
    event_plot_requested = Signal(str, int, str, str)

    #: Asks the Controller to commit this tab's found events through a writer, one
    #: channel at a time: writer, channels, overwrite. Unlike the other request signals
    #: this one expects no answer: the plugin hands back a generator, which the
    #: Controller registers with the Model and runs. ``overwrite`` is True once the user
    #: has confirmed replacing any channel the output already held.
    commit_requested = Signal(str, list, bool)

    #: Asks the Controller which of these channels the writer's output already holds:
    #: writer, channels. The answer arrives as ``set_commit_statuses``, because the
    #: prompt that follows belongs to the View and the look-up does not.
    commit_statuses_requested = Signal(str, list)

    #: Asks the Controller which of these channels the finder has already completed.
    #: eventfinder, channels, filter key. The answer arrives as
    #: ``set_eventfinding_statuses``, because the prompt that follows it belongs to the
    #: View and the call that answers it does not.
    eventfinding_statuses_requested = Signal(str, list, str)

    #: The second half of the same launch: the channels the user approved, each paired
    #: with the ranges to search, plus the filter key. Same generator shape as
    #: ``commit_requested`` - no answer is expected.
    eventfinding_requested = Signal(str, list, str)

    logger = logging.getLogger(__name__)
    calculate_psd = Signal(list, float, dict)

    #: The PSD Options dialog's fields: each option's label, type and limits.
    PSD_OPTION_FIELDS: Dict[str, Tuple[str, type, Dict[str, Any]]] = {
        "segment_length": ("Points per Average (0 = a tenth)", int, {"Min": 0}),
        "overlap": ("Overlap", float, {"Min": 0.0, "Max": 95.0, "Units": "%"}),
        "fit": ("Fit 1/f", bool, {}),
        "fit_start": ("Fit Start", float, {"Min": 0.0, "Units": "Hz"}),
        "fit_end": ("Fit End", float, {"Min": 0.0, "Units": "Hz"}),
        "good_noise": ("Good Noise", float, {"Min": 0.0, "Units": "pA²/Hz"}),
        "decent_noise": ("Decent Noise", float, {"Min": 0.0, "Units": "pA²/Hz"}),
    }

    @log(logger=logger)
    @override
    def _init(self) -> None:
        """Initialize the RawDataView-specific attributes."""

        self.analysis_time_limits: Dict[str, Dict[int, Dict[str, Any]]] = {}
        self.psd_fits: Optional[List[Tuple[float, float]]] = None
        self.psd_fit_options: Dict[str, Any] = {}

    @log(logger=logger)
    def _build_controls(self) -> RawDataControls:
        """
        Build the tab's controls panel and keep it under this tab's own name.

        ``MetaView._set_control_area`` connects it and places it in the layout; the
        named attribute is kept because it is used throughout this tab.

        :return: the controls panel
        :rtype: RawDataControls
        """
        self.rawdatacontrols = RawDataControls()
        return self.rawdatacontrols

    @log(logger=logger)
    def update_plot(
        self,
        data: Sequence[npt.NDArray[np.float64]],
        time_bases: Sequence[npt.NDArray[np.float64]],
        channels: Sequence[int],
        start: float = 0,
        baseline_stats: Optional[List[Optional[Tuple[float, float]]]] = None,
    ) -> None:
        """
        Update the plot area with the provided data across multiple channels in a grid layout.

        :param data: One array of current samples per channel.
        :type data: Sequence[npt.NDArray[np.float64]]
        :param time_bases: One time axis per channel in seconds from the start of the recording, index-aligned with data. Built by MetaModel.time_bases, since the axis is a property of the samples and the rate they were taken at rather than of the drawing.
        :type time_bases: Sequence[npt.NDArray[np.float64]]
        :param channels: List of channel identifiers corresponding to the data.
        :type channels: Sequence[int]
        :param start: Time offset added to the plotted time axis, in seconds.
        :type start: float
        :param baseline_stats: Per-channel (mean, stdev) from the Model, index-aligned with data, or None to draw no baseline overlay at all. An individual entry may be None where that channel's fit failed.
        :type baseline_stats: Optional[List[Optional[Tuple[float, float]]]]
        """
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            self.figure.clear()
        self._clear_cache()

        num_channels = len(channels)

        num_rows, num_cols = self._factors(num_channels)

        for i, (channel_data, time, channel) in enumerate(
            zip(data, time_bases, channels, strict=True)
        ):
            ax = self.figure.add_subplot(
                num_rows, num_cols, i + 1
            )  # Create subplots in a grid
            ax.plot(time, channel_data / 1000, zorder=1)

            # Computed by RawDataModel and handed over by the Controller.
            # A None entry is a channel whose fit failed, which the
            # Controller has already logged - the trace is still drawn, without a band.
            stats = baseline_stats[i] if baseline_stats is not None else None
            if stats is not None:
                mean, std = stats
                if True:
                    # Add green rectangle for mean ± 3*std
                    ax.axhspan(
                        mean - 3 * std,
                        mean + 3 * std,
                        xmin=0,
                        xmax=1,
                        color="green",
                        alpha=0.2,
                        zorder=2,
                    )

                    # Add red horizontal line at the mean
                    ax.axhline(mean, color="red", linestyle="--", linewidth=1, zorder=3)

                    # Add label with mean and std
                    label = f"Mean = {mean:.2f} nA\nStd = {std:.2f} nA"
                    ax.text(
                        0.98,
                        0.95,
                        label,
                        transform=ax.transAxes,
                        verticalalignment="top",
                        horizontalalignment="right",
                        fontsize=8,
                        bbox=dict(facecolor="white", alpha=0.6, edgecolor="gray"),
                        zorder=4,
                    )

            y_label = r"Current (nA)"
            x_label = r"Time (s)"
            dataset_label = f"Channel {channel}"

            self._update_cache(
                (time, dataset_label + " " + x_label),
                (channel_data / 1000, dataset_label + " " + y_label),
            )

            if i % num_cols == 0:
                ax.set_ylabel(y_label)
            labelnum = (num_rows - 1) * num_cols
            if num_channels % num_cols > 0:
                labelnum -= num_cols - num_channels % num_cols
            if i >= labelnum:
                ax.set_xlabel(x_label)
            ax.set_title(dataset_label)
            ax.grid(True)
        self.figure.set_layout_engine("constrained")
        self.canvas.draw()
        self._commit_cache()

    @log(logger=logger)
    def update_psd(
        self,
        psd_data: Sequence[npt.NDArray[np.float64]],
        rms_data: Sequence[npt.NDArray[np.float64]],
        frequency: npt.NDArray[np.float64],
        channels: Sequence[int],
        fits: Optional[Sequence[Tuple[float, float]]] = None,
        fit_options: Optional[Dict[str, Any]] = None,
    ) -> None:
        """
        Update the plot area with the provided psd and frequency data across multiple channels in a grid layout.

        With ``fits``, each channel's power-law fit is drawn over the fit range, its 1 Hz
        value goes in the legend and on the status panel, and the panel is shaded by that
        value against the Good and Decent noise of ``fit_options``.

        :param psd_data: Power spectral density values, one array for each channel.
        :type psd_data: Sequence[npt.NDArray[np.float64]]
        :param rms_data: Integrated RMS noise values corresponding to ``psd_data``, one array for each channel.
        :type rms_data: Sequence[npt.NDArray[np.float64]]
        :param frequency: Frequency axis shared across all channels.
        :type frequency: npt.NDArray[np.float64]
        :param channels: List of channel identifiers corresponding to the data.
        :type channels: Sequence[int]
        :param fits: each channel's fitted slope and intercept, or None for no fit
        :type fits: Optional[Sequence[Tuple[float, float]]]
        :param fit_options: the fit range and the thresholds, by parameter name
        :type fit_options: Optional[Dict[str, Any]]
        """
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            self.figure.clear()
        self._clear_cache()
        num_channels = len(channels)

        # Determine the layout of the subplots: square root of the number of channels rounded up
        num_rows, num_cols = self._factors(num_channels)

        for i, (psd, rms, channel) in enumerate(zip(psd_data, rms_data, channels)):
            # Axis limits are only ever view elements - nothing outside this method
            # reads them and they are not exported with the data - so they are derived
            # here rather than asked of the Model. The stdlib does all of it: the upper
            # frequency bound is where the integrated RMS noise reaches 99.9% of its
            # final value, which is a bisect on a monotonic array, and the bounds are
            # rounded outward to half-decades so a log axis lands on readable gridlines.
            max_index = bisect.bisect_right(rms, 0.999 * rms[-1])
            max_freq = 10 ** math.ceil(math.log10(frequency[max_index]))
            psd_min = 10 ** (math.floor(math.log10(min(psd[:max_index])) * 2) / 2)
            psd_max = 10 ** (math.ceil(math.log10(max(psd)) * 2) / 2)

            ax = self.figure.add_subplot(
                num_rows, num_cols, i + 1
            )  # Create subplots in a grid
            ax2 = ax.twinx()

            ax.set_xlim(1, max_freq)
            ax.set_ylim(psd_min, psd_max)

            ax.loglog(frequency, psd, "b-")
            ax2.semilogx(frequency, rms, "r")
            if fits is not None and fit_options is not None:
                self._draw_power_law(ax, frequency, fits[i], fit_options)

            x_label = r"Frequency (Hz)"
            y1_label = r"Spectral Power (pA^2/Hz)"
            y2_label = r"RMS Noise (pA)"
            dataset_label = f"Channel {channel}"

            self._update_cache(
                (frequency, dataset_label + " " + x_label),
                (psd, dataset_label + " " + y1_label),
            )
            self._update_cache(
                (frequency, dataset_label + " " + x_label),
                (rms, dataset_label + " " + y2_label),
            )

            if i % num_cols == 0:
                ax.set_ylabel(r"Spectral Power $\left(\frac{pA^2}{Hz}\right)$")
            if i % num_cols == num_cols - 1:
                ax2.set_ylabel(y2_label)
            labelnum = (num_rows - 1) * num_cols
            if num_channels % num_cols > 0:
                labelnum -= num_cols - num_channels % num_cols
            if i >= labelnum:
                ax.set_xlabel(x_label)

            ax.set_title(dataset_label)
            ax.grid(True)
        self.figure.set_layout_engine("constrained")
        self.canvas.draw()
        self._commit_cache()
        if fits is not None and fit_options is not None:
            self._report_one_hz(fits, channels, fit_options)

    @log(logger=logger)
    def _draw_power_law(
        self,
        ax: Any,
        frequency: Sequence[float],
        fit: Tuple[float, float],
        fit_options: Dict[str, Any],
    ) -> None:
        """
        Draw one channel's power-law fit over its fit range, and shade the panel by its 1 Hz value.

        :param ax: the channel's PSD axes
        :type ax: Any
        :param frequency: the PSD's frequencies, Hz
        :type frequency: Sequence[float]
        :param fit: the fitted slope and intercept of log10 PSD against log10 frequency
        :type fit: Tuple[float, float]
        :param fit_options: the fit range and the thresholds, by parameter name
        :type fit_options: Dict[str, Any]
        """
        slope, intercept = fit
        fitted = [
            f
            for f in frequency
            if fit_options["fit_start"] <= f <= fit_options["fit_end"] and f > 0
        ]
        line = [10 ** (intercept + slope * math.log10(f)) for f in fitted]
        one_hz = 10**intercept
        ax.loglog(
            fitted,
            line,
            "--",
            color="#4B0082",
            linewidth=1.2,
            label=f"Fit: 1 Hz PSD = {one_hz:.4g} pA²/Hz",
        )
        ax.legend(fontsize="small")
        ax.set_facecolor(
            self.noise_shade(
                one_hz, fit_options["good_noise"], fit_options["decent_noise"]
            )
        )

    @log(logger=logger)
    def _report_one_hz(
        self,
        fits: Sequence[Tuple[float, float]],
        channels: Sequence[int],
        fit_options: Dict[str, Any],
    ) -> None:
        """
        Put each channel's 1 Hz PSD on the status panel, as one table.

        :param fits: each channel's fitted slope and intercept
        :type fits: Sequence[Tuple[float, float]]
        :param channels: the channels, index-aligned with ``fits``
        :type channels: Sequence[int]
        :param fit_options: the fit range, by parameter name
        :type fit_options: Dict[str, Any]
        """
        lines = [
            f"1 Hz PSD from a fit over {fit_options['fit_start']:g}-"
            f"{fit_options['fit_end']:g} Hz:"
        ]
        for channel, (_, intercept) in zip(channels, fits):
            lines.append(f"Channel {channel}: {10**intercept:.4g} pA²/Hz at 1 Hz")
        self.add_text_to_display.emit("\n".join(lines), self.__class__.__name__)

    @log(logger=logger)
    def update_plot_samplerate(self, samplerate: float) -> None:
        """
        Update the sampling rate used for plotting.

        :param samplerate: Sampling frequency in Hz.
        :type samplerate: float
        """
        self.logger.debug(f"Received sampling rate: {samplerate}")
        self.plot_samplerate = samplerate

    @log(logger=logger)
    def register_eventfinder_channels(
        self, channels_by_finder: Mapping[str, Sequence[int]]
    ) -> None:
        """
        Give each event finder a default time range for every channel it has none for.

        The channel lookup is ``RawDataController``'s: it resolves every finder up front
        and hands the answers down. A finder absent from ``channels_by_finder``, or
        present with no channels, is left **unregistered** so the next push retries it.
        Registering one whose lookup failed would give it empty time limits, which the
        Timer dialog cannot tell from a finder with no channels.

        A finder already in ``analysis_time_limits`` keeps the ranges the user set on it;
        only the channels it lacks get defaults. A replayed Find writes its own channel's
        limits back, and can do so before the finder is registered here.

        :param channels_by_finder: channels per event finder, for finders that answered
        :type channels_by_finder: Mapping[str, Sequence[int]]
        :return: None
        :rtype: None
        """
        for finder, channels in channels_by_finder.items():
            if not channels:
                continue
            limits = self.analysis_time_limits.setdefault(finder, {})
            for ch in channels:
                limits.setdefault(ch, {"start": 0, "end": 0})

    @log(logger=logger)
    @override
    def update_available_plugins(self, available_plugins: Dict[str, List[str]]) -> None:
        """
        Called whenever a new plugin is instantiated elsewhere in the app, to keep an up-to-date list of possible data sources for use by this plugin.

        :param available_plugins: dict of lists keyed by MetaClass, listing the identifiers of all instantiated plugins throughout the app.
        :type available_plugins: Dict[str, List[str]]
        """
        super().update_available_plugins(available_plugins)

        try:
            readers = available_plugins.get("MetaReader", [])
            filters = available_plugins.get("MetaFilter", [])
            writers = available_plugins.get("MetaWriter", [])
            eventfinders = available_plugins.get("MetaEventFinder", [])

            self.rawdatacontrols.update_readers(readers)
            self.rawdatacontrols.update_filters(filters)
            self.rawdatacontrols.update_writers(writers)
            self.rawdatacontrols.update_eventfinders(eventfinders)

            self.logger.info("ComboBoxes updated with available readers and filters")
        except Exception as e:
            self.logger.info(f"Updating ComboBoxes failed: {repr(e)}")

    @log(logger=logger)
    @Slot(str, str, tuple)
    def handle_parameter_change(
        self, submodel_name: str, action_name: str, args: tuple
    ) -> None:
        """
        Handle parameter changes triggered by RawDataControls and dispatch the corresponding action.

        :param submodel_name: Name of the submodel triggering the action.
        :type submodel_name: str
        :param action_name: Action identifier string.
        :type action_name: str
        :param args: Tuple of arguments passed with the signal.
        :type args: tuple
        """
        parameters = args[0]

        if action_name == "shift_trace_backward":
            self._shift_range_and_update_trace(parameters, direction="left")
        elif action_name == "load_data_and_update_plot":
            self._handle_load_data_and_update_plot(parameters)
        elif action_name == "shift_trace_forward":
            self._shift_range_and_update_trace(parameters, direction="right")
        elif action_name == "get_baseline_stats":
            self._handle_load_data_and_update_plot(parameters, baseline=True)
        elif action_name == "load_data_and_update_psd":
            self._handle_load_data_and_update_psd(parameters)
        elif action_name == "psd_options":
            self._edit_psd_options()
        elif action_name == "timer":
            self._handle_timer(parameters)
        elif action_name == "find_events":
            self._handle_find_events(parameters)
        elif action_name == "shift_events_backward":
            self._shift_range_and_update_plot(parameters, direction="left")
        elif action_name == "plot_events":
            self._handle_plot_events(parameters)
        elif action_name == "shift_events_forward":
            self._shift_range_and_update_plot(parameters, direction="right")
        elif action_name == "commit_events":
            self._handle_commit_events(parameters)
        elif action_name == "export_plot_data":
            self.export_plot_data.emit()
        else:
            self._handle_other_actions(action_name, parameters)

    @log(logger=logger)
    @override
    def write_back(
        self, action: str, args: Tuple[Any, ...], kwargs: Dict[str, Any]
    ) -> None:
        """
        Show a recorded Raw Data action's values in the panel and the stored Timer limits.

        Writes only: the plugin comboboxes, the channel selection, the range and the event
        index are set with their signals held off, and the Find entry's Timer limits go back
        into ``analysis_time_limits``. A value that is no longer an option is skipped and
        said on the status panel.

        :param action: the entry's declared action name
        :type action: str
        :param args: the entry's recorded positional values, empty when every value has a name
        :type args: Tuple[Any, ...]
        :param kwargs: the entry's recorded values, each under its parameter name
        :type kwargs: Dict[str, Any]
        """
        if action in ("update_trace", "update_psd"):
            self._write_back_reader(
                kwargs["reader"], kwargs["channels"], kwargs["data_filter"]
            )
            self.rawdatacontrols.set_range_inputs(kwargs["start"], kwargs["length"])
        if action == "update_psd":
            self.rawdatacontrols.set_psd_options(kwargs)
        elif action == "find_events":
            finder, channel = kwargs["eventfinder"], kwargs["channel"]
            self._write_back_finder(finder, channel, kwargs["data_filter"])
            self.analysis_time_limits.setdefault(finder, {})[channel] = copy.deepcopy(
                kwargs["time_limits"]
            )
        elif action == "plot_events":
            self._write_back_finder(
                kwargs["eventfinder"], kwargs["channel"], kwargs["data_filter"]
            )
            self.rawdatacontrols.set_event_index_input(kwargs["event_range"])

    @log(logger=logger)
    def _write_back_reader(
        self, reader: str, channels: Sequence[int], data_filter: str
    ) -> None:
        """
        Show a reader, its channels and a filter without emitting.

        Held-off signals skip the request for the reader's channel list, so it is asked for
        here before the channels are selected.

        :param reader: the reader plugin's key
        :type reader: str
        :param channels: the channels to select
        :type channels: Sequence[int]
        :param data_filter: the filter plugin's key, or "" for no filtering
        :type data_filter: str
        """
        if self.rawdatacontrols.set_reader(reader):
            self.reader_channels_requested.emit(reader)
        else:
            self._say_not_shown("reader", reader)
        self._write_back_channels_and_filter(channels, data_filter)

    @log(logger=logger)
    def _write_back_finder(self, finder: str, channel: int, data_filter: str) -> None:
        """
        Show an event finder, its channel and a filter without emitting.

        :param finder: the event finder plugin's key
        :type finder: str
        :param channel: the channel to select
        :type channel: int
        :param data_filter: the filter plugin's key, or "" for no filtering
        :type data_filter: str
        """
        if not self.rawdatacontrols.set_eventfinder(finder):
            self._say_not_shown("event finder", finder)
        self._write_back_channels_and_filter([channel], data_filter)

    @log(logger=logger)
    def _handle_timer(self, parameters: Dict[str, Any]) -> None:
        """
        Open a time range selection dialog for a given event finder and update the internal time limits.

        :param parameters: Dictionary containing the 'eventfinder' key.
        :type parameters: Dict[str, Any]
        """
        finder = parameters["eventfinder"]
        if not finder or finder == "No Eventfinder":
            self.add_text_to_display.emit(
                "Add or select an event finder first: the Timer sets the time ranges "
                "it searches",
                self.__class__.__name__,
            )
            return
        if finder != "No Eventfinder":
            if finder not in self.analysis_time_limits:
                # A finder with no channels is left unregistered, so it has no limits to set.
                self.add_text_to_display.emit(
                    f"{finder} has no channels, so there are no time limits to set",
                    self.__class__.__name__,
                )
                return
            time_widget = TimeWidget(self.analysis_time_limits[finder])
            time_widget.exec()
            result = time_widget.get_result()
            if result is not None:
                self.analysis_time_limits[finder] = result

    @property
    def _event_controls(self) -> MetaEventTabControls:
        """
        The controls panel, under the name ``MetaEventTabView``'s shared methods use.

        Annotated with the base's type rather than ``RawDataControls`` so the override
        matches the declaration verbatim, which is what the plugin compliance test
        compares. Tab-specific code keeps using ``self.rawdatacontrols``.

        :return: the panel built by ``_build_controls``
        :rtype: MetaEventTabControls
        """
        return self.rawdatacontrols

    @log(logger=logger)
    def _handle_plot_events(self, parameters: Dict[str, Any]) -> None:
        """
        Ask the Controller for the selected events, ready to plot.

        One request rather than five separate look-ups - the finder's status and event
        count, the filter callable, the samplerate, then the events themselves. They are
        only useful together, and asking separately meant parking each answer where the
        next line read it back: the event count in particular bounds which indices are in
        range, so a stale one decides which events get plotted. The plot happens in
        ``set_event_plot_data``.

        :param parameters: Dictionary containing eventfinder, filter, channels, and event indices.
        :type parameters: Dict[str, Any]
        :return: None
        :rtype: None
        """
        try:
            eventfinder, data_filter, channels, events = (
                self._extract_plot_event_parameters(parameters)
            )
        except ValueError as e:
            self.logger.error(f"Parameter extraction failed: {repr(e)}")
            return
        if len(channels) > 1:
            self.add_text_to_display.emit(
                "Plot Events shows one channel at a time: tick a single channel and "
                "press Plot Events again",
                self.__class__.__name__,
            )
            return

        # As text, in one spelling per set of events: the Controller records what it
        # is handed, and a list of every index is what made a long range cost megabytes.
        self.event_plot_requested.emit(
            eventfinder,
            channels[0],
            self._format_event_indices(events or []),
            self._filter_key(parameters),
        )

    @log(logger=logger)
    def set_event_plot_data(
        self,
        event_data: Sequence[npt.NDArray[np.float64]],
        time_bases: Sequence[npt.NDArray[np.float64]],
        event_indices: Sequence[int],
    ) -> None:
        """
        Plot the events the Controller loaded, or report that there were none.

        ``event_indices`` is the surviving list: an event the finder could not supply is
        dropped by the Controller, so the traces and the indices labelling them stay
        aligned without this method having to prune anything.

        :param event_data: one array of samples per surviving event
        :type event_data: Sequence[npt.NDArray[np.float64]]
        :param time_bases: one time axis per event in microseconds, index-aligned with event_data and built by MetaModel.time_bases
        :type time_bases: Sequence[npt.NDArray[np.float64]]
        :param event_indices: the event indices that produced data, index-aligned with event_data
        :type event_indices: Sequence[int]
        :return: None
        :rtype: None
        """
        if not len(event_data):
            self.add_text_to_display.emit(
                "No data available for plotting", self.__class__.__name__
            )
            return
        self._update_event_plot(event_data, time_bases, event_indices)

    @log(logger=logger)
    def _update_event_plot(
        self,
        event_data: Sequence[npt.NDArray[np.float64]],
        time_bases: Sequence[npt.NDArray[np.float64]],
        event_indices: Sequence[int],
    ) -> None:
        """
        Plot the event data in a grid that gets as close to square as possible

        :param event_data: a list of event data to plot in a grid
        :type event_data: Sequence[npt.NDArray[np.float64]]
        :param time_bases: One time axis per event in microseconds, index-aligned with event_data. Built by MetaModel.time_bases.
        :type time_bases: Sequence[npt.NDArray[np.float64]]
        :param event_indices: the indices of the events to plot
        :type event_indices: Sequence[int]
        """
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            self.figure.clear()
        self._clear_cache()

        num_events = len(event_indices)
        num_rows, num_cols = self._factors(num_events)

        for i, (data, time, event) in enumerate(
            zip(event_data, time_bases, event_indices, strict=True)
        ):
            ax = self.figure.add_subplot(
                num_rows, num_cols, i + 1
            )  # Create subplots in a grid
            ax.plot(time, data / 1000)

            x_label = r"Time (us)"
            y_label = r"Current (nA)"
            dataset_label = f"Event {event}"

            self._update_cache(
                (time, dataset_label + " " + x_label),
                (data / 1000, dataset_label + " " + y_label),
            )

            if i % num_cols == 0:
                ax.set_ylabel(y_label)
            labelnum = (num_rows - 1) * num_cols
            if num_events % num_cols > 0:
                labelnum -= num_cols - num_events % num_cols
            if i >= labelnum:
                ax.set_xlabel(r"Time ($\mu s$)")
            ax.set_title(dataset_label)
            ax.grid(True)
        self.figure.set_layout_engine("constrained")
        self.canvas.draw()
        self._commit_cache()

    @log(logger=logger)
    def _handle_find_events(self, parameters: Dict[str, Any]) -> None:
        """
        Handle the initiation of the event finding process using the given parameters.

        :param parameters: Dictionary containing eventfinder, filter, and channels.
        :type parameters: Dict[str, Any]
        """
        self.logger.debug(
            "Starting to handle find events with parameters: %s", parameters
        )
        try:
            eventfinder, data_filter, channels = self._extract_event_parameters(
                parameters
            )
            self.logger.info("Event parameters extracted successfully.")
        except ValueError as e:
            self.logger.error("Parameter extraction failed: %s", repr(e))
            return

        if eventfinder is not None and channels is not None and data_filter is not None:
            # Asked at the intent boundary rather than inside _start_eventfinder: this is
            # where the user's click arrives, and it keeps the confirmation out of the
            # mechanism that the characterization suite drives directly.
            if data_filter == "No Filter" and not self.confirm_unfiltered_run(
                "Event finding"
            ):
                return
            self.logger.info("Valid parameters found: Starting event finder.")

            self._start_eventfinder(eventfinder, data_filter, channels)
        else:
            self.logger.warning(
                "Missing or invalid parameters: eventfinder=%s, channels=%s, data_filter=%s",
                eventfinder,
                channels,
                data_filter,
            )
            return
        self.logger.debug("Event finding process initiated.")

    @log(logger=logger)
    def _handle_commit_events(self, parameters: Dict[str, Any]) -> None:
        """
        Handle committing of found events to the selected writer plugin.

        :param parameters: Dictionary containing writer and channels.
        :type parameters: Dict[str, Any]
        """
        try:
            writer, channels = self._extract_commit_event_parameters(parameters)
        except ValueError as e:
            self.logger.error(f"Parameter extraction failed: {repr(e)}")
            return

        if isinstance(channels, list) and not channels:
            self.add_text_to_display.emit(
                "No channel is ticked, so nothing was committed",
                self.__class__.__name__,
            )
            return
        if writer is not None and channels is not None:
            # Ask what the output already holds before committing anything; the prompt
            # comes back through set_commit_statuses.
            self.commit_statuses_requested.emit(
                writer, channels if isinstance(channels, list) else [channels]
            )

    @log(logger=logger)
    def set_commit_statuses(
        self,
        writer: str,
        statuses: List[Tuple[int, Optional[str]]],
        experiment_name: str,
        output_file: str,
    ) -> None:
        """
        Confirm replacing any channel the output already holds, then ask for the commit.

        One prompt per held channel, as the event-finding prompt does, so declining one
        keeps that channel's events and skips only it. A stored experiment name that
        differs from ``experiment_name`` is named in the prompt for the user to decide
        on: the events file keys on channel alone, so a Yes replaces the other
        experiment's events.

        :param writer: the writer plugin's key
        :type writer: str
        :param statuses: (channel, stored experiment name or None) for each channel that answered
        :type statuses: List[Tuple[int, Optional[str]]]
        :param experiment_name: the experiment name this commit would store
        :type experiment_name: str
        :param output_file: the writer's output file, for the prompt
        :type output_file: str
        :return: None
        :rtype: None
        """
        approved: List[int] = []
        for channel, stored in statuses:
            if stored is not None:
                text = (
                    f"Channel {channel} already holds events in {output_file}. "
                    "Delete them and commit this run's events instead?"
                )
                if stored != experiment_name:
                    text += (
                        f"\n\nWarning: they were committed as experiment "
                        f"'{stored}', not '{experiment_name}'."
                    )
                reply = QMessageBox.question(
                    self,
                    "Confirmation",
                    text,
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                if reply == QMessageBox.No:
                    self.add_text_to_display.emit(
                        f"Did not commit channel {channel}; its events already in "
                        f"{output_file} were kept",
                        self.__class__.__name__,
                    )
                    continue
            approved.append(channel)

        if approved:
            self.commit_requested.emit(writer, approved, True)

    @log(logger=logger)
    def _start_eventfinder(
        self, eventfinder: str, data_filter: str, channels: Union[int, List[int]]
    ) -> None:
        """
        Ask the Controller which of these channels the finder has already completed.

        Two round trips rather than one, because the launch interleaves a plugin call
        with a question for the user: each channel's status is looked up, and only then
        is the user prompted before redoing a finished channel. The prompt belongs in the
        View and the look-up does not, so the statuses go out, the answers come back
        through ``set_eventfinding_statuses``, and the approved channels go out again.

        :param eventfinder: Identifier for the event finder plugin.
        :type eventfinder: str
        :param data_filter: Identifier for the filter plugin, or 'No Filter'.
        :type data_filter: str
        :param channels: Channel index, or list of channel indices, to run the event finder on.
        :type channels: Union[int, List[int]]
        :return: None
        :rtype: None
        """
        if not isinstance(channels, list):
            self.logger.warning("Channels parameter is not a list, converting to list.")
            channels = [channels]

        # "No Filter" collapses here, as it does for the other intents, so the Controller
        # never has to know the placeholder's spelling.
        filter_key = "" if data_filter in (None, "No Filter") else str(data_filter)
        self.eventfinding_statuses_requested.emit(eventfinder, channels, filter_key)

    @log(logger=logger)
    def set_eventfinding_statuses(
        self, eventfinder: str, statuses: List[Tuple[int, bool]], data_filter: str
    ) -> None:
        """
        Confirm any already-finished channels, then ask for the approved ones to run.

        The per-channel prompt is kept exactly as it was, including that declining one
        channel skips only that channel - a coarser guard that abandoned the batch would
        be a behaviour change.

        A channel with no configured time limits stops the whole launch, as before.
        **What changed is how it stops:** it used to raise ``KeyError`` out of this tab,
        which was survivable while the call chain started at a Qt signal on the View. It
        now runs inside a call from the Controller's slot, where an escaping exception
        would reach Qt, so it is reported instead. Nothing launches either way.

        :param eventfinder: the event finder plugin's key
        :type eventfinder: str
        :param statuses: (channel, already_finished) for each channel that answered
        :type statuses: List[Tuple[int, bool]]
        :param data_filter: the filter plugin's key, or "" for no filtering
        :type data_filter: str
        :return: None
        :rtype: None
        """
        approved: List[Tuple[int, List[Tuple[float, float]], Dict[str, Any]]] = []
        for channel, finished in statuses:
            if finished:
                reply = QMessageBox.question(
                    self,
                    "Confirmation",
                    f"Event finding was already completed in channel {channel}. Start over anyway?",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                if reply == QMessageBox.No:
                    continue  # Skip this channel
            try:
                approved.append(
                    (
                        channel,
                        self._ranges_for_channel(eventfinder, channel),
                        self._limits_for_channel(eventfinder, channel),
                    )
                )
            except KeyError:
                self.logger.error(
                    f"No time limits configured for {eventfinder} channel {channel}; "
                    "not starting event finding"
                )
                self.add_text_to_display.emit(
                    f"No time range is set for channel {channel}, so event finding did "
                    "not start",
                    self.__class__.__name__,
                )
                return

        if approved:
            self.eventfinding_requested.emit(eventfinder, approved, data_filter)

    @log(logger=logger)
    def _limits_for_channel(self, eventfinder: str, channel: int) -> Dict[str, Any]:
        """
        A copy of the Timer limits the user set for one channel of one event finder.

        Launched with the ranges and recorded with the entry, so replay can show the limits
        again. A copy, so a later Timer edit does not rewrite what was recorded. A finder or
        channel with no configured limits propagates ``KeyError`` from the lookup, as
        :py:meth:`_ranges_for_channel` does; the caller reports it.

        :param eventfinder: the event finder plugin's key
        :type eventfinder: str
        :param channel: the channel whose limits are wanted
        :type channel: int
        :return: the channel's limits, as the Timer stored them
        :rtype: Dict[str, Any]
        """
        return copy.deepcopy(self.analysis_time_limits[eventfinder][channel])

    @log(logger=logger)
    def _ranges_for_channel(
        self, eventfinder: str, channel: int
    ) -> List[Tuple[float, float]]:
        """
        The time ranges the user set for one channel of one event finder.

        An explicit ``ranges`` list is copied so the finder cannot mutate the tab's
        state; otherwise the single start/end pair becomes a one-element list, where a
        falsy end means "to the end of the signal" and the finder resolves it.

        A finder or channel with no configured limits propagates ``KeyError`` from the
        lookup, which the caller catches and reports. It is not declared as ``:raises:``
        because there is no ``raise`` statement here for pydoclint to match it against.

        :param eventfinder: the event finder plugin's key
        :type eventfinder: str
        :param channel: the channel whose limits are wanted
        :type channel: int
        :return: the ranges to search, in seconds
        :rtype: List[Tuple[float, float]]
        """
        channel_limits = self.analysis_time_limits[eventfinder][channel]
        if "ranges" in channel_limits:
            return list(channel_limits["ranges"])  # Copy to avoid mutation
        start = channel_limits.get("start", 0.0)
        end = channel_limits.get("end", 0.0) or 0.0
        return [(start, end)]

    @log(logger=logger)
    def _extract_plot_event_parameters(
        self, parameters: Dict[str, Any]
    ) -> Tuple[Optional[str], Optional[str], List[int], Optional[List[int]]]:
        """
        Extract event plotting parameters from input.

        :param parameters: Input parameter dictionary.
        :type parameters: Dict[str, Any]
        :return: (eventfinder, data_filter, channels, events)
        :rtype: Tuple[Optional[str], Optional[str], List[int], Optional[List[int]]]
        """
        eventfinder = parameters.get("eventfinder")
        data_filter = parameters.get("filter")
        channels = self._channels_from(parameters)
        events = parameters.get("event_index")
        return eventfinder, data_filter, channels, events

    @log(logger=logger)
    def _extract_event_parameters(
        self, parameters: Dict[str, Any]
    ) -> Tuple[Optional[str], Optional[str], List[int]]:
        """
        Extract parameters used for event finding.

        :param parameters: Dictionary of parameters.
        :type parameters: Dict[str, Any]
        :return: (eventfinder, data_filter, channels)
        :rtype: Tuple[Optional[str], Optional[str], List[int]]
        """
        eventfinder = parameters.get("eventfinder")
        data_filter = parameters.get("filter")
        channels = self._channels_from(parameters)
        return eventfinder, data_filter, channels

    @log(logger=logger)
    def _shift_range_and_update_trace(
        self, parameters: Dict[str, Any], direction: str
    ) -> None:
        """
        Shift numeric range left or right and update the plot and GUI input.

        :param parameters: Dictionary containing current trace plotting parameters.
        :type parameters: Dict[str, Any]
        :param direction: Direction to shift ('left' or 'right').
        :type direction: str
        """

        # Extract and validate parameters
        try:
            reader, channels, start, length = self._extract_plot_parameters(parameters)
        except ValueError as e:
            self.logger.error(f"Failed to extract plot parameters: {repr(e)}")
            return

        if direction not in ("left", "right"):
            self.logger.error(f"Invalid direction: {direction}")
            return

        # Compute original range
        start = start
        length = length
        end = start + length

        original_range = (start, end)
        self.logger.debug(f"Original range: {original_range}")

        # Shift the range
        offset = 0
        shifted_ranges = self._shift_ranges([original_range], direction, offset)
        self.logger.debug(f"Shifted ranges: {shifted_ranges}")

        # Extract new start and end
        new_start, new_end = shifted_ranges[0]
        new_length = new_end - new_start

        # Prevent negative start
        if new_start < 0:
            self.add_text_to_display.emit(
                "Cannot move the trace window left past 0 s", self.__class__.__name__
            )
            new_start = start
            new_length = length
        else:
            self.logger.debug(
                f"Shifting range {direction}: new start={new_start}, length={new_length}"
            )

        # Update GUI range entry box
        self.rawdatacontrols.set_range_inputs(new_start, new_length)

        new_params = parameters.copy()
        new_params["start_time"] = new_start

        self._handle_load_data_and_update_plot(new_params)

    @log(logger=logger)
    def _handle_load_data_and_update_plot(
        self, parameters: Dict[str, Any], baseline: bool = False
    ) -> None:
        """
        Handle data loading and update the main signal plot.

        This method:
        - Extracts plot parameters (reader, channels, start, length)
        - Loads data using the specified reader for each channel
        - Optionally applies a filter to the data
        - Updates the main plot area with the retrieved data

        :param parameters: Dictionary containing reader, channels, start time, length, and optional filter.
        :type parameters: Dict[str, Any]
        :param baseline: If True, overlay baseline mean/std statistics on the plot.
        :type baseline: bool
        """
        # Extract and validate parameters
        try:
            reader, channels, start, length = self._extract_plot_parameters(parameters)
        except ValueError as e:
            self.logger.error(f"Parameter extraction failed: {repr(e)}")
            return

        # Load data and update plot
        if self._validate_plot_parameters(reader, channels, start, length):
            # Loading and filtering are the Controller's, so the plot happens in
            # set_trace_data when it hands the channels back.
            self.trace_data_requested.emit(
                reader, channels, start, length, self._filter_key(parameters), baseline
            )
        else:
            self.logger.error("Invalid parameters for plotting data")

    @log(logger=logger)
    def _filter_key(self, parameters: Dict[str, Any]) -> str:
        """
        Read the selected filter out of a parameter dict as a plain key.

        The controls panel reports "no filter" as either a missing key or the literal
        ``"No Filter"``; both collapse to the empty string here so the intent signals can
        carry a plain ``str`` rather than an ``object``.

        :param parameters: the parameter dict the controls panel emitted
        :type parameters: Dict[str, Any]
        :return: the filter plugin's key, or "" if none is selected
        :rtype: str
        """
        data_filter = parameters.get("filter")
        if not data_filter or data_filter == "No Filter":
            return ""
        return str(data_filter)

    @log(logger=logger)
    def set_trace_data(
        self,
        data_list: Sequence[npt.NDArray[np.float64]],
        time_bases: Sequence[npt.NDArray[np.float64]],
        channels: Sequence[int],
        start: float,
        baseline: bool,
    ) -> None:
        """
        Plot the trace the Controller loaded, or report that there was none.

        The tail of ``_handle_load_data_and_update_plot``. ``channels`` is the
        **surviving** list - a channel the reader could not supply is dropped by the
        Controller - so it and ``data_list`` stay index-aligned without this method
        having to prune anything.

        :param data_list: one array per surviving channel
        :type data_list: Sequence[npt.NDArray[np.float64]]
        :param time_bases: one time axis per channel, index-aligned with data_list
        :type time_bases: Sequence[npt.NDArray[np.float64]]
        :param channels: the channels that produced data, index-aligned with data_list
        :type channels: Sequence[int]
        :param start: the start time being plotted from
        :type start: float
        :param baseline: whether the user asked for the baseline band
        :type baseline: bool
        :return: None
        :rtype: None
        """
        if not len(data_list):
            self.add_text_to_display.emit(
                "No data available for plotting", self.__class__.__name__
            )
            return
        if baseline:
            # The fitting is the Model's, so the plot happens when the Controller
            # hands the statistics back.
            # The axes travel with the request rather than being rebuilt on the way
            # back: the Controller resolved the samplerate to make them and does not
            # have it in scope in the answering slot.
            self.baseline_stats_requested.emit(
                data_list, list(time_bases), channels, start
            )
        else:
            self.update_plot(data_list, time_bases, channels, start)

    @log(logger=logger)
    def _handle_load_data_and_update_psd(self, parameters: Dict[str, Any]) -> None:
        """
        Handle data loading and update the PSD (Power Spectral Density) plot.

        This method extracts plotting parameters, loads data from the reader,
        optionally applies a filter, emits the signal to calculate PSD, and updates the PSD plot.

        :param parameters: Dictionary containing reader, channels, start time, length, and optional filter.
        :type parameters: Dict[str, Any]
        """
        try:
            reader, channels, start, length = self._extract_plot_parameters(parameters)
        except ValueError as e:
            self.logger.error(f"Parameter extraction failed: {repr(e)}")
            return

        # Load data and update plot
        if self._validate_plot_parameters(reader, channels, start, length):
            # As on the trace path, the loading is the Controller's and the PSD
            # happens in set_trace_for_psd.
            self.psd_data_requested.emit(
                reader,
                channels,
                start,
                length,
                self._filter_key(parameters),
                dict(parameters.get("psd_options", {})),
            )
        else:
            self.logger.error("Invalid parameters for plotting data")

    @log(logger=logger)
    def _edit_psd_options(self) -> None:
        """
        Let the user set Update PSD's segment length, overlap, fit and thresholds in a settings dialog.
        """
        current = self.rawdatacontrols.psd_options
        settings: Dict[str, Dict[str, Any]] = {}
        for name, (label, kind, limits) in self.PSD_OPTION_FIELDS.items():
            settings[label] = {"Type": kind, "Value": current[name], **limits}
        dialog = DictDialog(
            settings, name="Update PSD", title="PSD Options", editable=False
        )
        dialog.exec()
        result, _ = dialog.get_result()
        if result is None:
            return
        self.rawdatacontrols.set_psd_options(
            {
                name: result[label]["Value"]
                for name, (label, _, _) in self.PSD_OPTION_FIELDS.items()
            }
        )

    @log(logger=logger)
    def set_trace_for_psd(
        self,
        data_list: Sequence[npt.NDArray[np.float64]],
        channels: Sequence[int],
        options: Optional[Dict[str, Any]] = None,
    ) -> None:
        """
        Compute and draw the PSD of the trace the Controller loaded.

        Only the *loading* happens elsewhere; the PSD computation below asks this tab's
        own Controller through ``calculate_psd`` and reads the answer back off
        ``psd_kept_indices`` and friends on the next statement. That read is safe because
        the connection is direct, so ``set_psd`` has already run by the time it returns -
        an invariant worth knowing before anyone makes the connection queued.

        :param data_list: one array per surviving channel
        :type data_list: Sequence[npt.NDArray[np.float64]]
        :param channels: the channels that produced data, index-aligned with data_list
        :type channels: Sequence[int]
        :param options: the PSD options, by ``RawDataController.load_psd_data``'s parameter names; None for its defaults
        :type options: Optional[Dict[str, Any]]
        :return: None
        :rtype: None
        """
        if not len(data_list):
            self.add_text_to_display.emit(
                "No data available for psd calculation", self.__class__.__name__
            )
            return
        self.calculate_psd.emit(
            list(data_list), self.plot_samplerate, dict(options or {})
        )
        psd_channels = [channels[i] for i in self.psd_kept_indices]
        self.update_psd(
            self.Pxx_list,
            self.rms_list,
            self.psd_frequency,
            psd_channels,
            self.psd_fits,
            self.psd_fit_options,
        )

    @log(logger=logger)
    def set_psd(
        self,
        Pxx_list: List[npt.NDArray[np.float64]],
        rms_list: List[npt.NDArray[np.float64]],
        frequency: Optional[npt.NDArray[np.float64]],
        kept_indices: List[int],
        fits: Optional[List[Tuple[float, float]]] = None,
        fit_options: Optional[Dict[str, Any]] = None,
    ) -> None:
        """
        Set the PSD and RMS lists for visualization.

        :param Pxx_list: Power spectral density data, one array per kept channel.
        :type Pxx_list: List[npt.NDArray[np.float64]]
        :param rms_list: RMS noise data, one array per kept channel.
        :type rms_list: List[npt.NDArray[np.float64]]
        :param frequency: Frequency axis data, or None if no channel was processed.
        :type frequency: Optional[npt.NDArray[np.float64]]
        :param kept_indices: Indices into the channel list passed to calculate_psd that were successfully processed, since some channels may have been skipped.
        :type kept_indices: List[int]
        :param fits: each kept channel's fitted slope and intercept, or None for no fit
        :type fits: Optional[List[Tuple[float, float]]]
        :param fit_options: the fit range and the thresholds, by parameter name
        :type fit_options: Optional[Dict[str, Any]]
        """
        self.Pxx_list = Pxx_list
        self.rms_list = rms_list
        self.psd_frequency = frequency
        self.psd_kept_indices = kept_indices
        self.psd_fits = fits
        self.psd_fit_options = dict(fit_options or {})

    @log(logger=logger)
    def _extract_plot_parameters(
        self, parameters: Dict[str, Any]
    ) -> Tuple[Optional[str], List[int], float, float]:
        """
        Extract reader, channel, start time, and length from parameters.

        :param parameters: Parameter dictionary.
        :type parameters: Dict[str, Any]
        :return: (reader, channels, start, length)
        :rtype: Tuple[Optional[str], List[int], float, float]
        """
        reader = parameters.get("reader")
        channels = self._channels_from(parameters)
        start = float(parameters["start_time"])
        length = float(parameters["length"])
        return reader, channels, start, length

    @log(logger=logger)
    def _validate_plot_parameters(
        self,
        reader: Optional[str],
        channel: Optional[List[int]],
        start: Optional[float],
        length: Optional[float],
    ) -> bool:
        """
        Validate the extracted parameters for plotting.

        :param reader: Reader plugin name.
        :type reader: Optional[str]
        :param channel: List of channel numbers.
        :type channel: Optional[List[int]]
        :param start: Start time.
        :type start: Optional[float]
        :param length: Duration.
        :type length: Optional[float]
        :return: True if all parameters are valid, else False.
        :rtype: bool
        """
        return all([reader, channel is not None, start is not None, length is not None])

    @log(logger=logger)
    def _handle_other_actions(
        self, action_name: str, parameters: Dict[str, Any]
    ) -> None:
        """
        Handle plugin-specific actions not otherwise accounted for.

        :param action_name: Action to execute.
        :type action_name: str
        :param parameters: Parameters needed for the action.
        :type parameters: Dict[str, Any]
        """
        reader = parameters.get("reader")
        if reader and reader != "No Reader":
            self.reader_channels_requested.emit(reader)

    @log(logger=logger)
    def update_channels(self, channels: Sequence[int]) -> None:
        """
        Update the channel combo box with available channels.

        :param channels: Available channel identifiers.
        :type channels: Sequence[int]
        """
        self.rawdatacontrols.update_channels(channels)
        self.logger.info("Updated channels in RawDataControls through RawDataView")

    def get_walkthrough_steps(self) -> List[WalkthroughStep]:
        return [
            # Raw Data Tab
            (
                "Raw Data Tab",
                "You're now in the 'Raw Data' tab. Click the '+' button to add a reader.",
                "RawDataView",
                lambda: [self.rawdatacontrols.readers_add_button],
            ),
            (
                "Raw Data Tab",
                "Great! A reader has been added. Now, select a channel from the dropdown menu to proceed.",
                "RawDataView",
                lambda: [self.rawdatacontrols.channel_comboBox],
            ),
            (
                "Raw Data Tab",
                "Perfect. Click the '+' button to add a filter.",
                "RawDataView",
                lambda: [self.rawdatacontrols.filters_add_button],
            ),
            (
                "Raw Data Tab",
                "Now, enter a valid start time to prepare your trace.",
                "RawDataView",
                lambda: [self.rawdatacontrols.start_time_lineEdit],
            ),
            (
                "Raw Data Tab",
                "Click 'Update Trace' to visualize your raw data.",
                "RawDataView",
                lambda: [self.rawdatacontrols.update_trace_pushButton],
            ),
            (
                "Raw Data Tab",
                "Navigate the trace efficiently using the arrow buttons.",
                "RawDataView",
                lambda: [
                    self.rawdatacontrols.left_trace_arrow_button,
                    self.rawdatacontrols.right_trace_arrow_button,
                ],
            ),
            (
                "Raw Data Tab",
                "Need to check the noise across frequencies? Click 'Update PSD' to view the power spectral density.",
                "RawDataView",
                lambda: [self.rawdatacontrols.update_psd_pushButton],
            ),
            (
                "Raw Data Tab",
                "Click the '+' button to add an event finder.",
                "RawDataView",
                lambda: [self.rawdatacontrols.eventfinders_add_button],
            ),
            (
                "Raw Data Tab",
                "Then, click 'Find Events' to begin detection.",
                "RawDataView",
                lambda: [self.rawdatacontrols.find_events_pushButton],
            ),
            (
                "Raw Data Tab",
                "To refine performance, restrict the time range using the timer button.",
                "RawDataView",
                lambda: [self.rawdatacontrols.timer_pushButton],
            ),
            (
                "Raw Data Tab",
                "If events have been successfully found — you can confirm this on the right-side panel — you may now enter the event indices you wish to inspect.",
                "RawDataView",
                lambda: [self.rawdatacontrols.event_index_lineEdit],
            ),
            (
                "Raw Data Tab",
                "Now click 'Plot Events' to see the result.",
                "RawDataView",
                lambda: [self.rawdatacontrols.plot_events_pushButton],
            ),
            (
                "Raw Data Tab",
                "Use these arrows to quickly browse between plotted events.",
                "RawDataView",
                lambda: [
                    self.rawdatacontrols.left_plot_arrow_button,
                    self.rawdatacontrols.right_plot_arrow_button,
                ],
            ),
            (
                "Raw Data Tab",
                "If you are happy with your events, you can now click the '+' button to add a writer.",
                "RawDataView",
                lambda: self.rawdatacontrols.writers_add_button,
            ),
            (
                "Raw Data Tab",
                "Finally, click 'Commit Events' to save your findings into an events database.",
                "RawDataView",
                lambda: self.rawdatacontrols.commit_btn,
            ),
            (
                "Raw Data Tab",
                "Note: At any time, you can click 'Export Plot Data' to save your graph.",
                "RawDataView",
                lambda: self.rawdatacontrols.export_plot_data_pushButton,
            ),
        ]

    def get_current_view(self) -> str:
        return "RawDataView"
