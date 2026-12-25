# Design

How the app looks and behaves. Read it before changing a page, and update it when a shared rule changes. The values live in
`app/static/style.css` (tokens and shared components); feature styles build on them in `app/static/<feature>.css`.

## Direction

Swiss International: a strict grid, one type family, hairline rules and one accent. Structure comes from alignment and white space.
White page, navy type, Salam's teal for what can be used or is selected. Everything starts at the left edge. The proportion is about
80% Swiss International and 20% quiet luxury: large type for the one thing a page is for, generous space around it, nothing for show.

- No gradients (except in the brand mark), decorative shadows, pills, illustrations of people or loaded fonts.
- Rules before boxes. A card is for one contained thing; lists and tables are open rows between hairlines.
- One bold element per page. In the library it is the comparison tray; everything around it stays quiet.

## Tokens

| Kind | Use |
|---|---|
| `--navy` `#1D4050` | Headings, navigation, strong rules, hovered buttons |
| `--teal-ink` `#3B7380` | Links, filled buttons, focus ring, selected state. The only teal for small text (5.3:1 on white) |
| `--teal` `#458593` | Icons, rules and bars. Not for text |
| `--tint`, `--tint-2` | Selected rows and badges; hovered rows and form areas |
| `--text`, `--muted` | Body and secondary text (10.4:1 and 5.9:1 on white) |
| `--border`, `--edge` | Hairlines between things; edge of a control (at least 3:1). A hairline is never a control's only edge |
| `--ok`, `--warn`, `--danger` and `-soft` | Status, always next to words |
| `--text-xs` to `--text-3xl` | 13, 14, 15 (body), 18, 22, 32 px and the home title. Weights 400 and 600; `tabular-nums` for figures |
| `--s1` to `--s9` | Space in multiples of 4 px |
| `--control`, `--control-sm` | 44 and 36 px high controls |

Content is at most 75rem wide and running text 65 characters. Widths that change the layout: 600 px (navigation at the bottom),
860 px (comparison labels move above their columns), 1000 px (rows of
candidates stack, the tray takes two lines), 1200 px (navigation with words at the side).

## Components

- **Page heading** `.page-head`: small label, title, one line of help, the page's main link at the right, a navy rule below.
- **Buttons** `.btn`: one filled button for each task; `.btn-secondary` for the rest, `.btn-danger` for deleting, which always asks first (`.confirm`).
- **Messages** `.flash`: say what happened and what to do next.
- **Library search** `.find`: finds people, and looks different from job match on purpose: one large open field, no card, and no words
  about matching or fit. The page and an empty result point to Job match for that. Names that contain the words come first.
- **"+" sections** `.disclosure`: what is needed only sometimes (filters; renaming and deleting a shortlist). They open under their own
  line, so the line never moves, and open by themselves only to show an error.
- **Filters in force** `.applied`: one removable item each, above the results. The filter section stays closed, so the results stay in view.
- **Count and order** `.result-bar`: directly above the list. The order applies with "Sort", never on selection, for the arrow keys.
- **Shortlist overview** `.list-rows`: name, the first three candidates, how many, created.
- **Nothing there** `.empty`: what is missing and what to do, at the left edge.
- **Candidate list** `.pick-list`: tick, candidate, facts. Skills are plain text; only tags, which people add, have an edge. In a search,
  a line quotes the resume where the row itself doesn't show the word (`.rr-excerpt`). The start of the row is the tick's target, at least 44 px; the rest of the
  row opens the profile. A selected row has a tint, a teal bar and the tick, so it never depends on colour alone.
- **Comparison tray** `.tray`: four numbered slots, one for each column of the comparison, in the same order. It says how many are
  selected and what can be done next, and has a remove button on each slot, "Deselect all" and "Compare". It stays in view and keeps its height.
  On phones the whole slot is the remove button. "×" always means from the selection; from a shortlist it is "Remove from list".
- **Comparison** `.cmp`: one column per candidate, the same facts on the same line. Skills that at least two have come first, in the
  same order everywhere, with a check or a dash; the rest below. No score, order or colour may suggest a ranking.

## Behaviour

- **Every page works without JavaScript.** Scripts only make it quicker.
- **The address holds the state** (search, filters, page, picks), so a reload, a link and going back to the library keep it. Nothing about candidates is stored in the browser.
- **Say why** when something can't be done, where it happened. Don't make a control silently do nothing.
- **Nothing jumps:** selecting or hovering doesn't move the content.
- **Keyboard:** everything reachable, order as seen, a 2 px ring on focus. After removing something, focus goes to the next one.
  Whatever stays in view while scrolling sets `scroll-padding`, so it never covers the focus.
- **Phones:** no sideways scrolling of the page from 320 px. A wide comparison scrolls inside itself.
- **Motion** answers an action, takes 140 to 220 ms, and is off with "reduce motion". It moves; text never fades in, because it is too pale to read meanwhile.

## Words

Plain verbs, sentence case, short. A button says what happens and keeps its name everywhere ("Compare", "Remove"). "Not found" means
the app couldn't read it, never that the candidate lacks it.

## Before handing over a page

Look at it at 1440, 820, 390 and 320 px with short, long and missing content; use it with the keyboard and without JavaScript; run
axe-core (WCAG 2.2 AA) and `scripts/browser_smoke.py`. Synthetic data only.
