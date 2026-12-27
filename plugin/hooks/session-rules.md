<!-- @req+ REQ-90700416@AGFmCuLqPUC4 rqniex -->
# Working a reqctl corpus

The corpus under `requirements/` is read and written only through `reqctl`. Never
edit an item or the baseline by hand, never read one except through `reqctl`, and
never reach one with `sed`, a redirect or a script.

`reqctl --help` lists what reqctl can do, `reqctl list` names what the corpus
holds, and `reqctl export` prints it.

Every change to what the product does cites a governing approved requirement. If
none exists, stop and ask the owner to create one.

Before implementing, run `reqctl context UID` for every requirement in scope and
read all it prints. Never implement from an ID alone, and never implement a
draft.

Cite the code that satisfies a requirement with
`reqctl tag PATH --from N --to M --req UID`, over the smallest region whose
behaviour satisfies it. Never compose or paste a citation. Once the code is read
against the statement that now stands, re-pin a stale citation with
`reqctl repin ID`; remove one that no longer governs with `reqctl untag ID`.
Cover the code that satisfies a clause and every line that code names directly
that no citation digest takes in. A Python citation's digest takes in each
function, class and constant of the code base its lines name, a JavaScript
citation's each function and const, let or var binding declared at the top level
of the same file, and a TypeScript citation's those and each enum declared there,
so what a digest takes in gets no citation of its own; JavaScript or TypeScript
in another file, and code in any other language, that the lines name directly is
cited too. Code named only through other code is cited to the item that states
what it does; where no item states it, ask the owner for one. A region that
moved is untagged and cited again. A statement citation is the only form `reqctl trace` accepts.

Verify code by reading it against the statement it cites: `reqctl compare` names
the cited regions a change touches.
<!-- @req+ REQ-45866176@QGXKcQE3h3fn pskgec -->
Run `reqctl trace --base origin/HEAD`, whose base is origin's default branch,
until it reports no problem.
<!-- @req- pskgec -->

Drafting a requirement, marking one approved and cutting a baseline are
proposals. Approval is the merge, and only the owner merges. A pull request that
changes the corpus changes nothing else.
It lands with the code still pinned to the statements it superseded, so `main`
goes red on traceability. The pull request that re-pins is the next work, ahead
of anything else; `implement` states how.

<!-- @req+ REQ-73311139@OZSKC3hLEygD 62t6no -->
Each pull request you open holds one change: work on one issue, and on no other.
Two issues that cannot be stated apart are made one issue before work on them
starts, and one pull request re-pins every statement citation that a merged
corpus pull request left stale.
<!-- @req- 62t6no -->

<!-- @req> REQ-32653333@Uh6Ip0Mc5TFB foxhb3 -->
<!-- @req> pull_request_body_limit@GepvH-liWRjd djxfr6 -->
The body of each pull request you open holds no more than 500 words in all.

Commit the corpus, then run `reqctl baseline --generate`, then commit the
baseline. A baseline holding an unresolved merge is regenerated with
`reqctl baseline --generate`, never merged by hand. Run `reqctl validate` and
`reqctl baseline --check` before pushing a corpus change.
<!-- @req- rqniex -->
