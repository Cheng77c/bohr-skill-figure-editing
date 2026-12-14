# Reflow recipes: turning a landscape relation diagram into a portrait one

This is the part of the task that is genuinely hard. Correcting an arrow is
local; changing the page shape moves everything at once, and the usual result
is nodes touching, labels on top of lines, and arrows that now appear to
connect things they do not. The recipes below are what `genimage.py` encodes,
written out so you can apply them by hand when you override the skeleton.

## 1. Layer the graph before you move anything

A landscape mechanism diagram is almost always a left-to-right chain. A
portrait one is a top-to-bottom chain. The transformation is therefore not a
rotation — it is a re-layering.

Assign each node a layer: the length of the longest chain of arrows from any
node with no incoming arrow. Layer 0 is drawn at the top, layer 1 below it, and
so on. Two consequences, both useful:

* every arrow between adjacent layers is a short vertical leg, and all of them
  point the same way down the page, which is what makes a portrait mechanism
  figure readable at a glance;
* the only awkward arrows are the ones that skip layers or run sideways, and
  there are usually two or three of them. Handle those with §3.

Cycles (feedback loops) have no layering. Cut the back-edge: layer the acyclic
part, then place the feedback arrow as a skip-level arrow in a side gutter.
`genimage.py` does this by Kahn order and reports which layer each node got.

## 2. Width is the binding constraint, not height

Landscape → portrait roughly halves the usable width. A node box that was
comfortable at 300 px wide may not fit. In order of preference:

1. **Wrap the label onto two lines** and make the box taller. Text size stays
   legible; nothing is lost.
2. **Put two short nodes from the same layer side by side.** They are peers in
   the mechanism, so a reader expects them on one line.
3. **Make the canvas taller.** A portrait figure is allowed to be long. If the
   case names an aspect ratio this is capped — check `target_layout.aspect`
   before reaching for it.
4. **Reduce the font**, but never below `min_font_px` in
   `rules/layout_rules.yaml` (default 11 px).

Not on the list, ever: shortening a node's text, merging two nodes, or dropping
a node, a label or a relation. The task forbids it and `node_inventory` catches
it.

## 3. Route long arrows in the empty strips

With layers packed into rows, each row band is `pitch` tall and its boxes are
at most `row_h` tall and vertically centred. The strip just inside each band
boundary therefore contains no box, at all, by construction. Run every
*horizontal* leg of a long arrow along one of those strips, and every
*vertical* leg in a side gutter outside the content column, and the arrow
provably crosses no node box.

The route for an arrow from row *a* down to row *b* (non-adjacent) is five
legs: out of the bottom of the source box, along the empty strip below row *a*,
down a side gutter, along the empty strip above row *b*, into the top of the
target box. Alternate gutters left and right, and offset each successive lane
by about half a line height so two long arrows do not overlap.

This was the first bug found when testing the generator on a 14-node pathway:
the original router left the box sideways and ran straight through a sibling in
the same row. Leaving vertically first is the whole fix.

## 4. Arrow–arrow crossings are not defects

In a graph with feedback loops and shared downstream targets, some crossings
are unavoidable, and a layout that contorts itself to avoid them is worse than
one that crosses cleanly. `verify.py` counts crossings and discloses the count;
it never fails on them. What it does fail on is an arrow crossing *a text
label* or passing *through a node box*, because both make a reader mis-read the
relation. Those are fixable by routing, always.

## 5. Keep the arrowhead vocabulary constant

One visual convention per meaning, across the whole figure:

| meaning | convention |
|---|---|
| activation, promotion, 促进, 激活, 上调 | solid line, filled triangular arrowhead |
| inhibition, suppression, 抑制, 下调, 阻断 | solid line ending in a short perpendicular bar, **no** triangle |
| conversion, flow, 转化, 流向 | solid line, open arrowhead |
| binding, association, 结合, 关联 | plain line, no arrowhead, or a double arrowhead if the input says two-way |

If the original figure already had a legend, keep it and keep its wording. If it
did not, do not add one unless the case asks: a new legend is new text.

`relmap.py` treats the Chinese and English names for one meaning as equal, so
`"抑制"` in the relation list matches `"inhibition"` in your `layout.json`. A
word it does not know is compared literally rather than ignored — so an
unrecognised vocabulary gives you a reported mismatch, not a silent pass.

## 6. What to re-measure after each change

A layout edit is cheap; a generation is not. Before spending a model call,
re-run the geometry on the edited skeleton:

```
python3 "$SKILL_DIR/scripts/verify.py" \
    --relations <the case's relation list> \
    --layout <work>/layout_suggestion.json \
    --target portrait --verdict <work>/pre_check.json
```

With no `--figure`, the two pixel checks record `skipped` and the four
structural ones still run in full. That is the cheapest way to know a plan is
sound before asking a model to draw it.

## 7. A worked sizing example

A 1600×900 landscape figure with 6 nodes, reflowed to 1200×1600 portrait:

* margin = max(16, 5% of 1200) = 60 px; gutters 60 px each side;
* usable content width = 1200 − 120 − 120 = 960 px;
* body font = max(11×1.6, 1.8% of 1200) ≈ 22 px;
* longest label "Hepatic lipogenesis" ≈ 19 chars × 0.58 em ≈ 242 px + padding
  ≈ 286 px — one line, comfortable;
* layers come out as 5 rows, so pitch = (1600 − 120) / 5 = 296 px against a box
  height of ≈ 68 px: the empty strips are ~114 px deep, which is ample for
  horizontal arrow legs and edge labels.

If pitch had come out below box height + 2 lines, `genimage.py` would have said
so in `skeleton_notes` — that is the signal to lengthen the canvas, not to drop
a node.
