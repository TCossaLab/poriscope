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


import functools
import logging
from typing import Any, Callable, List, Optional, Tuple, override

from PySide6.QtCore import Slot

from poriscope.plugins.analysistabs.EventAnalysisModel import EventAnalysisModel
from poriscope.plugins.analysistabs.EventAnalysisView import EventAnalysisView
from poriscope.utils.DocstringDecorator import inherit_docstrings
from poriscope.utils.LogDecorator import log, register_action
from poriscope.utils.MetaEventTabController import MetaEventTabController


@inherit_docstrings
class EventAnalysisController(MetaEventTabController):
    """
    Subclass of MetaEventTabController for for managing event analysis view-model logic.

    Connects the EventAnalysisModel and EventAnalysisView.
    """

    logger = logging.getLogger(__name__)

    #: Redeclared with this tab's own types, so the type checker sees the methods
    #: the base View and Model do not have (see MetaController.view).
    view: EventAnalysisView
    model: EventAnalysisModel

    @log(logger=logger)
    @override
    def _init(self) -> None:
        self.view = EventAnalysisView()
        self.model = EventAnalysisModel()

    @log(logger=logger)
    @override
    def _setup_connections(self) -> None:
        self.view.loader_channels_requested.connect(self.request_loader_channels)
        self.view.write_requested.connect(self.write_events)
        self.view.fitting_statuses_requested.connect(self.request_fitting_statuses)
        self.view.fitting_requested.connect(self.start_fitting)
        self.view.event_plot_requested.connect(self.load_event_plot)

    @log(logger=logger)
    @Slot(str, str, int, str, str, bool)
    @register_action(
        "plot_events",
        kind="view",
        figure="plot",
        depends_on=("eventfitter", "channel"),
        skip_on_false=True,
        plugin_args=("loader", "eventfitter", "data_filter"),
    )
    def load_event_plot(
        self,
        loader: str,
        eventfitter: str,
        channel: int,
        event_range: str,
        data_filter: str,
        raw: bool,
    ) -> bool:
        """
        Load the selected events, their raw traces and their fits, ready to plot.

        Eight calls and the assembly that turns their answers into plot arguments, all
        on this side: it is pure data marshalling - no Qt and no matplotlib - so none of
        it belongs in the widget. ``_update_event_plot`` stays in the View.

        **The alignment this builds is the load-bearing part.** ``event_data`` and
        ``labels`` take one to three entries per event - the data, then optionally the raw
        trace, then optionally the fit - while the six feature lists take exactly *one*
        placeholder per event, and an event's features are written to its own placeholder.
        So ``event_data`` is routinely longer than ``vertical_lines``, and ``num_events``
        counts events rather than traces. Getting that wrong attaches a fit's features to
        another event's subplot, which no gate would notice.

        **Three different unpacking rules, which the bus used to apply implicitly** from
        each callee's declared return type. ``load_event`` returns a dict whose ``data``
        key is the samples; ``get_fitted_event`` returns a bare array and must not be
        unwrapped; ``get_plot_features`` returns a six-tuple in the order
        (vertical, horizontal, points, vlabels, hlabels, plabels). All three are explicit
        here.

        **A fitter's fits are only drawn over its own loader's events.** A fit is indexed
        by event number within the loader the fitter was built on, so overlaying it on
        another loader's events would draw fit *n* over a different event *n*. The
        fitter's ``MetaEventLoader`` parent is compared with ``loader`` once per request;
        on a mismatch the status panel names both loaders and the traces are still
        plotted, since only the fit and feature overlays are invalid.

        **One call hoisted.** ``get_eventfitting_status`` takes only the channel, so the
        View asking it once per *event* asked the same question N times. It is asked once
        per request now, as the samplerate was on RawData's trace path.

        :param loader: the event loader plugin's key
        :type loader: str
        :param eventfitter: the event fitter plugin's key, or "No Event Fitter"
        :type eventfitter: str
        :param channel: the single channel whose events are being plotted
        :type channel: int
        :param event_range: the events the user selected, as range text such as
            ``"0-4,7"``. Recorded as text, so a long range stays short in the history and
            the session file
        :type event_range: str
        :param data_filter: the filter plugin's key, or "" for no filtering
        :type data_filter: str
        :param raw: whether to overlay each event's unfiltered trace
        :type raw: bool
        :return: True if events were plotted, False if there was nothing to plot
        :rtype: bool
        """
        try:
            num_available = self.model.call(
                "MetaEventLoader", loader, "get_num_events", channel
            )
        except Exception as e:
            self.logger.error(
                f"Unable to read the event count for channel {channel}: {repr(e)}"
            )
            self.add_text_to_display.emit(
                f"Unable to read the event count for channel {channel}: {e}",
                self.__class__.__name__,
            )
            return False

        expanded = self._expand_event_range(event_range)
        if expanded is None:
            self.add_text_to_display.emit(
                f"The event range {event_range!r} could not be read, so nothing "
                "was plotted",
                self.__class__.__name__,
            )
            return False
        events = expanded
        if not events:
            return False

        out_of_range = [event for event in events if event >= num_available]
        events = [event for event in events if event < num_available]
        if out_of_range:
            self.logger.info(
                f"Some event indices were out of bounds, truncating indices above {num_available - 1}"
            )
            label = "event" if len(out_of_range) == 1 else "events"
            indices = ", ".join(str(event) for event in out_of_range)
            self.add_text_to_display.emit(
                f"Channel {channel} holds {num_available} events (0-{num_available - 1}), "
                f"so {label} {indices} could not be plotted",
                self.__class__.__name__,
            )
        if not events:
            return False

        # The View no longer holds a samplerate: the time axis is a property of the
        # samples and the rate they were taken at, so the Model builds it and the
        # traces arrive already paired with it.
        samplerate = self._loader_samplerate(loader, channel)
        try:
            callable_filter = self._resolve_callable_filter(
                data_filter, lambda: samplerate
            )
        except ValueError:
            return False

        fitting_done = False
        if eventfitter != "No Event Fitter":
            readable, fitter_loader = self._parent_key(
                "MetaEventFitter", eventfitter, "MetaEventLoader"
            )
            if readable:
                if fitter_loader == loader:
                    fitting_done = self._fitting_is_done(eventfitter, channel)
                else:
                    self.add_text_to_display.emit(
                        f"Fit not shown: {eventfitter} was fitted on {fitter_loader}, "
                        f"but {loader} is selected. Plotting {loader}'s events without "
                        f"fits; select an event fitter that uses {loader} to see fits.",
                        self.__class__.__name__,
                    )

        event_data: List[Any] = []
        labels: List[str] = []
        # One entry per surviving event; each is that event's whole feature list, or
        # None where the fitter supplied none.
        vertical_lines: List[Optional[List[float]]] = []
        horizontal_lines: List[Optional[List[float]]] = []
        points: List[Optional[List[Tuple[float, float]]]] = []
        vlabels: List[Optional[List[str]]] = []
        hlabels: List[Optional[List[str]]] = []
        plabels: List[Optional[List[str]]] = []
        num_events = 0
        # Events of a fitted channel the fitter holds no fit for: it rejected them.
        unfitted: List[int] = []

        for event in events:
            payload = self._load_one_event(loader, channel, event, callable_filter)
            if payload is None:
                self.logger.warning(f"No data loaded for event {event}, skipping")
                continue

            event_data.append(payload)
            labels.append(f"Event {event} Data")
            vertical_lines.append(None)
            horizontal_lines.append(None)
            points.append(None)
            vlabels.append(None)
            hlabels.append(None)
            plabels.append(None)
            num_events += 1

            if raw and callable_filter is not None:
                unfiltered = self._load_one_event(loader, channel, event, None)
                if unfiltered is not None:
                    # Shares this event's subplot, so it takes no new placeholder.
                    event_data.append(unfiltered)
                    labels.append(f"Event {event} Raw")

            if not fitting_done:
                continue

            fit = self._load_one_fit(eventfitter, channel, event)
            if fit is not None:
                event_data.append(fit)
                labels.append(f"Event {event} Fit")
            else:
                unfitted.append(event)

            supplied = self._load_one_feature_set(eventfitter, channel, event)
            if supplied is not None:
                (
                    vertical_lines[-1],
                    horizontal_lines[-1],
                    points[-1],
                    vlabels[-1],
                    hlabels[-1],
                    plabels[-1],
                ) = supplied

        if unfitted:
            self.add_text_to_display.emit(
                f"{eventfitter} holds no fit for event"
                f"{'s' if len(unfitted) > 1 else ''} "
                f"{', '.join(str(event) for event in unfitted)} in channel {channel}, "
                "so no fit is drawn there",
                self.__class__.__name__,
            )
        self.view.set_event_plot_data(
            event_data,
            self.model.time_bases(event_data, samplerate, scale=1e6),
            labels,
            num_events,
            vertical_lines,
            horizontal_lines,
            points,
            vlabels,
            hlabels,
            plabels,
            raw,
        )
        return bool(event_data)

    @log(logger=logger)
    def _loader_samplerate(self, loader: str, channel: int) -> float:
        """
        The loader's samplerate for a channel, or 1 so the axis falls back to indices.

        Note this takes the channel, unlike the event *finder*'s no-argument version -
        the two are easy to conflate when converting both tabs.

        :param loader: the event loader plugin's key
        :type loader: str
        :param channel: the channel being plotted
        :type channel: int
        :return: the samplerate in Hz, or 1 if it could not be read
        :rtype: float
        """
        try:
            samplerate: float = self.model.call(
                "MetaEventLoader", loader, "get_samplerate", channel
            )
        except Exception:
            self.logger.warning(
                "Unable to get samplerate, time axis will indicate raw data index"
            )
            return 1
        return samplerate

    @log(logger=logger)
    def _fitter_samplerate(self, eventfitter: str, channel: int) -> float:
        """
        The fitter's samplerate for a channel, or 1 if it could not be read.

        The fitter reads events through its loader, so this is the rate of the data a
        filter handed to ``fit_events`` will see.

        :param eventfitter: the event fitter plugin's key
        :type eventfitter: str
        :param channel: the channel being fitted
        :type channel: int
        :return: the samplerate in Hz, or 1 if it could not be read
        :rtype: float
        """
        try:
            samplerate: float = self.model.call(
                "MetaEventFitter", eventfitter, "get_samplerate", channel
            )
        except Exception:
            self.logger.warning(
                f"Unable to read the samplerate of {eventfitter} channel {channel}; "
                "a filter is applied unchecked"
            )
            return 1
        return samplerate

    @log(logger=logger)
    def _fitting_is_done(self, eventfitter: str, channel: int) -> bool:
        """
        Whether this channel has been fitted, which gates the fit and feature overlays.

        Asked once per request rather than once per event: it takes only the channel, so
        the View was asking the same question N times.

        :param eventfitter: the event fitter plugin's key
        :type eventfitter: str
        :param channel: the channel being plotted
        :type channel: int
        :return: True if the channel has been fitted
        :rtype: bool
        """
        try:
            return bool(
                self.model.call(
                    "MetaEventFitter", eventfitter, "get_eventfitting_status", channel
                )
            )
        except Exception as e:
            self.logger.error(
                f"Unable to read fitting status for channel {channel}: {repr(e)}"
            )
            return False

    @log(logger=logger)
    def _load_one_event(
        self,
        loader: str,
        channel: int,
        event: int,
        data_filter: Optional[Callable],
    ) -> Optional[Any]:
        """
        One event's samples, unwrapped from the dict the loader returns.

        ``load_event`` declares ``-> Dict[...]`` and the samples are under ``data``; the
        bus passed the whole dict to ``update_plot_data``, which did the unwrap. It is
        explicit here.

        :param loader: the event loader plugin's key
        :type loader: str
        :param channel: the channel being plotted
        :type channel: int
        :param event: the event index
        :type event: int
        :param data_filter: the callable to filter with, or None for the raw trace
        :type data_filter: Optional[Callable]
        :return: the samples, or None if the event could not be loaded
        :rtype: Optional[Any]
        """
        try:
            payload = self.model.call(
                "MetaEventLoader", loader, "load_event", channel, event, data_filter
            )
        except Exception as e:
            self.logger.error(
                f"Unable to retrieve requested data for event {event}: {repr(e)}"
            )
            return None
        if payload is None:
            return None
        return payload["data"] if isinstance(payload, dict) else payload

    @log(logger=logger)
    def _load_one_fit(
        self, eventfitter: str, channel: int, event: int
    ) -> Optional[Any]:
        """
        One event's fitted trace, or None where there is none to draw.

        ``get_fitted_event`` declares ``-> Optional[NDArray]``, so unlike ``load_event``
        its answer is the samples already and must not be unwrapped.

        :param eventfitter: the event fitter plugin's key
        :type eventfitter: str
        :param channel: the channel being plotted
        :type channel: int
        :param event: the event index
        :type event: int
        :return: the fitted samples, or None
        :rtype: Optional[Any]
        """
        try:
            return self.model.call(
                "MetaEventFitter", eventfitter, "get_fitted_event", channel, event
            )
        except Exception as e:
            self.logger.error(
                f"Fit for event {event} could not be loaded in channel {channel}, skipping: {e}"
            )
            return None

    @log(logger=logger)
    def _load_one_feature_set(
        self, eventfitter: str, channel: int, event: int
    ) -> Optional[Tuple[Any, Any, Any, Any, Any, Any]]:
        """
        One event's feature overlays, in the order the fitter declares them.

        ``get_plot_features`` declares a six-tuple of
        (vertical, horizontal, points, vlabels, hlabels, plabels), which the bus splatted
        across ``update_features``' six parameters. Returned whole here and unpacked by
        the caller into that event's placeholders.

        :param eventfitter: the event fitter plugin's key
        :type eventfitter: str
        :param channel: the channel being plotted
        :type channel: int
        :param event: the event index
        :type event: int
        :return: the six feature values, or None if they could not be read
        :rtype: Optional[Tuple[Any, Any, Any, Any, Any, Any]]
        """
        try:
            supplied = self.model.call(
                "MetaEventFitter", eventfitter, "get_plot_features", channel, event
            )
        except KeyError as e:
            self.logger.info(
                f"Event {event} not found in channel {channel} to get features, skipping: {e}"
            )
            return None
        except Exception as e:
            self.logger.error(
                f"An unexpected error occured while trying to overlay features on the event: {e}"
            )
            return None
        return supplied

    def _parent_key(
        self, metaclass: str, key: str, parent_metaclass: str
    ) -> Tuple[bool, Optional[str]]:
        """
        Name the plugin of one family that another plugin was built on.

        :param metaclass: the family of the plugin whose parent is wanted
        :type metaclass: str
        :param key: the plugin's key
        :type key: str
        :param parent_metaclass: the family of the parent wanted
        :type parent_metaclass: str
        :return: (readable, parent key); readable is False when the plugin's parents
            could not be read, and the key is None when they hold none of that family
        :rtype: Tuple[bool, Optional[str]]
        """
        try:
            parents = self.model.call(metaclass, key, "get_parents")
        except Exception as e:
            self.logger.error(
                f"Unable to read {key}'s parent {parent_metaclass}: {repr(e)}"
            )
            return False, None
        parent = next((k for meta, k in parents if meta == parent_metaclass), None)
        return True, parent

    @log(logger=logger)
    @Slot(str, str, list, str)
    def request_fitting_statuses(
        self, loader: str, eventfitter: str, channels: List[int], data_filter: str
    ) -> None:
        """
        Ask the fitter which channels it has already fitted, for the View to confirm.

        The first half of the fitting launch, and the analogue of
        ``RawDataController.request_eventfinding_statuses``: every channel's status is
        resolved here, in one call. Asking per channel and reading each answer back off
        the widget is how the "start over?" prompt gets shown, or skipped, for the wrong
        channel - a look-up that fails leaves the previous channel's fitted-ness in
        place.

        The launch is refused here, before any status is read, when the selected loader
        is not the one the fitter was built on (or that cannot be established): a fitter
        only ever reads its own loader, so fitting would run on a file other than the one
        the user selected. The status prompt and ``start_fitting`` are only reachable
        through this slot, so this is the one place the check is made.

        :param loader: the event loader plugin's key selected in the tab
        :type loader: str
        :param eventfitter: the event fitter plugin's key
        :type eventfitter: str
        :param channels: the channels the user asked to fit
        :type channels: List[int]
        :param data_filter: the filter plugin's key, or "" for no filtering
        :type data_filter: str
        :return: None
        :rtype: None
        """
        readable, fitter_loader = self._parent_key(
            "MetaEventFitter", eventfitter, "MetaEventLoader"
        )
        if not readable or fitter_loader is None:
            self.add_text_to_display.emit(
                f"Fitting not started: could not establish which loader {eventfitter} "
                f"was built on, so it cannot be checked against {loader}. Select "
                f"an event fitter that uses {loader}.",
                self.__class__.__name__,
            )
            return
        if fitter_loader != loader:
            self.add_text_to_display.emit(
                f"Fitting not started: {eventfitter} was built on {fitter_loader}, "
                f"but {loader} is selected. Select an event fitter that uses "
                f"{loader}, or the loader {eventfitter} uses.",
                self.__class__.__name__,
            )
            return

        statuses: List[Tuple[int, bool]] = []
        for channel in channels:
            try:
                fitted = self.model.call(
                    "MetaEventFitter", eventfitter, "get_eventfitting_status", channel
                )
            except Exception as e:
                self.logger.error(
                    f"Unable to read fitting status for channel {channel}: {repr(e)}"
                )
                self.add_text_to_display.emit(
                    f"Unable to read the state of channel {channel}, so it was skipped: {e}",
                    self.__class__.__name__,
                )
                continue
            statuses.append((channel, bool(fitted)))
        self.view.set_fitting_statuses(eventfitter, statuses, data_filter)

    @log(logger=logger)
    @Slot(str, list, str)
    def start_fitting(
        self, eventfitter: str, channels: List[int], data_filter: str
    ) -> None:
        """
        Fit the approved channels, one channel at a time.

        Each channel is launched by :py:meth:`fit_channel`, which is the recorded action.
        A channel that cannot be launched is reported and skipped, and the ones that did
        register still run, for the same reason as ``write_events``.

        :param eventfitter: the event fitter plugin's key
        :type eventfitter: str
        :param channels: the channels the user approved
        :type channels: List[int]
        :param data_filter: the filter plugin's key, or "" for no filtering
        :type data_filter: str
        :return: None
        :rtype: None
        """
        for channel in channels:
            self.fit_channel(eventfitter, channel, data_filter)

    @log(logger=logger)
    @register_action(
        "fit_events",
        kind="result",
        key=("eventfitter", "channel"),
        skip_on_false=True,
        plugin_args=("eventfitter", "data_filter"),
    )
    def fit_channel(self, eventfitter: str, channel: int, data_filter: str) -> bool:
        """
        Launch the fitter on one channel and run it.

        ``silent`` and ``indices`` are passed explicitly as False and None because the
        View always did, even though both match their defaults: stating them means this
        call does not change meaning if a default ever does.

        The generator is registered and run here, not by the caller, because a replayed
        entry launches one channel with no loop around it. ``run_generators`` starts only
        the channels not already running, so a batch starts the same workers as before.

        :param eventfitter: the event fitter plugin's key
        :type eventfitter: str
        :param channel: the channel to fit
        :type channel: int
        :param data_filter: the filter plugin's key, or "" for no filtering
        :type data_filter: str
        :return: True if the channel was launched, False if the filter was refused or it
            could not be launched
        :rtype: bool
        """
        try:
            callable_filter = self._resolve_callable_filter(
                data_filter,
                functools.partial(self._fitter_samplerate, eventfitter, channel),
            )
        except ValueError:
            return False
        try:
            generator = self.model.call(
                "MetaEventFitter",
                eventfitter,
                "fit_events",
                channel,
                False,
                callable_filter,
                None,
            )
        except Exception as e:
            self.logger.error(
                f"Unable to set up event fitter generator {eventfitter} for channel {channel}: {repr(e)}"
            )
            self.add_text_to_display.emit(
                f"Unable to start fitting on channel {channel}: {e}",
                self.__class__.__name__,
            )
            return False
        self.model.set_generator(generator, channel, eventfitter, "MetaEventFitter")
        self.model.run_generators(eventfitter)
        return True

    @log(logger=logger)
    @Slot(str)
    def request_loader_channels(self, loader: str) -> None:
        """
        Fetch an event loader's channel list and hand it to the View.

        The direct analogue of ``RawDataController.request_reader_channels``, against
        ``MetaEventLoader`` rather than ``MetaReader``. A loader that cannot be read
        leaves the channel combobox alone rather than clearing
        it - an empty combobox reads as "this loader has no channels", which is a
        different and more alarming thing than "this loader could not be read".

        :param loader: the event loader plugin's key
        :type loader: str
        :return: None
        :rtype: None
        """
        try:
            channels = self.model.call("MetaEventLoader", loader, "get_channels")
        except Exception as e:
            self.logger.error(f"Unable to read channels from {loader}: {repr(e)}")
            self.add_text_to_display.emit(
                f"Unable to read channels from {loader}: {e}", self.__class__.__name__
            )
            return
        self.view.update_channels(channels)

    @log(logger=logger)
    @Slot(str, list)
    def write_events(self, writer: str, channels: List[int]) -> None:
        """
        Hand each channel's fitted events to a database writer and run the generators.

        The analogue of ``RawDataController.commit_events``, against
        ``MetaDatabaseWriter.write_events``. Like that one it was never an emit-then-read:
        the plugin returns a generator and the bus passed it straight into
        ``set_generator`` as an argument, so there was no attribute to park it on and no
        stale value to inherit.

        The same deliberate behaviour change applies. The View wrapped the whole loop in
        ``except (IndexError, ValueError)`` and skipped ``run_generators`` entirely if it
        fired - a guard that could not catch a plugin failure, because the bus swallowed
        those first. Now that ``call()`` raises, a channel that cannot be written is
        reported and skipped and the rest still run, rather than an arbitrary writer
        exception escaping a Qt slot.

        The selected loader plays no part: the writer writes the results of the fitter
        it was built on, whichever loader the tab shows, so a user can write one fitter's
        results while looking at another loader's events. Fitting and plotting still
        check the selection, since those read the selected loader's data.

        :param writer: the database writer plugin's key
        :type writer: str
        :param channels: the channels whose events are being written
        :type channels: List[int]
        :return: None
        :rtype: None
        """
        if not channels:
            self.add_text_to_display.emit(
                "No channel is ticked, so nothing was written", self.__class__.__name__
            )
            return
        for channel in channels:
            try:
                generator = self.model.call(
                    "MetaDatabaseWriter", writer, "write_events", channel
                )
            except Exception as e:
                self.logger.error(
                    f"Unable to set up database writer {writer} for channel {channel}: {repr(e)}"
                )
                self.add_text_to_display.emit(
                    f"Unable to write channel {channel} with {writer}: {e}",
                    self.__class__.__name__,
                )
                continue
            self.model.set_generator(generator, channel, writer, "MetaDatabaseWriter")
        self.model.run_generators(writer)
