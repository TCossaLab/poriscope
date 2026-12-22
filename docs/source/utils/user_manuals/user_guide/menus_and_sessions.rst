.. _menus_and_sessions:

Menus and Session Management
============================

Poriscope offers built-in session management through the **File** menu. You can save your progress, restore previous work, or reload a saved configuration using `.json` session files.

.. image:: /_static/images/menus/file_menu_save.png
   :alt: File Menu Options
   :align: center

Session Options Overview
------------------------

- **Restore Session**  
  Reloads the most recently autosaved session.

- **Load Session**  
  Opens a previously saved session JSON file and restores its state: the plugins first, then
  the analysis tabs. A file that is not a saved session - a plot configuration, for instance,
  which the message names - or one saved by a later version in a format this one cannot read
  is refused with a message saying why, and the current workspace is left as it was.
  **Load Session** never rewrites the file you picked. A session saved by a later 3.x release
  opens: what this release does not know is named on the message panel rather than refused -
  an analysis tab it does not have, a value a recorded step no longer takes. A plugin setting
  of a kind it cannot edit is shown greyed out in that plugin's settings dialog and kept as it
  was, and one the later release marked optional may be left empty there.

- **Save Session**
  Stores the current state — the readers, filters, finders, fitters, loaders and writers with
  their settings, each analysis tab's filters, and each tab's recorded actions — into a `.json`
  file. The results themselves are not saved; the actions are what rebuilds them.

Each tab's **recorded actions** are kept in the session file: the plots and runs a restored
session needs to show what you had, without the ones a later run or plot replaced. A run that
is cancelled, fails or finds nothing (a Find with no events, a Fit with no good fits), and a
plot that is refused, is not recorded. The
autosave is written whenever a tab's actions change, as well as whenever a plugin changes.
After **Load Session** or **Restore Session**, each tab holds the actions it was saved with,
the tab you last worked in is showing, and the **Replay the session** dialog (below) offers to
replay them. Until you replay or work in a tab, the autosave
keeps those actions for it, so a Restore after a crash still offers them; once you do, the
autosave holds what that tab actually ran. A session whose tabs have no saved actions - one
saved before Poriscope 3.0 - says so when it loads.

Deleting a plugin removes the recorded actions that use it. Renaming one without changing its
settings keeps them, under the new name. Editing a setting removes them, together with those
of the plugins built on it, and the message panel says so: they would no longer replay as they
first ran. A plugin cannot be given the name of an analysis tab, such as
``MetadataController``; an error says so.

For which sessions open in Poriscope 2.0 and 3.0, and what happens to a 2.0 autosave, see
:ref:`upgrading_from_2_0`.

- **Reset Session**
  Closes every open analysis tab and removes every configured plugin, returning the workspace to the same clean state as a fresh launch — without restarting Poriscope. Your saved session files are left untouched, so **Restore Session** still brings the workspace back, as long as it is the next thing you do; opening a tab or adding a plugin afterward replaces what Restore would have loaded.

.. image:: /_static/images/jsonFile.png
   :alt: Saving Session as JSON
   :align: center

.. note::

   If the original file paths referenced in the session JSON are no longer valid (e.g., files were moved, renamed, or deleted), the session may not load correctly.

Settings Access
---------------

From the same **File** menu, you can also access:

- **Settings** – Configure general preferences, logging behavior, plugin folders, and more. 

.. seealso::
   For instructions on configuring user preferences and data/plugin directories, refer to :ref:`settings`.

Data Menu
---------

.. image:: /_static/images/menus/data_menu.png
   :alt: Data Menu
   :align: center


The *Data* menu provides quick access to the same loaders as the "+" buttons in the control panels:

- Load Timeseries
- Load Events
- Load Event Database
- Load Conditioning Experiment
- Load Writer
- Load Database Writer

Analysis Menu
-------------

.. image:: /_static/images/menus/analysis_menu.png
   :alt: Analysis Menu
   :align: center

The *Analysis* menu allows you to:

- Add filters, event finders, fitters, and new analysis tabs
- **Abort Analysis**: forcibly stops any active processes (identified by active progress bars)
  in every open analysis tab, and stops a tab's replay. Each tab confirms what it stopped in
  the message panel on the right-hand side of the main window, and says so there if it had
  nothing running.

.. _restore_dialog:

Replay the session
------------------

When a session you load or restore has tabs with saved actions, a dialog lists them, each
ticked. **Replay** replays the ticked tabs at once; you can switch between tabs while they run,
and each tab's messages appear together when it is done. **Not now**, or closing the dialog,
replays none. A tab you leave out keeps its saved actions, and **Replay Actions** (below)
replays it later. Replaying runs the finders, fitters and plots again; nothing is committed,
exported or saved to a file or database. Each tab's panel then shows the values its replayed
steps used, so your next click starts from them.

The tab showing after the load is the one you last worked in when the session was saved. A
replay does not change that: a session saved after a replay still opens on the tab you last
worked in.

.. _replay_actions:

Replay Actions
--------------

The **Replay Actions** button sits under the message panel. After **Load Session** or
**Restore Session** it replays the showing tab's saved actions, if the dialog above did not;
once they have all replayed it is disabled for that tab, until **Go back** or another load. A replay
restores what the actions produced, as quickly as it can: **Find Events** and **Fit Events** on
several channels start together, as one click on several channels starts them, and a plot drawn
from a channel's events waits only for that channel. The other steps keep their order, and when
the replay ends the panel and the tab's history read as they did when the actions were saved.
Metadata's **Load Plot Configuration** replays the same way. While a tab replays, its messages
are held back and shown together when it ends, so they do not mix with other tabs' messages. A
Find or Fit counts as replayed only if its run finishes with results. A step whose filter could
not be loaded - one the session's load reported as not restored, say - is not replayed without
it: it fails, and the message panel names the filter.

If a step fails, a dialog names it and asks the question below at once, while the runs already
going carry on; nothing new starts until you answer, and each later failure asks again. It is
the only dialog a replay opens: an error the step logs - a finder's or fitter's, say - goes to the log file and is
shown in this dialog under "What the step reported", not in a dialog of its own, and what the
step reports is on the message panel.

- **Go back**: the runs still going are stopped, then the tab is cleared and redrawn as it was
  before the replay.
- **Keep**: what was replayed stays, and the runs still going finish. **Replay Actions** is then
  enabled for that tab, and replays only the steps that did not finish, once you have fixed the
  cause.

The autosave holds only what a tab actually ran, so after **Keep** or **Go back** on a session's
actions the message panel says which steps it does not have: **Replay Actions** still replays
them while Poriscope stays open, and after a restart loading the session file again brings them
back.

A replay stopped by **Abort Analysis** or a tab's **❌ ALL** button also continues from where it
stopped. The button follows the page showing, and is disabled for a tab with nothing to continue.

Help Menu
---------

.. image:: /_static/images/menus/help_menu.png
   :alt: Help Menu
   :align: center

The *Help* menu has **Help**, which opens the Help Centre - links to the tutorial series, the documentation, issue reporting, the paper and how to cite Poriscope - and **Tutorial**, which opens the guided walkthrough.

