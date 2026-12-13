# small-tic-tac-toe: notes

*A tic-tac-toe game that two people can play against each other on the same computer, in the browser. It should show whose turn it is, say who won or that it's a draw, and let them start a new game.*

The small one of the three presentation showcases (small, medium, large), built on
2026-12-08 through the web UI, from an empty project to an approved deployment and one
maintenance change. Every agent ran on `deepseek/deepseek-v4.1-flash`. The comparison of
the three is in [presentation-showcases.md](../../docs/presentation-showcases.md).

## What was done

| Phase | Result | Model time / wall-clock | Cost |
|---|---|---|---|
| P1 Requirements | 2 rounds of questions (8 in all), one conflict review, 7 requirements | 1:01 / 3:56 | $0.008 |
| P2–P3 Design | 4 use cases, 10 classes, 4 sequence diagrams, 2 components, 6 decisions; 2 review rounds, 3 low/medium findings ignored with a reason | 6:18 / 8:17 | $0.037 |
| P4 Code | 15 files, 986 lines; the first draft had no browser page, fixed in 2 chat rounds | 2:34 / 5:36 | $0.033 |
| P5 Tests | 65 unit tests, all green on the first run; an injected bug (`some()` instead of `every()` in the draw check) made 23 of 42 fail, and the Bug Fixer fixed it | 5:57 / 12:06 | $0.040 |
| P6 Deployment | smoke test passed first time; 9 browser system tests, green after 2 rounds; Explorer: 4 of 4 use cases, 147 steps, no findings | 4:34 / 8:48 | $0.046 |
| P7 C-001 (requirement change) | a running score (X wins / O wins / draws) for as long as the page is open, prepared as a whole change by the Consistency Keeper: design, code and tests in 14.5 min, all checks green | 13:31 / 17:34 | $0.078 |

## What worked

- The whole change for C-001 went through design, code and tests in one go.
- Mutation testing showed a weak spot: 57% at first, 63% after one added test.
- Checked by hand: wins and a draw are detected, *New game* resets the board, the score
  shows 1-1-0 after two games and resets on reload (the requirement asks for no persistence).

## What failed, and why

- The first code draft had no browser page although the design says `interface: web`
  (the same in all three showcases).
- The Refinement tab's chat failed with 400 "Unknown view 'refinement'".
- DevOps added a data volume although the game keeps nothing.
- One conflict review came back empty and had to be run again.

## Manual interventions

| Phase | What the developer had to do | Why |
|---|---|---|
| P4 | 2 chat rounds with the Developer | no browser page in the first draft |
| P1 | ran the conflict review again | an empty answer |

No file was edited by hand and no proposal was discarded.

## Numbers

- Cost: $0.24, 263 model calls (see usage.md)
- Time: 39 min to an approved deployment, 56 min all in; the models took 34 min
- 7 requirements, 4 use cases, 10 classes; 65 unit tests, 9 system tests; mutation score 63%
