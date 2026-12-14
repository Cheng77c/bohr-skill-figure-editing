# Why the comparison is NFC, and nothing else

The single most consequential decision in this package is which Unicode
normalisation the text comparison runs on. Get it wrong and the checker either
hides real errors or flags correct text. Both were measured before choosing.

## The rule

> `nfc(a) == nfc(b)`, where `nfc` is `unicodedata.normalize("NFC", ...)`.
> NFKC is never applied. Casefolding is never applied to a graded comparison.

## What NFKC would destroy

Every pair below is two *different* characters that NFKC merges. Each one is a
real error a figure can contain, and each is graded under "文字、数字和符号是否
准确". Measured on this machine with CPython's `unicodedata`:

| pair | NFC | NFKC |
|---|---|---|
| MICRO SIGN U+00B5 vs GREEK SMALL LETTER MU U+03BC | distinct | merged |
| MASCULINE ORDINAL U+00BA vs DEGREE SIGN U+00B0 | distinct | U+00BA becomes `o` |
| DEGREE CELSIUS U+2103 vs `°C` (U+00B0 U+0043) | distinct | merged |
| FULLWIDTH forms (`：`, `，`, `Ｂ`) vs ASCII | distinct | merged |
| NO-BREAK SPACE U+00A0, THIN SPACE U+2009 vs U+0020 | distinct | merged |
| superscript digits (`²`) vs `2` | distinct | merged |

A `µm` that should be `μm`, a `37 ºC` that should be `37 °C`, a full-width
colon in an English label: under NFKC all three compare equal to the correct
text and the figure ships with the wrong glyph. Under NFC all three are
reported, with the index and both codepoints.

## What NFC itself folds — disclosed, not hidden

NFC is not identity. Two canonical singletons relevant to scientific figures
are folded, and this package names them in `normalisation_applied` in every
report it writes:

| folded | to | why it is correct to fold |
|---|---|---|
| OHM SIGN U+2126 | GREEK CAPITAL OMEGA U+03A9 | canonically equivalent in Unicode; identical glyph in every font; Unicode deprecates U+2126 |
| ANGSTROM SIGN U+212B | LATIN CAPITAL A WITH RING U+00C5 | same |

Precomposed and decomposed accents (`é` as one char or `e` + U+0301) are also
unified, which is what NFC is for.

If a case ever grades U+2126 against U+03A9 as a difference, this package will
not catch it. That is the one known blind spot of the chosen normalisation and
it is written into the deliverable rather than left for a reviewer to find.

## The confusable fold, and what it is NOT for

`fold_confusables` maps look-alikes to one representative — `µ`→`μ`,
`º`→`°`, `℃`→`°c`, `x`/`*`→`×`, every dash→`−`, every exotic space→` `,
full-width punctuation→ASCII — after casefolding.

It is used for **exactly one purpose**: once `nfc(a) != nfc(b)` has already
established a mismatch, the fold tells us whether the two strings differ *only*
by confusables, so the repair message can name the pair precisely:

```
Label L4 component 0: you wrote 'Scale 5 μm, 37 °C' but the case material at
task.md offset 203 says 'Scale 5 µm, 37 °C'. The strings differ at character
index 8: you have 'μ' U+03BC GREEK SMALL LETTER MU, the material has
'µ' U+00B5 MICRO SIGN. Render the material's character, not the look-alike.
```

It never makes two different strings compare equal for grading. The fold is a
true canonicalisation — no value in the map is itself a key — which is
asserted, because an earlier version mapped `-`→`−` *and* `−`→`-` and
therefore reported two identical-looking minus signs as unrelated.

Greek and Cyrillic homoglyphs are deliberately **absent** from the fold. A
Cyrillic `С` standing in for a Latin `C` is already reported perfectly by the
plain codepoint comparison — `describe_char` prints
`'С' U+0421 CYRILLIC CAPITAL LETTER ES` — and folding letters into each other
would risk declaring two genuinely different scientific symbols similar.

## Provenance: the check that makes accuracy decidable

Comparing the figure's text to itself proves nothing. So every fragment in the
plan must occur **verbatim, after NFC, inside a file the case supplied** —
`task.md`, the 中英对照表, the font rules. The checker records the file and the
byte offset of the match in `labels_check.json` and in `result.json`'s
`change_record`.

Three outcomes:

1. **found verbatim** → pass, with file and offset on record.
2. **found only under the confusable fold** → must-fix, with the exact
   codepoint pair, the source offset, and both strings. This is the trap: the
   model read the right word and typed the wrong character.
3. **not found at all** → must-fix. The text was invented, translated or
   abbreviated. The message lists the files that were searched.

JSON material is searched both as raw bytes and as its flattened string
leaves, so a term table whose Chinese is written as `\uXXXX` escapes is still
matched against literal characters.
