# Folia design system

Folia is a desktop tool for people who read papers all day. The interface stays quiet so the paper leads.
It is compact, consistent and works from the keyboard. Personality lives in precise details, not in decoration.

The source of truth is [`src/index.css`](src/index.css) (tokens and utilities) and
[`src/components/common/ui.tsx`](src/components/common/ui.tsx) (shared components). This file explains how to use them.

## Colour

Neutrals share one cool hue, taken from the navy of the Folia mark. There is one accent, a blue.
The other colours carry a state and never decorate.

| Token | Light | Dark | Use |
|---|---|---|---|
| `canvas` | `#fcfcfd` | `#0d0f13` | Main surface |
| `rail` | `#f3f4f6` | `#13161c` | Side rails, code, quiet blocks |
| `elevated` | `#ffffff` | `#181b22` | Fields, menus, dialogs |
| `ink` | `#16181d` | `#eceef2` | Main text |
| `ink-2` | `#525866` | `#a9afbc` | Secondary text |
| `ink-3` | `#5f6572` | `#9198a7` | Labels, icons, metadata |
| `accent` | `#1d56d8` | `#6aa6f8` | Links, focus, selection |
| `accent-solid` | `#2563eb` | `#2563eb` | Fill of the primary button |
| `ok` / `warn` / `bad` | `#046c4e` / `#8f5208` / `#b3123a` | `#3ecf9b` / `#f0b849` / `#fb7185` | State, always beside text or an icon |
| `cited` | `#6545bb` | `#ab93ee` | "Cited" reading status only |

- Every ink and state colour keeps 4.5:1 on canvas, rail and a selected row. Field borders (`line-control`) keep 3:1.
- Use the tokens as Tailwind classes (`text-ink-2`, `bg-rail`). Do not write hex values in components.
- Chart series use `--series-1` to `--series-6` in that order, never cycled. Each chart comes with its data table,
  because four light-mode series fall below 3:1 against the canvas.

## Type

Fonts are bundled (`@fontsource-variable/*`). The desktop app's content policy blocks remote fonts, so never link one.

| Family | Use |
|---|---|
| Geist | The whole interface |
| Geist Mono | Code, formulas in text, identifiers, tokens |
| Newsreader | Long reading in the Living Paper, when the reader chooses serif |

| Size | Use |
|---|---|
| `text-2xl` semibold | Title of a view |
| `text-base` semibold | Title of a dialog |
| `text-[15px]` semibold | Empty states and section titles |
| `text-sm` | Running text |
| `text-[13px]` | Controls, rows, fields |
| `text-xs` | Labels and metadata. Nothing the reader needs goes below 11 px |

Figures that line up or change use `tabular-nums`. Running text stops at 68 characters per line. Titles use sentence case.

## Shape and depth

| Radius | Use |
|---|---|
| `rounded-md` | Buttons, fields, rows |
| `rounded-lg` | Menus, popovers, notices, floating toolbars |
| `rounded-xl` | Dialogs |
| `rounded-full` | Status dots and switches, never buttons |

Group with space and one hairline (`border-line`). A shadow means that something floats: `shadow-raised` for the
primary button and the selected segment, `shadow-float` for menus and dialogs. Avoid boxes inside boxes and coloured side stripes.

Stacking uses the scale `z-panel`, `z-popover`, `z-modal`, `z-toast`, `z-drop`, `z-tooltip`. Nothing else sets a global z-index.

## Motion

Motion confirms an action or shows that something appeared. State changes take 140 ms and appearances 220 ms, both decelerating.
Only `transform` and `opacity` travel. With reduced motion, things fade where they used to slide or spin.

- `press`: one-pixel nudge while a control is pressed.
- `fade-up`, `fade-in`: menus, dialogs, notices and expanded rows. Not page content on load.
- `reveal`: secondary controls of a row. They show on hover, on focus and always on touch screens.

## Components

Use the shared ones before writing a new control.

| Component | Rule |
|---|---|
| `Button` | One `primary` per surface, `outline` beside it, `quiet` and `link` for the rest. `busy` replaces the icon |
| `IconButton` | Always has a `label`, which is also its tooltip. Add `shortcut` when there is one |
| `Segmented` | Two to four exclusive views of the same thing |
| `Field` | Label above, help and error below. A placeholder is an example, never the label |
| `Switch` | Applies to one setting that is on or off |
| `ConfirmDelete` | Destructive actions confirm in place, not in a dialog |
| `Popover`, `MenuItem` | Menus. Escape closes the menu before the dialog that holds it |
| `Modal` | Only for a task that needs the whole attention. It traps focus and gives it back |
| `EmptyState` | Says what the place is for and how to fill it. Left-aligned, where the content will be |
| `ErrorNotice` | Says what failed, where the content should be, with a way to try again |
| `SkeletonLines`, `SkeletonPapers`, `ViewSkeleton` | Loading takes the shape of the content. `Spinner` is for inside a control |

Icons come from `lucide-react`, at 16 px in toolbars and 14 px inside small controls. Do not mix in another set.
Tooltips use the `data-tip` attribute, not `title`.

## Accessibility

- Every action works from the keyboard and shows its focus.
- Views use `main`, `nav`, `aside` and one `h1`. The window starts with a "Skip to content" link.
- Anything that scrolls and holds no control gets `tabIndex={0}`, `role="region"` and a name.
- Colour never carries meaning alone.

## Copy

- Every string lives in `src/locales/en.json` and `es.json`, with the same keys in both.
- Buttons name the action ("Add paper"). Errors say what happened and what to do next.
- Do not use em dashes, emoji, exclamation marks or sales language. Use at most one middle dot per line.
- While a figure is loading, show nothing. A zero is a claim.
