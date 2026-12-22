# Tests that tell you something

The question this file answers: *does this test fail when the behaviour it names breaks, and does
it exercise the program the way the program really runs?*

## Contents

- N3 Enter, set up and tear down through the application's own doors
- N2 Executed is not pinned, and mentioned is not covered
- N4 Prove every pin discriminates, and confirm the mutation happened
- N5 Stub a collaborator the way it really behaves
- N6 A stub standing in for a collaborator hides that the collaborator is untested
- N7 New runtime mechanisms are written test-first, against the invariant
- N8 A wait must be satisfied only by the finished state, and only by this run's
- N9 Choose the deterministic path when the net has a choice
- N10 Pick awkward fixture values
- N11 Never keep a self-generated golden across a move
- N12 Structure-reading tests should announce their own obsolescence
- N14 Assert the net is armed
- N15 Never reshape production code to keep a test passing
- N16 Pin the invariant, not the census
- N17 Clean up a process-wide resource at process scope, and arm a guard on it
- N18 An expected failure is evidence only that something failed

## N3 · Enter, set up and tear down through the application's own doors

A characterization test that names internals has to be edited by the very change it exists to
check, which is the moment it stops being evidence. Drive the net through public entry points (action
names, the API, the CLI) and assert on outcomes. Arrange state the way the app arranges it -
registering a plugin by the call that announces the registration, not by writing into a registry.
Tear down through the app's shutdown path too.

*Case:* five outcome flows driven through action names survived three steps of restructuring by
construction. A later net registered its stub directly into a registry the replacement no longer read,
so it would have failed for a setup reason mid-change. A harness that closed data plugins but not worker
threads (the app did both) aborted the interpreter *after* "8 passed" on slow CI - weeks of "flakiness".

*Also:* a stub that borrows real methods off a class the test cannot construct should name each borrowed method explicitly, so a new helper the real class starts calling fails loudly instead of being quietly absent. *Case:* sixteen tests calling an app-setup method on a logger-only stub broke when the method gained a helper; the stub now borrows the named real methods.

## N2 · Executed is not pinned, and mentioned is not covered

Separate "the body executed" (coverage) from "a test named it" (static scan) from "an assertion
depends on its output" (mutation). A method needs the last. Count `Mock` replacements separately
from real calls. For a rule, list every place its outcome lands - the message, the state in memory, the
saved file, any count of it - and pin each: a harness that runs the code behind the others executes them
without pinning them, and a test pinning how often a collaborator is asked hints that the decision has
gained an input.

*Case:* one filter method had 38 test references and every one replaced it with a mock - it sat on
every plot path with no behavioural coverage. A naive reference count scored 64 of 66 methods
covered. Separately, five Views sat at 87-91% line coverage before any characterization test
existed, and adding them moved the figure at most one point: the end-to-end suite executed the
lines and nothing asserted the values.

*Case:* (2026-11-17, E29's second case) a replay's zero-results test asserted the stop and the panel line;
its harness also ran the history recorder, but nothing read the history, and the recorder's own test
pinned the status as the only question asked. With history assertions added, five tests failed on the
unchanged code.

*Case:* (2026-10-26 to 2026-11-10) five methods that write a replayed step's values back into a panel were
built test-first, ahead of their caller, each with 7 to 11 mutations killed. No commit wired them in, and
every gate stayed green for two weeks until a manual pass found the panels unchanged. Code built ahead of
its caller is proven only in isolation: name the commit that will call it, and give that commit a test
that fails without the call.

## N4 · Prove every pin discriminates, and confirm the mutation happened

Change each constant or clause a test claims to cover and watch the test fail. Run it as a pass over
a list of (anchor, replacement, test) triples, restoring the source in a `finally`
(`scripts/mutation_probe.py`). Three refinements:

- **An equality assertion cannot see a missing type coercion.** `== [(0, True)]` passed with a
  `bool()` removed, because `1 == True`. Assert `is True` and feed a truthy non-`True` value.
- **Where a perturbation moves nothing, either the input is too clean or the code is dead weight -
  and the fork is not symmetric.** "Dead weight" is a claim about every input; a probe over one
  cannot support it. Ask what degenerate case the mechanism was written for and measure that. A
  window, clamp, fallback or guard always looks inert on the happy path.
- **A botched mutation reads exactly like a weak test.** Assert the anchor is unique, print the
  removed text, or diff before and after. A botched mutation never produces a false alarm, only
  false reassurance - which invites rewriting a good test.

*Case:* a golden "covering the windowing constants" was insensitive to two of four, because a fit is
exact on a true Gaussian over any symmetric window; a second golden over contaminated profiles fixed
it. Another asymmetric window, perturbed over unimodal noise, moved sigma 0.13 points and was deleted
as dead; over a bimodal baseline it was worth several percent. A mutation script anchored on a
string occurring twice spliced the wrong region; the test "passed" because nothing had changed.

*Also:* a system that recovers - a reset, a retry, a running estimate that decays - hides a defect whenever the input gives it time to: size the input so the defective form cannot recover, and prove it by reverting the fix. *Case:* 2026-10, a change-point detector mutated to reset late still found a 60 σ edge on 100-sample plateaus, because the inflated variance decayed before the next step arrived and the cumulative minimum put the edge back.

## N5 · Stub a collaborator the way it really behaves

A bare `Mock()` where the real collaborator has a side effect makes every downstream assertion
vacuous. Write each stub from the collaborator's **real behaviour, real signature and declared
return type** - never from the code you just wrote. Every answer in a recording stub is an assertion.

*Case:* a call moving from a tuple-packing dispatcher to a direct call kept its tuple; every unit
test passed because the model was a `Mock`, and the new test asserted the tuple shape - pinning the
bug. Only a real reader in an end-to-end test raised `missing 1 required positional argument`.
Later, a stub answered with a bare string where the collaborator returns `(str, str)`; in production
the tuple was always truthy, so two "empty query" guards could never fire.

*Also:* a synthetic input file is a stub of whatever writes the real ones. A writer built by reading the parser supplies exactly what the parser reads, so open its files with an independent reader before they serve as goldens. *Case:* 2026-10-09, a synthetic writer for a binary recording format supplied only the header fields the project's own parser read; every reader test passed, and no other reader of the format could open the files - found when the parser was being replaced by a library.

*Also:* planted-truth data handed straight to the stage under test is a stub of every stage before it.
Produce it through the stages a user's data passes through, or the stage is tested on idealised inputs.
*Case:* 2026-10, accuracy tests for event fitters. On unfiltered synthetic traces with sharp edges every
fitter landed within 0.52 sigma of the planted levels; once the generator passed the traces through the
shipped low-pass filter, one fitter found the planted levels on 2 of 24 events at the settings that had
passed on white noise. Later another fitter passed every planted band and still put an event's end after the
whole trailing edge, seen by eye in the application: the bands had fed it boundaries at the 50% points of
3-sample edges, where the real finder's were 20 samples early and 13 late.

*Also:* a stand-in answers every question alike, so the first new question a change asks of it breaks
tests that never meant to answer it. Before teaching every stand-in the answer, ask whether the question
belongs where the data already lives: a check on data a component owns goes where that component reads
it. Move it only for that reason (N15); if it belongs in the caller, give the stand-ins the real answers.
*Case:* 2026-11-19, mapping renamed plugin classes in a loaded session: a check that asked the model
whether a class name was installed broke the controller tests, whose stand-in model said no to every
name. The check belonged in the model, which already holds the installed classes and reads the session.

## N6 · A stub standing in for a collaborator hides that the collaborator is untested

When you convert callers to use a new method and stub it in their tests, the new method itself is
covered by nothing - and every gate stays green, because a method that did not exist before is on
nobody's target list. A conversion owes tests to its destination. After each conversion, list the
destination's new methods and ask what names each one.

*Case:* two new Controller methods shipped with thirty-odd re-pointed View tests stubbing them and
no test of their own. Fired five times in one refactor before it became a checklist item.

*Also:* before deleting the source copy of moved code, port the pins that exist only on it - two of twelve pins on a deleted copy had no equivalent at the destination, and deleting first would have dropped them silently. Remove any test left asserting on a mock of a method that no longer exists: a mock of nothing cannot fail.

## N7 · New runtime mechanisms are written test-first, against the invariant

Moves are covered by ratchets and characterization tests; a *new* mechanism (a push, a lifecycle hook,
a dispatch scheme, a cache) is not, because absence has no signature - a missing call at one of two
sites is not duplication, not a boundary crossing and not an uncovered target. So:

1. State the invariant in prose ("whatever a component is told exists, it can call, at the moment it
   is told").
2. Write it as a test; run it against the unmodified code and watch it fail.
3. Write the mechanism; watch it pass.
4. Cover construction *and restore* orderings, not just the happy one.
5. For a missing-call failure mode, consider a structural test asserting the relationship between
   call sites.

Any regression the suite missed gets a test as soon as it is positively diagnosed - the fix alone is
not the deliverable.

*Case:* the first new mechanism of the refactor pushed both names and instances at one site and only
names at another; a user found it under session restore. The first test written asserted both pushes
happened - and passed on the broken code, because the counts were right and only the order was wrong.

## N8 · A wait must be satisfied only by the finished state, and only by this run's

Write a wait predicate against the completed state and scope it to the artefact this run created.
Knowing the rule does not prevent the mistake - review every predicate.

*Case:* three wrong predicates in one branch - "no workers" was true before the first worker was
registered; "any CSV with rows in this folder" was satisfied by a previous run's export; "row count >
0" passed alone and failed the full suite because rows land incrementally on a worker thread. The last
was written in a file whose own docstring cited the decision documenting exactly that failure.

## N9 · Choose the deterministic path when the net has a choice

A net that can go flaky for reasons unrelated to the change stops being believed, and a net nobody
believes still costs review time. Seed or remove randomness before capturing goldens, preferring
algorithms that need no seed, and use a local RNG rather than the global one.

## N10 · Pick awkward fixture values

Where a fixture value flows into generated code, a path, an identifier or a query, choose the
awkward one: a space, a hyphen, non-ASCII, a reserved word. A well-behaved value makes the suite agree
with itself about a world that does not exist.

*Case:* 47 generator tests passed generating into `user_plugins`; the real folder is `User Plugins`,
and the first real use produced a `SyntaxError` in a generated import.

*Also:* a test of which input goes where needs inputs that differ. *Case:* 2026-10, a patch release's export test let a mutation that swapped channels survive: both fixture channels came from the generator's default seed, so channel 1's event *k* held exactly channel 0's samples. Each population now gets its own seed, and the pin was proved by mutating the pairing (N4).

*Also:* where a result depends on pairing or order, write the fixture out of order. Rows inserted in key
order make an unordered query look ordered. *Case:* 2026-10-08, the same export paired three unordered
queries by position. That is right wherever insertion order equals index order, which was every
single-channel fixture, so the defect shipped in every release from the one that introduced it; on a
database whose channels were not written in channel order, 10 of 10 exported trace files held another
event's samples.

## N11 · Never keep a self-generated golden across a move

Regression fixtures write a fresh golden when none exists at the (new) path. Accepting it turns the
test into a tautology. Let it generate, diff the generated file against the pre-move golden, and only
then move the original into place.

## N12 · Structure-reading tests should announce their own obsolescence

A test that extracts code by AST or reads source text should *raise* with a message naming what
happened when its target disappears, rather than fail on a bare mismatch or pass over an empty set. Its
docstring should say which future change is allowed to break it. When it breaks, rewrite the whole
test class against the new structure: after a conversion, the tests that *still pass* are the dangerous
ones, because they may now assert something trivially true ("no bus call happened" once the method makes
none).

*Also:* when production code works around a defect in a dependency, pin the defect itself in a test, so an upstream release that fixes it fails that test and announces that the workaround can go. *Case:* a guard against a Qt binding that instantiates abstract subclasses kept a test asserting the binding still does so.

## N14 · Assert the net is armed

A net can be disarmed by a missing dependency, and that reads as a pass: a handful of fixture-not-found
errors beside thousands of passes looks like an environment nit, not like the entire numeric net not
running. Add a test that fails loudly and names the cause when the net's dependencies are absent. Treat
any dependency whose absence silently removes coverage as a gate in its own right.

*Also:* when a test guards a file the repository ships (a version string, a generated page), assert on the checked-in file as well as on a temporary fixture. A test that only ever reads the fixture passes while the tracked file drifts. *Case:* a version-agreement check gained a test reading the committed files, beside seven that used fixtures.

## N15 · Never reshape production code to keep a test passing

When a correct change breaks tests, edit the tests. Never introduce a variable, guard, ordering or code
path whose only justification is that a test pre-sets some state; tests then pass without exercising the
contract. Test ownership does not change this - editing an existing test to keep it relevant is expected,
and strictly better than weakening the code or the test's meaning.

*Case:* clearing a result attribute before an emit broke twelve tests that pre-assigned the attribute
under a bare mock. Reworking production code to keep them green was rejected; the right fix gave each
mock a side effect setting the attribute as the real dispatcher does.

## N16 · Pin the invariant, not the census

A test that asserts a property of every current member of a set - "all five panels lack a docstring",
"each of the eight families has a page" - pins a count and a snapshot, dressed as a rule. The first new
member breaks it although nothing the test protects has changed, and the fix is then argued from the
test's wording rather than its purpose. Assert the invariant the test's name states over whatever members
exist; where a special case must stay exercised, assert that at least one member still has it.

*Case:* 2026-11-11, a documentation test named "the panels are documented despite having no docstring"
also asserted that every panel had no docstring. A new panel, written with one, failed it. The rewritten
test asserts that every panel has its page, with or without a docstring, and that at least one panel
without one remains; it was shown to fail when a panel's page was removed.

## N17 · Clean up a process-wide resource at process scope, and arm a guard on it

A test that touches something shared by the whole process - a GUI application's windows, a global
event filter or hook, a registry, a thread pool, the heap itself - leaves its leftovers to every test
that runs after it, and the cost lands far from the cause: as setup or teardown time in unrelated
files, or as a crash in whichever test next spins the event loop. Four rules follow.

- **Put the cleanup at the scope of the resource.** A process-wide resource gets a root-level, autouse
  teardown, not a fix in the directory where the symptom first showed. A directory-level fix protects
  only the tests that existed there; the next harness, written elsewhere, leaks again.
- **Count, don't trust the call.** Closing or hiding is not destroying, and a scheduled deletion is not
  a deletion until its event is delivered. Verify cleanup by a count taken after it (live windows, live
  objects), never by the call you made.
- **Arm a guard on the count** (N14): a check that fails when the count after cleanup is not back to
  where it started, so a new helper or directory that leaks fails at once instead of slowing the suite
  for months.
- **Read cost that is not local as a leak elsewhere.** A file much slower in the full run than alone, or
  time concentrated in setup and teardown rather than in the test body, is a symptom of what ran before
  it. Compare each slow file's full-run time with its time alone before explaining it by its own work.
  Two amplifiers turn a small leak into minutes: an explicit full garbage collection, whose cost scales
  with everything still alive, and production code that registers each instance with a global object
  (an application-wide event filter, a global signal), so every later event pays once per leaked
  instance.

When adding tests, apply it as a check: does a new helper or directory build anything process-wide, is
it covered by a root-level cleanup, and is the count back to zero after its teardown? Run the new file
both alone and in its full-run position, and compare.

*Case:* the same leak cost a GUI test suite twice. In August 2026 closed-but-undestroyed widgets took
view-test teardown from 0.09 s to 9-13 s per test; the fix went into that directory's fixtures only. In
November an integration harness written elsewhere leaked about 9,300 windows. Each leaked line edit was
an application-wide event filter, so building one controller took 52 ms with none alive and 11.6 s with
1,000, and a full collection 2.5 s against 0.1 s alone. The worst symptom, a 127 s teardown, sat in the
victim file. One root-level teardown destroying every top-level window took the suite from 1,650 s to
493 s with no assertion changed.

## N18 · An expected failure is evidence only that something failed

A test marked as expected to fail, or seen red before a fix, is satisfied by any exception - a misspelt
method, a fixture that cannot build, an import error - and then reads as the defect it names. Pin the
reason: declare the exception the defect raises (an assertion error, for a wrong value), or run the module
once with the expected-failure marks disabled and read why each test fails. N7's "seen red" needs the same
reading.

*Case:* during the 3.0 release, two strict expected-failure pins written to hold known defects sat red for
test errors - one called a method that did not exist, the other used a fixture that could not build its
loader - and were read as the defects.

*Also:* a test that asserts a refusal is satisfied by any refusal, so match the message or the type that
names this one. *Case:* 2026-10-08, a test expecting the application's own guidance for an ambiguous
filter passed on the database's "ambiguous column" error instead; mutation testing showed it, and the test
was tightened.
