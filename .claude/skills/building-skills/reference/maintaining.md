# Maintaining, installing and evaluating skills

The question this file answers: *a skill exists - how do you change it without losing a lesson, and how
do you know the copy you changed is the one that loads?*

## Contents

- Adding a lesson
- Using skill-creator
- S13 A skill is installed only once you have seen it load
- S14 One editable source per skill; copies drift
- S15 Restructuring a skill strands its tooling
- S16 Move lessons verbatim, keep their IDs, and check by script
- S17 Judge a long-horizon skill by the next real piece of work
- S18 Keep a skill uploadable if it will ever leave the machine
- S21 A rule that several skills share has one home; each skill carries a pointer and its own cases
- S22 A standing rule's number is an address too
- S23 A tool's limit is a claim: test it in the build in use

## Adding a lesson

1. Grep every sibling skill's `lesson-index.md` for the symptom. If a lesson already covers it, add the
   new case under the existing lesson (a second `*Case:*`) or sharpen its rule; do not add a near-duplicate.
2. Pick the reference file for the activity the lesson is used in, not the one it was learned in.
3. Take the next free ID in that file's series, checking every sibling skill's index (S16).
4. Write it in the lesson shape ([anatomy.md](anatomy.md)), add it to the file's Contents and to
   `lesson-index.md`.
5. If a symptom would tell the reader to look for it, add a red-flag row to `SKILL.md`. If it changes the
   procedure or must hold throughout, cite it there. If it adds a stage, update the description (S8).
6. Run `scripts/check_skill.py` on the skill, then report the ID and file to the user.

## Using skill-creator

Anthropic ships `skill-creator` (on claude.ai as `anthropic-skills:skill-creator`; in Claude Code as the
`skill-creator@claude-plugins-official` plugin). It measures skills; it does not decide where a lesson
belongs or keep a catalogue of them. Load it for these, and keep this skill for the rest:

| Need | Use | Notes |
|---|---|---|
| Does the skill improve outputs that can be checked in one turn? | `skill-creator` test cases, with-skill vs. baseline runs, grader, benchmark, review viewer | Right for transforms, fixed workflows, generators; wrong as the main judge of a long-horizon method skill (S17) |
| Does the description trigger on the right requests and not the near-misses? | `skill-creator` description optimization (`scripts/run_loop.py`) | Needs `claude -p`, so Claude Code only; run it after the body is settled; keep the result within 1,024 characters and naming every stage (S8, S18) |
| Is version B of a skill better than version A on one narrow question? | `skill-creator` blind comparison (`agents/comparator.md`) | A narrow comparison is how the "keep each level reviewable" lesson was found (S17) |
| Will it pass an upload? | `skill-creator` `scripts/quick_validate.py`; `scripts/package_skill.py` builds a `.skill` file | Complements `check_skill.py`, which checks install depth, synced copies and the lesson index |
| Should this be a skill at all, and where does each lesson go? | This skill | Recognising, the placement table, proposals |
| Lesson shape, IDs, index, red flags, provenance, splits, copies | This skill | The house shape and its maintenance |

Two conventions differ. `skill-creator` writes test cases into an `evals/` folder inside the skill and runs
into a `<name>-workspace/` folder beside it: put that workspace outside the skills root, or it is one more
folder there with no `SKILL.md`. Its writing advice - explain the why instead of capital-letter MUSTs, keep
the prompt lean, bundle a script that every test run rewrote - agrees with this skill's and is worth
applying when drafting.

## S13 · A skill is installed only once you have seen it load

Claude Code discovers a skill only at `<skills-root>/<name>/SKILL.md`. One folder too deep, a missing or
unparseable frontmatter block (the `---` must be the file's first line), or a refused name, and the skill
silently does not load - while every check on its content still passes. After writing or moving one,
confirm it in the session's skill listing (or `/skills`) under its bare name, and run
`check_skill.py --root` on the root. Edits inside a watched skills directory reload live; a new top-level
skills directory needs `/reload-skills`, and a rename outside a watched directory needs a restart.

*Case:* since 2026-10-06 the personal `refactoring-codebases` has lived at
`~/.claude/skills/refactoring-codebases/refactoring-codebases/SKILL.md`. It never loaded. Sessions got
only `anthropic-skills:refactoring-codebases`, the older claude.ai-synced copy, which differs in seven
files from the one being maintained. The nesting also broke all fourteen of its relative links into
`planning-and-executing-changes`; copied to the right depth, it checked clean. Found on 2026-10-24 by
comparing the listing against the folders.

## S14 · One editable source per skill; copies drift

A skill can exist as a personal folder, a project folder, a claude.ai upload synced back into
`~/.claude/skills/synced/`, and a zip. Only one is the source; the rest are regenerated from it and never
edited. When two copies are both listed, the session may load either. After changing the source,
re-publish every copy that is meant to exist, or delete it. Never name a folder `synced`: Claude Code owns
that one.

*Case:* on 2026-10-24 the synced `planning-and-executing-changes` lacked `reference/discovery.md` and
differed from the personal source in fourteen files, and both were in the listing - the personal one bare,
the synced one as `anthropic-skills:planning-and-executing-changes`, with the older description that
does not trigger on design discussion.

## S15 · Restructuring a skill strands its tooling

A skill's README, build scripts, published guide pages and sibling skills all carry its file names,
lesson counts and layout. A split, merge or rename leaves them describing the old shape, and nothing
fails. Grep for the old names and counts after a restructure and update or retire each hit in the same
piece of work; if one cannot be updated now, say so in the README.

*Case:* after the 2026-09-24 split, the refactoring skill's lesson-index builder still expected all seven
reference files to hold lessons (it would have dropped the general section on its next run) and its
published field-manual page still described the pre-split skill. Both sat recorded as "behind" for a
month; on 2026-10-24 they were retired, and the index is now kept by hand and checked by `check_skill.py`.

## S16 · Move lessons verbatim, keep their IDs, and check by script

When lessons move between files or skills, move the text unchanged and keep each ID, so every citation
elsewhere still resolves; re-point only the cross-references the move itself broke. Then compare every
moved lesson body against the pre-move copy with a script - a by-eye check of eighty lessons misses the
one that lost a paragraph. IDs are unique across sibling skills, so a citation never needs a skill name.

*Case:* the split moved 84 lessons verbatim with their IDs; five cross-references were re-pointed at the
refactoring skill's templates and scripts, and a script compared every lesson body against the pre-split
copy. The planning skill's README records that this was done and how.

*Case:* on 2026-11-25 thirteen `SKILL.md` files were restructured by one script from a spec per skill: the
script moved the text, and only the short line that stands for each rule was written by hand. Two checks
followed each run: every clause of the old file looked for, in substance, in the new files and in the shared
home; and every ID, quotation, and figure in a rule's line looked for in the rule it stands for. A check that
paired quotation marks, good after a deletion, filled with false hits once the text had been re-wrapped. One
skill was done first as a pilot and shown before the rest; two of the next four runs met a rule whose number
and lead sat on two lines, which the script could not split, and both integrators stopped and reported it
instead of editing by hand. Expect the tool to need a fix on its second skill, and tell every integrator to
stop when it does.

## S17 · Judge a long-horizon skill by the next real piece of work

Single-prompt evals measure one answer to one message. A method skill used across hundreds of steps over
weeks changes outcomes by small per-step margins that compound, which no single answer shows. Use
`skill-creator`'s evals (or `claude plugin eval` for a plugin skill) where the output is checkable in one
turn - a file transform, a fixed workflow - and its description optimization for a trigger rate. For a
long-horizon skill, judge a change by how the next real piece of work goes; `skill-creator`'s blind
comparison can still answer one narrow question, such as which of two versions writes the more
reviewable plan. Run each eval in a fresh session: context left over from writing the skill hides its gaps.

*Case:* evals for the refactoring skill were tried and dropped on 2026-09-24 for this reason. A narrower
comparison was still useful: a plan written with the skill was judged stronger but criticised for density
against a plain plan about 60% of its length, which produced the lesson "keep each level reviewable".

## S18 · Keep a skill uploadable if it will ever leave the machine

Claude Code accepts descriptions up to 1,536 characters and frontmatter keys the Agent Skills spec does
not; a claude.ai or API upload rejects a description over 1,024 characters or any non-spec key. If the
skill will be uploaded or shared, keep it inside the spec, and check before uploading rather than after.

*Case:* on 2026-10-24 the personal `planning-and-executing-changes` description was 1,165 characters,
over the upload limit, so the newer copy could not replace the synced one (924 characters) without
trimming first. It was cut to 972 the same day by shortening only the "what it does" half; the
"Use whenever" triggers were kept word for word (S8).

## S21 · A rule that several skills share has one home; each skill carries a pointer and its own cases

A rule that applies to every skill of a family is written once, as an entry with an ID, in a file of the
skill the family is always loaded with. Each skill carries one line under its own rule number: the rule's
name, the pointer, and only what is that skill's own. A new rule of that kind is added to the home and a
pointer line appended to each skill; a script that appends rules should refuse a rule's full text. When a
family is built from a template, the shared file is written before the first skill, so the template has
nothing to paste. This is S14 for a rule, where S14 is for a skill: one editable source, and no copies.

Before a copy becomes a pointer, compare it with the home clause by clause. What the copy has and the home
lacks is the skill's own case (it stays), wording the home's sources support (it goes into the home), or a
difference of meaning (it goes to the person who gave the rule, with both wordings). Measure repetition by
runs of words, section by section; identical lines find the pasted copies and miss the reworded ones. A
section whose wording is not shared stays in each skill however alike the headings are.

*Case:* on 2026-11-25 a ruling given two days earlier stood in three wordings across thirteen sibling
skills and their parent, and an older rule in eight. By identical lines 13 percent of the thirteen
`SKILL.md` files was shared; by runs of words about a fifth, nearly all of it in the standing rules, while
none of the thirteen stances shared a passage. One file of twenty-eight entries in the parent replaced the
copies, and the passages one skill shared with another fell from 109 to 13. The clause-by-clause comparison
found general wording missing from the home in ten of its entries and one difference that went to the
author.

## S22 · A standing rule's number is an address too

S16 keeps a lesson's ID fixed because other files cite it. The same holds for a standing rule's number
wherever reference files say "standing rule 12". A restructure keeps every number: a rule that moves leaves
a line under its number, a withdrawn rule leaves its number marked withdrawn, and a new rule is added at the
end. The same rule has a different number in each skill, so a pointer to another skill's rule names that
skill beside the number, and a new pointer cites a lesson or entry ID where one exists, because an ID is
the same everywhere. Check pointers by script, and test the check on real text before trusting it.

*Case:* on 2026-11-25 the skills of one repository held 434 pointers of the form "standing rule N", and one
rule was number 15 in the parent, 23, 25, and 22 in three siblings, and 14 in a method skill. The
restructure of thirteen skills kept every number and broke none. The first version of the pointer check
read the year of a date as a rule number ("standing rule 16, 2026-11-10") and credited a pointer to a skill
named earlier in the same sentence; both faults showed only on the second skill it was run on.

## S23 · A tool's limit is a claim: test it in the build in use

What reaches the model from a skill is decided by limits that report nothing when they bite: the listing's
budget (S20), the 5,000 tokens that return after a compaction (S10), the longest line a search will print,
and the most one read returns. State such a limit only with its mark (tested in this build, documented with
the page and the date, or recalled), and test a recalled one before a plan is built on it. Then shape the
skill for the limits that are real: headings, Contents rows, and index rows short enough for search to
print, since they are what a reader searches for; and a brief that tells any reader to read a long file in
pages, to its end, and to say where it stopped.

*Case:* on 2026-11-25 a first answer about why a set of skills might be losing information named a cut at
2,000 characters in file reads, recalled from an earlier build, and called the `SKILL.md` bodies "not a
problem". Tested that day: a line of 4,635 characters was read whole; search printed "[Omitted long
matching line]" for every line over about 500 characters (1,705 lines, none of them an entry heading, but
nineteen index rows in two skills, one of 2,061 characters); a read of a 101 kB file stopped at line 515 of
909 and said so; and the largest `SKILL.md`, about 19,500 tokens, loaded whole. The real loss was the one
the first answer had waved through: the compaction window of S10.
