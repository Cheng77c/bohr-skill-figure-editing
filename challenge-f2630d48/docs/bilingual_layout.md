# Long labels, bilingual labels, and the four ways they go wrong

task.md names the difficulty precisely: 把短标签换成长标签，或制作中英双语版本
时，还容易出现文字拥挤、遮挡图形或字号失衡的情况 — swapping a short label for a
long one, or building a bilingual version, tends to produce crowding, occlusion
of graphics, and unbalanced font sizes. Those are three failures, and the
fourth is the one people reach for to fix them: shortening the text.

## The forbidden fix

**Never shorten the words to make them fit.** task.md puts this in the
capability boundary: 不得为了缩短文字长度而擅自删掉科学限定语. A dropped
qualifier (`relative`, `apparent`, `per cell`, `归一化`) changes the scientific
claim. The legitimate moves, in order of preference:

1. **Break the line** at a word or clause boundary — not a hyphenation, not a
   mid-term break. `平均±标准差` never breaks at the `±`.
2. **Enlarge the box** into adjacent empty background.
3. **Move the whole label block**, keeping its leader or its proximity to the
   object it names.
4. **Reduce the font** — only down to the floor, and only together with every
   other label in the same group.

If none of the four is enough, say so in `uncertainty`. A disclosed fit problem
costs one dimension; a silently truncated scientific term costs text accuracy,
which is the dimension with the most weight behind it.

## Bilingual arrangement

Set `bilingual_arrangement` to whatever the case asks for and name it in the
prompt. Three arrangements cover every published shape:

| arrangement | `join` | reads as |
|---|---|---|
| Chinese above English | `newline` | `数据采集` / `Data acquisition` on two lines |
| one line, separated | `slash` | `数据采集 / Data acquisition` |
| English with a Chinese gloss | `paren` | `Data acquisition (数据采集)` |

Two properties are checked rather than assumed:

* **pairing** — both forms present, and attached to the *same label id*. A
  figure whose Chinese sits in one box and whose English drifted into the next
  node's box is unpaired even though both strings exist.
* **term-table conformance** — the Chinese form must be the 对照表's wording
  character for character. 特征提取 and 特征抽取 are both reasonable
  translations of "feature extraction"; only one is in the table, and the task
  forbids choosing your own.

A bilingual label is typically **1.6 to 2.2 times taller** than the single
language label it replaces. Budget that space in `bbox` *before* generating,
not after. Two stacked lines at the same glyph height as the original single
line will not fit the original box — this is the single most common cause of
the crowding the task names.

## The geometry thresholds, and why each number is what it is

All in `rules/text_rules.yaml`; change one only when a case says so, and record
the change in `change_record`.

| threshold | value | reasoning |
|---|---|---|
| `min_font_px` | 11 | below this, text in a figure reproduced at journal column width stops being readable |
| `min_font_frac_of_canvas_h` | 0.012 | the floor must scale: 11 px is fine on an 800 px figure and invisible on a 4000 px poster |
| `margin_px` | 6 | a label closer than this to the edge looks cropped even when it is not |
| `max_label_overlap_frac` | 0.02 | of the *smaller* box, which is what a reader perceives as occlusion. Not zero, because declared boxes are hand-estimated and glyph boxes carry side bearings |
| `max_keepout_overlap_frac` | 0.02 | same, against declared arrows, markers, node edges and axes |
| `max_font_ratio_within_role` | 1.6 | 字号失衡. Labels of one kind must read as one size; 1.6 is roughly where the eye starts to see two sizes |
| `max_font_ratio_overall` | 3.0 | title-to-caption. Advisory only: a large ratio is often correct |
| `max_chars_per_line_han` / `_latin` | 18 / 42 | Han glyphs are full width, so the per-line budget is about half. Soft: it only suggests a break |

The box-height test is pure arithmetic and so has no tolerance: `lines ×
font_px × 0.8` must fit inside the declared box height. A box that cannot hold
the text it declares is a planning error, caught before a single model request
is spent on it.

## Font-size balance is a group property

`role` is not decoration — it is the equivalence class for the balance test.
Put all node labels in one role, all axis labels in another. The checker then
compares the largest to the smallest *within* each role. A figure where the
node labels run 16, 16 and 9 px is reported; a figure where a 28 px title sits
above 14 px captions is not, because those are different roles.

When the test fires, the repair is always the same and the message says it:
set every label in the group to one glyph height, the largest that still fits
all of them.
