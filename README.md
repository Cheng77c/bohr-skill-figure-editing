# Bohrium Skill packages — scientific figure editing

Three reusable Skill packages for the Bohrium December Skill challenges. Each
directory is one submitted package, complete and self-contained.

| Directory | Challenge | What the Skill does |
|---|---|---|
| `challenge-f2630d48/` | 文字修正与中英双语排版 | Fixes figure label text against a supplied correct-text or bilingual table, then checks text accuracy, language conformance, label geometry and non-target invariance. |
| `challenge-1233bebf/` | 关系图箭头校正与版面重排 | Corrects arrow connections and direction, re-flows a landscape relationship diagram to portrait, and verifies the edge set, node inventory and legibility. |
| `challenge-0000dcf9/` | 局部修改与连续版本保护 | Applies a local edit to one region while proving every pixel outside it is unchanged, across successive versions. |

## Design position

All three guide an AI to call an image-generation model for the figure work, as
each task specifies. The deterministic scripts do not draw the figure: they
verify the invariants and emit precise repair instructions back to the model.
Substituting a deterministic crop-and-paste would satisfy the measured proxies
while sidestepping the stated method, so it is not done here.

Each package reports what it could not measure rather than reporting it as
verified. A check that fires on a correct figure is treated as worse than a
missing check.

## Licence

MIT, see LICENSE.
