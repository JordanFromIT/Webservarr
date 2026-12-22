# WebServarr UI kit

The single reference for building WebServarr screens: tokens, states and patterns. The visual sheet is
[`ui-kit.html`](ui-kit.html) (open it as a local file). It links the app's own `app/static/css/app.css`
and `app/static/css/theme.css`, so every item tagged **Existing** is drawn by the real CSS.

Three tags are used throughout:

| Tag | Meaning |
|---|---|
| **Existing** | In the app today. Copy the classes and markup from the cited source. |
| **New** | No implementation yet. Designed from existing tokens and component values only. On the sheet its styles live in the kit-only `<style id="kit">` block as `.kit-*` classes. When you build it for real, move it into `theme.css` as a `ws-*` component. |
| **Proposed** | A colour the theme engine does not have. Must be added to the engine before use (see Gaps). |

The values below are the **shipped defaults**. An operator changes colours, font and frost in
Settings > Appearance, so code must always read the custom property, never the value.

## Rules that hold everywhere

- **Every colour goes through the theme engine.** Text colours resolve to `--color-text`,
  `--color-text-secondary`, a brand var, a `--color-media-*` var, a status `-text` var, or an alpha step
  of one of these. Never a hex, never a Tailwind palette class (`text-green-500`, `text-slate-400`).
- **Status is never colour alone.** A dot, ring or tick always sits beside a word.
- **Healthy is quiet.** Status colour appears only on deviation (warn, error).
- **Numbers that change or line up use `tabular-nums`.**
- **One focus ring:** 2px solid `--ws-focus` (the text colour), offset 2px (`theme.css:139`). Fields
  use the ring utility `focus:ring-2 focus:ring-focus`.
- **One primary action per view.** Buttons are sized to their label.
- **Motion:** 140 to 250ms ease-out, transform and opacity only, every animation gated by
  `prefers-reduced-motion`.
- **Icons:** Material Symbols Outlined, trimmed to the 182 names in
  `app/static/fonts/material-symbols-outlined.icons.txt`. A name not in that file renders as letters.
  Add it there and run `python3 scripts/build_icon_font.py` first.
- **Tailwind is precompiled.** Only classes that appear literally in `app/static/**`, `app/pages.py`
  and the JS globs in `tailwind.config.js` exist. Run `npm run build:css` after any markup change.
- Public repo: sample data stays generic (WebServarr, example.com, first names only).

## Tokens

### Colour: theme engine (Settings > Appearance)

Every engine colour is written twice on `:root`: `--color-<name>` as an RGB triplet (for
`rgb(var(--color-x) / .7)` and Tailwind alpha) and `--hex-<name>` as a hex. Defaults live in
`theme.css:14` (`:where(:root)`, zero specificity) and in `app/settings_registry.py:192` onward; the
server writes the operator's values into `#ws-theme` (`app/pages.py:139`).

| Role | CSS var | Tailwind name | Default | Source | Status |
|---|---|---|---|---|---|
| Background | `--color-background` | `bg-background-dark` | `#000000` | theme.css:20 | Existing |
| Text | `--color-text` | `text-frosted-blue` | `#BEEEF4` (Frosted Blue) | theme.css:18 | Existing |
| Bright text (on primary) | `--color-text-secondary` | `text-bright` | `#FFFFFF` | theme.css:19 | Existing |
| Primary | `--color-primary` | `bg-primary`, `baltic-blue` | `#125793` (Baltic Blue) | theme.css:15 | Existing |
| Secondary | `--color-secondary` | `cornflower-ocean` | `#2C6DA1` (Cornflower Ocean) | theme.css:16 | Existing |
| Accent | `--color-accent` | `steel-blue` | `#4684B0` (Steel Blue) | theme.css:17 | Existing |
| Movie | `--color-media-movie` | `.text-media-movie`, `.bg-`, `.badge-` | `#E9D5FF` | theme.css:25 | Existing |
| TV | `--color-media-tv` | `.text-media-tv` ... | `#67E8F9` | theme.css:26 | Existing |
| Book | `--color-media-book` | `.text-media-book` ... | `#FCD34D` | theme.css:27 | Existing |
| Success | `--color-status-ok` | `status-ok` | `#4ADE80` | theme.css:32 | Existing |
| Warning | `--color-status-warn` | `status-warn` | `#FBBF24` | theme.css:33 | Existing |
| Danger | `--color-status-err` | `status-err` | `#F87171` | theme.css:34 | Existing |
| New flag | `--color-new-flag` | (theme.css `.nav-new-badge`) | `#FFD60A` | theme.css:38 | Existing |
| Gauge CPU | `--color-gauge-cpu` | `gauge-cpu` (via `--ws-gauge-cpu`) | `#06B6D4` | theme.css:43 | Existing |
| Gauge RAM | `--color-gauge-ram` | `gauge-ram` | `#A855F7` | theme.css:44 | Existing |
| Gauge network | `--color-gauge-net` | `gauge-net` | `#F97316` | theme.css:45 | Existing |
| Info | `--color-status-info` | (add `status-info`, `status-info-text`) | `#4684B0` (= accent) | none | **Proposed** |
| Chart series 1 to 8 | `--color-chart-1` ... `--color-chart-8` | (add `chart-1` ... `chart-8`) | see Chart series | none | **Proposed** |

### Colour: derived tokens (theme.css, not settings)

| Role | CSS var / class | Value | Source | Status |
|---|---|---|---|---|
| Status mark colours | `--ws-status-ok/warn/err` | `var(--color-status-*)` | theme.css:1788 | Existing |
| Status "off" (not set up) | `--ws-status-off` | `var(--color-text)`, drawn faint | theme.css:1793 | Existing |
| Status words | `--ws-status-ok-text` etc., Tailwind `text-status-ok-text` | 40% status mixed into text | theme.css:1836 | Existing |
| Focus ring | `--ws-focus`, Tailwind `focus` | `var(--color-text)` | theme.css:89 | Existing |
| Shade (shadows) | `--ws-shade` | background 35% into black | theme.css:1805 | Existing |
| Scrim | `.ws-scrim` | background at 70% | theme.css:1810 | Existing |
| Surface | `bg-frosted-blue/[0.04]` | text at 4% | ui.js:24, settings.html cards | Existing |
| Raised / hover surface | `bg-frosted-blue/[0.07]` | text at 7% | insights.html:74 | Existing |
| Border | `border-frosted-blue/10` | text at 10% | ui.js:24 | Existing |
| Muted text | `text-frosted-blue/70` | text at 70% | ui.js:27 | Existing |
| Help text | `text-frosted-blue/60` | text at 60% | ui.js:28 | Existing |
| Frost (overlay surface) | `.ws-frost` | secondary mixed 30% toward text, at 25%, blurred 15px | theme.css:1383 (recipe from :1269) | Existing |
| Selection | `::selection` | primary at 60%, bright text | kit block only | New |
| Info marks and words | `--ws-status-info`, `--ws-status-info-text` | derived like the other statuses | kit block only | New (needs the Proposed colour) |

Text emphasis steps in use: 100%, 85%, 80%, 70%, 60%. The design contract (UI design review, Part 5)
also names a 45% step; see Findings, it fails as text.

### Chart series (Proposed)

Seven reuse engine colours; Insights already draws its first two series this way
(`app/static/insights.html:31`). Only series 8 is a new value.

| Series | Proposed var | Default | Ratio on page | Ratio on surface |
|---|---|---|---|---|
| 1 | `--color-chart-1` | `var(--color-text)` `#BEEEF4` | 16.73 | 15.81 |
| 2 | `--color-chart-2` | `var(--color-media-book)` `#FCD34D` | 14.56 | 13.76 |
| 3 | `--color-chart-3` | `var(--color-accent)` `#4684B0` | 5.19 | 4.90 |
| 4 | `--color-chart-4` | `var(--color-gauge-net)` `#F97316` | 7.49 | 7.08 |
| 5 | `--color-chart-5` | `var(--color-gauge-ram)` `#A855F7` | 5.31 | 5.02 |
| 6 | `--color-chart-6` | `var(--color-media-tv)` `#67E8F9` | 14.49 | 13.69 |
| 7 | `--color-chart-7` | `var(--color-media-movie)` `#E9D5FF` | 15.43 | 14.58 |
| 8 | `--color-chart-8` | `#F472B6` (new) | 7.93 | 7.49 |

Every series clears 3:1 (graphics) on the page. Charts still label series in words or a legend, and
an estimate is hatched, never only a lighter fill (`.ins-est`, insights.html:22).

### Type

Family: `--font-display`, default **Spline Sans** (theme.css:68; `theme.font` in the registry), loaded
from Google Fonts with `display=optional` (`app/pages.py:212`). One family, weights 400 to 800.

| Step | Tailwind | Size | Typical use | Source |
|---|---|---|---|---|
| label | `text-label` | 13px | field labels, chips, meta | tailwind.config.js:58 |
| body | `text-body` | 15px | body copy, inputs | :59 |
| lead | `text-lead` | 17px | phone top bar title, emphasis | :60 |
| h3 | `text-h3` | 20px | card and dialog titles | :61 |
| h2 | `text-h2` | 24px | section titles, figure values | :62 |
| h1 | `text-h1` | 32px | page title from `sm` up | :63 |
| hero | `text-hero` | 44px | the one cinematic moment | :64 |

Page title recipe: `text-[24px] sm:text-[32px] font-extrabold leading-[1.1] tracking-[-0.02em]` then a
`text-[15px] leading-6 text-frosted-blue/70` descriptor (insights.html:57). Section title:
`text-xl font-bold leading-snug`. Headings 700 to 800 at `-0.02em`. Floor: 12px (the sidebar sublabel
at 10px is below it; see Findings). Live numbers: `tabular-nums`.

### Spacing, radii, elevation, icons

| Token | Value | Source | Status |
|---|---|---|---|
| Spacing rhythm | 8 / 16 / 24 / 32 / 48 / 64 (4 inside components) | design contract Part 5 | Existing |
| Page column | `max-w-[1200px] w-full mx-auto`, page padding `p-4 lg:p-8` | insights.html:54 | Existing |
| Section gap | `mt-12` (48) | insights.html | Existing |
| Field width cap | `max-w-2xl` | ui.js:31 | Existing |
| Radius card | `rounded-card` 16px (also `rounded-2xl`) | tailwind.config.js:69 | Existing |
| Radius inner | `rounded-inner` 12px | :70 | Existing |
| Radius button / field | `rounded-btn` 10px (also `rounded-[10px]`) | :71 | Existing |
| Radius chip | `rounded-full` | contract | Existing |
| Elevation 0 | page, flat | | Existing |
| Elevation 1 | surface, text at 4% | | Existing |
| Elevation 2 | `.ws-lift` hover: 1px up, `0 6px 14px -8px` of `--ws-shade` | theme.css:1434 | Existing |
| Elevation 3 | `.ws-frost` with `--ws-frost-shadow` | theme.css:1344, :1383 | Existing |
| Icon sizes | 16 (`text-base`), 18, 20 (`text-xl`), 24 (default), 36 (`text-4xl`) | various | Existing |
| Filled icon | `font-variation-settings: 'FILL' 1` (`.ws-navtab[aria-current]`) | theme.css:1164 | Existing |

## Component recipes

Class strings below are copied from the source. Prefer calling the shared helper where one exists.

### Buttons (`WSUI.cls`, app/static/js/ui.js:23)

| Variant | Source | Classes (abridged: all also carry the focus ring utilities) |
|---|---|---|
| Primary | ui.js:32 `cls.btnPrimary` | `ws-lift inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-[10px] bg-primary text-bright text-sm font-semibold hover:bg-primary/90 disabled:opacity-50` |
| Ghost | ui.js:36 `cls.btnGhost` | `... bg-frosted-blue/[0.06] text-frosted-blue hover:bg-frosted-blue/10` |
| Quiet | ui.js:40 `cls.btnQuiet` | `px-3 py-2 ... text-frosted-blue/70 hover:text-frosted-blue hover:bg-frosted-blue/[0.06]` (no lift) |
| Danger | ui.js:43 `cls.btnDanger` | ghost + `ring-1 ring-inset ring-[rgb(var(--ws-status-err))]` |
| Small | index.html:44 | `px-3 py-1.5 rounded-[10px] text-sm font-semibold` |
| Icon-only | insights.html:78 | `ws-lift inline-flex size-9 items-center justify-center rounded-btn hover:bg-frosted-blue/[0.07]` + `aria-label` |
| Loading | settings/kit.js:694, index.html:44 | keep the button, set `aria-disabled="true"`, label "Saving…", spinner `progress_activity` with `motion-safe:animate-spin`; a `min-w-*` keeps the width |
| Large | **New** | primary + `py-3.5 px-5 text-[15px] font-bold` (from login.html:223, at the btn radius) |
| Split | **New** | two primary buttons, inner corners squared, 1px bright/35% divider, arrow `aria-haspopup="menu"` opens a `.ws-pop` |

Focus ring utilities on every button: `focus-visible:outline focus-visible:outline-2
focus-visible:outline-offset-2 focus-visible:outline-focus`.

### Segmented controls (Existing)

- Toggle group: `role="group"` box `inline-flex gap-1 rounded-[12px] border border-frosted-blue/15 p-1`,
  each `button` with `aria-pressed` and `h-9 rounded-[9px] px-3 text-[14px] font-semibold
  text-frosted-blue/80 aria-pressed:bg-frosted-blue/15 aria-pressed:text-frosted-blue` (insights.html:128).
- Radio pills (one value, arrow keys): `.ws-sp-segs > label.ws-sp-seg > input.ws-sp-seg-input + span`
  (theme.css:746). Checked = primary fill, bright text.

### Tabs (Existing, Insights)

One list at a time out of a few, each tab saying how many it holds, so an empty list costs no room
(Insights > Books: Abandoned, Finish rate, Never opened, Requested then read; `pages/insights.js`
`drawBooks`, class string `TAB`).

- `role="tablist"` with an `aria-label`, in the toggle group's box: `flex w-fit max-w-full gap-1
  overflow-x-auto rounded-[12px] border border-frosted-blue/15 p-1 ws-hide-scrollbar`. On a phone the
  row scrolls sideways inside its own box, never the page, and the chosen tab is brought into sight
  with 32px of its neighbour (`showTab`), so a cut-off tab always says there is more. Hide the bar with
  `.ws-hide-scrollbar` (theme.css), not a `scrollbar-width` utility: inside `.ws-frost` that one loses.
- Each `button[role="tab"]`: `inline-flex h-9 shrink-0 items-center gap-2 rounded-[9px] px-3
  text-[14px] font-semibold text-frosted-blue/80 aria-selected:bg-frosted-blue/15
  aria-selected:text-frosted-blue`, the focus ring drawn inside (`-outline-offset-2`). The count is a
  second span, `font-normal tabular-nums text-frosted-blue/70`.
- Chosen tab `aria-selected="true"` and `tabindex="0"`, the rest `-1`; Left, Right, Home and End move
  the choice and the focus. Each panel is `role="tabpanel"` with `aria-labelledby` its tab.
- Use tabs for lists that replace each other. For a value that filters what is on screen, use the
  toggle group (`aria-pressed`) above: Insights' period, and its Most played lists on a phone.

### Count that opens its list (Existing, Insights)

A healthy status takes one strip: its words, then a count a list (`Turned away 1 person`,
`Listened on the site 5 people`) that opens the list under the strip (`pages/insights.js` `drawAccess`,
class string `FOLD`: `flex min-h-10 items-center gap-2 rounded-[10px] bg-frosted-blue/[0.05] px-3
text-[15px]`). With something in it, it is a `button` with `aria-expanded`, `aria-controls` and a
chevron; with nothing, a plain line saying so (`Turned away  No one`).

### Page grid by its own width (Existing, Insights)

A page whose blocks sit side by side sizes its columns by the width of its content column, not the
window, so the sidebar never squeezes it: one `@container` wrapper, 12 columns from 920px
(`@[920px]:`), a middle step from 560px (`@[560px]:`), one column below. A table that becomes a
stack (Insights > People) gives every row the list's own columns with `grid-cols-subgrid`.

### Fields

Shell: `label` (ui.js:27) then control then help (:28) then error line (:29). Built by `fieldShell`
(settings/kit.js:152). Widest `max-w-2xl`.

- **Text input** (Existing): `cls.input`, ui.js:24.
- **Error** (Existing): add `.ws-invalid` (theme.css:1925) and `aria-invalid="true"`, error line is
  `error` icon + words in the text colour, linked with `aria-describedby`. Ticket form variant uses
  `text-status-err-text` (tickets.html:139).
- **Select** (Existing): `cls.input + ' pr-10'` (settings/kit.js:388), chevron drawn by theme.css:109.
- **Suffix** (Existing): unit text `text-[13px] text-frosted-blue/60` beside the field (settings/kit.js:165).
- **Secret / locked** (Existing): "Saved" chip with `lock`, then Quiet "Replace" and "Clear" (settings/kit.js:527).
- **Checkbox, radio** (Existing): forms plugin, recoloured by theme.css:121. Unticked outline text/50
  (4.41 on page, 4.46 on surface, 4.23 on frost), disabled text/30, ticked = primary fill with no outline.
  Classes: `rounded size-5 bg-transparent`; never a `border-*` colour of its own.
- **Switch** (Existing): `button.ws-switch[role=switch][aria-checked]` (theme.css:1898), label row settings/kit.js:362.
- **Search with icon** (Existing): icon absolutely placed at `left-3`, input `pl-10` (issues.html:63).
- **File input** (Existing): tickets.html:142, `file:` utilities.
- **Password reveal** (New): field box `.kit-field` holds the input and a 44px `button` with
  `aria-pressed`, `aria-controls`, label "Show password" / "Hide password", icon `visibility` /
  `visibility_off`. Never block paste or autofill.
- **Read-only** (New): `readonly` input in a dashed field box with a `lock` prefix and a help line saying
  where the value comes from. Still focusable and copyable.
- **Prefix / suffix inside the box** (New): `.kit-affix--pre` / `--suf`, separated by a text/10 hairline.
- **Multi-select chips** (New): chips are the `.ws-hx-chip` look (theme.css:2738) plus a 24px remove
  button `aria-label="Remove <name>"`; the trailing input is a `combobox`.
- **Relative date selector** (Existing trigger, New list): the Insights filter button (insights.html:74),
  opening a `role="listbox"` on `.ws-frost` with Today / Last 7 / 30 / 90 days / Pick dates…
- **Cascading select** (New): child select `disabled` with a help line ("Unlocks once you pick which part.")
  until the parent has a value.
- **File drop zone** (New): 2px dashed text/25 box around the existing file input (kept as the keyboard and
  tap path, visually hidden); drag-over state = primary border and primary/15 fill; the box shows the focus
  ring when its input is focused.
- **Error summary** (New): status-err/10 box with a status-err/45 inset ring, `role="alert"`, title in
  `--ws-status-err-text`, list of links to each invalid field. Placed above the form, focused on submit.

### Data display

- **Ticket status chip** (Existing, tickets.js:47): `inline-flex items-center rounded-full px-2.5 py-0.5
  text-label font-semibold` + Open `bg-steel-blue/20 text-frosted-blue/80`, In progress
  `bg-frosted-blue/15 text-frosted-blue`, Resolved `bg-primary/30 text-frosted-blue`, Closed
  `bg-steel-blue/10 text-frosted-blue/80`.
- **Priority chip** (Existing, tickets.js:53): Low / Medium neutral; High `bg-status-warn/10
  text-status-warn-text`; Urgent `bg-status-err/10 text-status-err-text`.
- **Semantic status pill** (New): `.kit-dotpill[data-tone=ok|info|warn|err|off]`: 8px dot + word, tint
  at 10%; words use the `-text` vars for warn, err and info; off is an empty ring.
- **Solid status badge** (New): `.kit-solid--ok|warn|err`: page-colour text (`--color-background`) on the
  solid status fill, with an icon. This is the "dark text on a light badge" form.
- **SLA timer** (New): `.kit-timer[data-tone]`, `schedule` icon (warning icon once overdue), tabular nums.
- **Health light** (Existing): `.ws-light` + `-ok|-warn|-error|-off|-checking|-unconfigured`
  (theme.css:1911), always followed by the service name and a state word.
- **Header status pill** (Existing): `.ws-pill[data-state]` with `.ws-status-dot` (theme.css:567).
- **Avatar** (Existing): `size-9 rounded-full bg-gradient-to-br from-baltic-blue to-cornflower-ocean
  border border-steel-blue/40` (partials/shell-header.html). Letter circles `.ins-hue-0..4` (insights.html:35).
- **Avatar stack with presence** (New): circles overlap by 8px with a 2px page-colour gap ring; present =
  extra 2px `--ws-status-ok` ring; a sentence beside it says who is online.
- **Filter chip** (Existing): `button.ws-filter[aria-pressed]` (theme.css:165).
- **Removable filter chip** (New): chosen-chip look + remove button, and a Quiet "Clear all".

### Data grid (New, Settings and admin only)

Toolbar: saved-view trigger (Insights filter button) + `Modified` pill + small primary Save + Quiet
"Save as…"; quick search (search field, 40px); Quiet Columns / Compact (`aria-pressed`) / Export. Bulk bar:
primary/30 band, count in words ("2 selected"), small Approve (primary), Decline (danger), Quiet "Clear
selection". Table: 36px rows, 14px `tabular-nums`, numbers right-aligned, hairlines text/8, header band
text/5, grouped header row (`scope="colgroup"`), selection column and first column `position: sticky`,
selected rows primary/20, footer summary bold. Inline edit: an edit-icon button in the cell turns into a
28px input ringed in `--ws-focus` (Enter saves, Escape cancels). The scroll box is `position: relative;
overflow-x: auto` with `tabindex="0"`, `role="region"` and a label. Column menu and Value/Condition filter
are `.ws-pop.ws-frost` popovers (theme.css:1006, :1383); menu rows follow the account menu
(partials/shell-header.html).

### Board, notes, stepper (New)

- **Kanban column**: surface box, header = name + count; at its WIP limit the count reads "4 of 4, full" in
  `--ws-status-warn-text` and the column gets a warn/45 inset ring. Cards: raised surface, 10px radius,
  `ws-lift`. Dragging card: tilted 1.5deg, frost shadow, 2px primary ring; drop line is the existing
  `.ws-drop-before` (theme.css:1929); the source slot keeps a 2px text/20 outline. Drag is never the only
  way: each card offers "Move to…" and keyboard moves (WCAG 2.5.7).
- **Comment** (Existing, tickets.js:630): `p-3 rounded-inner`, member `bg-frosted-blue/[0.04]`, admin
  `bg-primary/10`.
- **Internal note**: comment box with a text/25 inset ring, faint diagonal hatch, `lock` icon and the
  words "Internal note, only admins see this".
- **Stepper**: `ol` of 4; done = text-colour disc with `check`, current = primary disc with a primary/30
  halo and `aria-current="step"`, upcoming = numbered ring at text/45; connectors text/15, text when done.

### Navigation shell (Existing)

Server-rendered on every page (`app/pages.py`, `app/static/partials/shell-sidebar.html`,
`shell-header.html`). Do not construct nav in JS.

- Desktop (1024px up): sidebar `w-64 bg-baltic-blue/20 border-r border-steel-blue/30`; active link
  `_LINK_ACTIVE` (`bg-primary text-bright font-bold`, `aria-current="page"`), idle link `_LINK`
  (icon `text-steel-blue`, sublabel `text-[10px] text-steel-blue`). Header `h-16` with the status pill,
  gauges, bell and account menu.
- Phone (below 1024px): top bar `h-14` (`#mobileTopBar`) with title, status chip (`.ws-status-chip`) and
  bell; bottom tab bar `.ws-tabbar` (theme.css:1124) of five tabs + More; active tab = primary pill with
  filled icon; badges `.ws-navtab-badge`; More opens the `.ws-sheet` (theme.css:1186).

### Telemetry, overlays, states

- **Metric strip** (New): one `dl` row, `grid auto-fit minmax(150px,1fr)`, hairline dividers, no boxes;
  label 13px muted, value 24px extrabold `tabular-nums` (as insights.js:868), delta with an arrow icon and
  words, 4px meter in `--ws-gauge-*` that turns warn only past a limit, with a word ("Nearly full").
- **Toast** (Existing): `WSUI.toast(message, 'ok' | 'err' | 'info', {action})` (ui.js:115); frost, 16px
  radius, `.ws-light` dot; errors use `text-status-err-text` and `role="alert"`.
- **Banner** (Existing): page-off banner, `app/pages.py:621` (`rounded-xl border border-frosted-blue/10
  bg-primary/15 px-4 py-3 text-sm font-semibold`).
- **Toned banner** (New): `.kit-banner[data-tone=info|ok|warn|err]`: status/10 fill, status/35 inset
  ring, status-coloured icon, bold lead in the `-text` colour, then a plain sentence. `role="alert"` only
  for err.
- **Pinned event row** (Existing): `.ws-pinned__row[data-type=down|important]` (theme.css:1703).
- **Audit row** (New): 2px tick in the event colour (as `.ws-wheel__mark`, theme.css:1656), avatar, who +
  what in one sentence, before and after on a muted second line, time right-aligned `tabular-nums` in a
  `<time datetime>`.
- **Dialog** (Existing): `WSUI.confirm({title, body, confirmLabel, cancelLabel, danger})` (ui.js:234):
  frost box, traps focus, Escape cancels, danger dialogs start on Cancel. Never `alert()` or `confirm()`.
- **Skeleton** (Existing): `.skel`, `.skel-line`, `.skel-row`, `.skel-card` (theme.css:1461) at the real
  size. **Empty state**: one friendly line + one action.

## Contrast (WCAG 2.2, measured)

Method: sRGB relative luminance; alpha colours composited over their real background first (black page;
surface = text 4% over black = `#080A0A`; raised = 7% = `#0D1111`; frost tint over black = `#16252E`).
Status `-text` colours computed as the 40% mix theme.css uses. Values shown to two decimals; a pass means
the exact value clears the bar. Lighthouse colour-contrast also passed on the sheet (desktop and mobile).

| Pair | Foreground | Background | Ratio | Needs | Result |
|---|---|---|---|---|---|
| Text on page | `#BEEEF4` | `#000000` | 16.73 | 4.5 | Pass |
| Text on surface | `#BEEEF4` | `#080A0A` | 15.81 | 4.5 | Pass |
| Text on frost | `#BEEEF4` | `#16252E` | 12.50 | 4.5 | Pass |
| Text 85% on page | | | 11.89 | 4.5 | Pass |
| Text 80% on page | | | 10.49 | 4.5 | Pass |
| Text 70% on page / surface / frost | | | 8.11 / 7.93 / 6.86 | 4.5 | Pass |
| Text 60% on page / surface / frost | | | 6.06 / 6.02 / 5.44 | 4.5 | Pass |
| Text 45% on page / surface / frost | | | 3.72 / 3.82 / 3.67 | 4.5 | **Fail as text** (passes 3:1 for non-text) |
| Accent `#4684B0` on page / surface | | | 5.19 / 4.90 | 4.5 | Pass |
| Bright on primary | `#FFFFFF` | `#125793` | 7.47 | 4.5 | Pass |
| Bright 80% on primary (active sublabel) | | | 5.41 | 4.5 | Pass |
| Text on primary | `#BEEEF4` | `#125793` | 5.95 | 4.5 | Pass |
| Ticket chips: Open / In progress / Resolved / Closed | | | 9.36 / 12.59 / 14.05 / 10.05 | 4.5 | Pass |
| Low priority chip | | | 9.44 | 4.5 | Pass |
| Ok words on page / ok tint / frost | `#90E8C6` | | 14.54 / 12.88 / 10.87 | 4.5 | Pass |
| Warn words on page / warn tint / frost | `#D6DBA1` | | 14.51 / 12.77 / 10.84 | 4.5 | Pass |
| Err words on page / err tint / frost | `#D5BCC0` | | 11.78 / 10.77 / 8.81 | 4.5 | Pass |
| Info words (Proposed) on page / info tint | `#8EC4D9` | | 11.05 / 10.27 | 4.5 | Pass |
| Page colour on solid ok / warn / err badge | `#000000` | | 12.05 / 12.58 / 7.59 | 4.5 | Pass |
| Ok / warn / err dots on page | | | 12.05 / 12.58 / 7.59 | 3 | Pass |
| Info dot (accent) on page | | | 5.19 | 3 | Pass |
| Focus ring on page / primary / frost | `#BEEEF4` | | 16.73 / 5.95 / 12.50 | 3 | Pass |
| Off ring (text 45%) on surface | | | 3.82 | 3 | Pass |
| Checkbox / radio outline (text 50%) on page / surface / frost | | | 4.41 / 4.46 / 4.23 | 3 | Pass |
| Selection: bright on primary 60% | | | 12.76 | 4.5 | Pass |
| New flag on page | `#FFD60A` | | 14.88 | 4.5 | Pass |
| Primary fill edge on page | `#125793` | `#000000` | 2.81 | 3 | **Fail as a boundary** |
| Field / card border (text 10%) on page | `#131818` | `#000000` | 1.17 | 3 | **Fail as a boundary** |
| Switch off track (text 15%) on page | `#1C2425` | `#000000` | 1.33 | 3 | **Fail as a boundary** (the white knob carries it) |

## Findings in the existing design (reported, not changed)

Per the brief, no existing value was altered. These are for a later decision.

1. **Text at 45% fails AA for text (3.72:1).** The design contract lists 45% as the third emphasis step.
   It is fine for non-text marks (the off ring), not for words. Use 60% or more for any text.
2. **Primary on black is 2.81:1.** Where a primary fill is the only cue (the Settings tab underline,
   `theme.css:1879`, the drop line) it is below the 3:1 non-text bar. Filled buttons pass because their
   label carries them. The theme already moved the focus ring off primary for this reason (theme.css:88).
3. **Field and card borders (text 10%, 1.17:1)** do not identify a field boundary at 3:1 (WCAG 1.4.11);
   the field relies on its 4% fill. The switch's off track (1.33:1) relies on its white knob.
4. **Sidebar sublabels are 10px** (`_LABEL_WITH_SUB`, app/pages.py), below the contract's 12px floor.
5. **`fill-1` is not a real class.** The active sidebar icon carries `fill-1` (app/pages.py:452) but no
   CSS defines it, so the active sidebar icon is not filled (the phone tab bar's is, theme.css:1164).
6. **Radius drift:** nav links, the sign-in fields and button use `rounded-lg` (8px) and the toast action
   `rounded-lg`, outside the 16/12/10/full scale.
7. **The header status pill is uppercase and tracked** (`text-xs font-bold uppercase tracking-widest`,
   12px), where the contract allows uppercase only for section labels at 13px.
8. **Info toast is neutral, not blue** (`TONE_LIGHT.info = ws-light-unconfigured`, ui.js:68).
9. **Status words are muted by design.** The 40% mix makes error words a pinkish grey (`#D5BCC0`) and warn
   words a pale khaki (`#D6DBA1`). They read as distinct only next to their dot or tint. That is the
   intended pattern (never colour alone), so the kit always pairs them.
10. **Book and warning are both amber** (`#FCD34D` and `#FBBF24`). On a screen that shows both, the status
    must carry its icon and word.

## Contradictions between the brief and the existing design, and how they were resolved

| Brief asked for | What exists | Resolution on the sheet |
|---|---|---|
| Status colours green / amber / red as proposed tokens | They already exist: `--color-status-ok/warn/err` with Settings pickers | Shown as Existing; only Info is Proposed |
| Info in blue | No info colour; info toasts use a neutral grey dot | Proposed `--color-status-info` defaulting to the accent's own `#4684B0` (no new hue); neutral info toast still shown as Existing |
| Danger button variant | Danger is a ghost button with a red ring, never a red fill | Shown faithfully; a red-filled button was not invented |
| Warning badge with dark text on a light badge | Warn chips are light words on a 10% tint | Existing tint chip kept; a solid badge with page-colour text on the status fill added as New (built from existing tokens only) |
| Status pills with dot + text | Ticket status chips are text-only (no dot), tones from the palette | Existing chips shown as is (the word carries the state); dot + word pill added as New for request and service states |
| Brand primary for the focus ring | Focus ring is the text colour, because primary on black is 2.81:1 | Shown as the text colour |
| Square KPI cards replaced by a strip | Insights uses frost cards for figures | Strip added as New, values matching the Insights figure type |
| Sidebar and mobile bar as they exist | Fixed position, sidebar only from 1024px | Rendered as unfixed copies with the real classes; the shipped logo replaced by the logo-less stand-in icon markup `app/pages.py` uses |

## Gaps: tokens to add to the theme engine

Each follows the `--color-media-*` pattern: a `theme.color_<key>` entry in `app/settings_registry.py`
(which adds it to `COLOR_KEYS`, the `#ws-theme` rule and theme-loader.js automatically), a default in
`theme.css :where(:root)` (`--color-*` triplet and `--hex-*`), a picker in Settings > Appearance, and a
Tailwind name in `tailwind.config.js`.

| Proposed key | CSS var | Default | Also add |
|---|---|---|---|
| `theme.color_status_info` | `--color-status-info` | `#4684B0` | `--ws-status-info`, `--ws-status-info-text` (40% mix, as the others, theme.css:1836); Tailwind `status-info`, `status-info-text`; point the info toast at it (ui.js:68) |
| `theme.color_chart_1` | `--color-chart-1` | `#BEEEF4` | Tailwind `chart-1` |
| `theme.color_chart_2` | `--color-chart-2` | `#FCD34D` | `chart-2` |
| `theme.color_chart_3` | `--color-chart-3` | `#4684B0` | `chart-3` |
| `theme.color_chart_4` | `--color-chart-4` | `#F97316` | `chart-4` |
| `theme.color_chart_5` | `--color-chart-5` | `#A855F7` | `chart-5` |
| `theme.color_chart_6` | `--color-chart-6` | `#67E8F9` | `chart-6` |
| `theme.color_chart_7` | `--color-chart-7` | `#E9D5FF` | `chart-7` |
| `theme.color_chart_8` | `--color-chart-8` | `#F472B6` | `chart-8` (the only new hue) |

Not a token, but new CSS the kit needs when built: a `::selection` rule (primary at 60%, bright text) and
the `ws-*` versions of the New components above.
