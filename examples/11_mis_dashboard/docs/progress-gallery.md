# Progress gallery

> Document type: frontend example
> Status: maintained
> Applies to: `examples/11_mis_dashboard`
> Production adaptation: replace sample values and branding; keep the accessibility rules
> Owner: application frontend

`Progress gallery` is the visual reference for plan attainment. It lives in
the **Examples** menu group and has two parts:

- **Live preview** reads the current period from
  `GET /api/hierarchy-drill?level=region` and renders each visible region with
  the selected treatment. The total row is the API total, not a client sum.
- **Method gallery** shows every treatment with three illustrative values
  (82.6%, 97.4%, 104.8%) so the below-plan, watch and on-plan bands are visible
  side by side.

The selected method is a presentation preference only. It is persisted in
`localStorage` under `mis.progressMethod.v1`, survives report navigation and
period changes, and never changes the API request, authorization scope or
export data.

## Treatments

| ID | Treatment | Best for |
|---|---|---|
| `battery` | Cell outline with a terminal cap | Dense table cells and print |
| `bar` | Single filled track | Rankings and compact dashboards |
| `segments` | Ten equal blocks | Coarse bands and quick scanning |
| `dots` | Ten discrete dots | Quiet status columns |
| `signal` | Four ascending bars | Rounded, non-numeric summaries |
| `ring` | Circular sweep | KPI tiles and card headers |
| `gauge` | Semi-circular arc | Headline KPIs and summary tiles |
| `bullet` | Actual bar plus a 100% target tick on a 0–120% track | Actual-versus-plan |
| `heat` | Tinted tile with the status word and number | Exception lists |
| `threshold` | Red / amber / green zones and a value marker | Threshold-first reading |
| `status` | Labelled pill plus the number | Colour-blind safe summaries |
| `thermo` | Vertical fill with a bulb | Narrow columns and mobile cards |

All treatments clamp the visual fill to the display range (100% for most, 120%
for the bullet and threshold tracks). The numeric value is printed next to the
graphic, except in the heat tile where it is inside the tile. Over-target values
therefore remain readable even when the fill is full.

## Thresholds and accessibility

The thresholds are identical to the hierarchy drill and its exports:

- **Below plan**: attainment < 95% (`critical`)
- **Watch**: 95% to 99.9% (`warning`)
- **On plan**: >= 100% (`good`)

The rules that keep the gallery safe to reuse:

- The percentage is always present as text; colour and shape only reinforce it.
- Decorative CSS/SVG graphics are `aria-hidden`; the wrapper carries a
  `title` with the method, numeric value and status.
- The heat tile and status chip include the status word in the visible text.
- The preview table uses ordinary table headers and right-aligned numeric
  cells. No canvas is used, so browser zoom, print and screen readers keep the
  text.
- On screens up to 640 px the Booked and Plan columns are hidden from the
  preview table; the Region and Progress columns remain. The gallery becomes a
  single column.
- Light and dark themes use the existing `--good`, `--warn`, `--bad` and soft
  tokens; there are no hard-coded background colours in the gallery chrome.

## Extension recipe

1. Add a `draw(value)` function to `PROGRESS_METHODS` in `static/app.js`.
   Return `progressLabWrap(id, value, plot)` when the visual needs the standard
   number beside it, or build a self-contained wrapper when the number belongs
   inside the graphic.
2. Add the matching `.pg-*` rules to `static/style.css`. Use `var(--pg-color)`
   and `var(--pg-soft)` so the status tone is inherited from the wrapper.
3. Add a visual-check assertion in `tools/visual_check.py` if the new method
   should remain covered.
4. Do not add a backend field for a presentation-only treatment. The page is a
   renderer over atoms already available in the hierarchy-drill contract:
   `cells.attainment`, `cells.amount`, `cells.plan` and `total.cells`.

## Verification

`tools/visual_check.py` checks that twelve cards and thirty-six sample visuals
render, that the select and a gallery card both switch the live preview, and
that the page has no horizontal viewport overflow. The backend aggregation
tests remain in `tests/test_hierarchy_drill.py`.
