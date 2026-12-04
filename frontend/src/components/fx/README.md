# Animated components (`components/fx`)

Small animated pieces that sit on top of the shadcn-vue base kit in `components/ui`. Most are Vue ports of [Magic UI](https://magicui.design) components (MIT, Copyright (c) Magic UI; the licence text is in `LICENSE-magicui.md` and each ported file names its source). Three are wrappers written for MarketMirror. They need no new npm package: the motion is CSS, SVG and `requestAnimationFrame`, and the gallery's icons come from `lucide-vue-next`, which the app already uses.

Rules every component follows:

- Colours come from the workspace tokens (`--accent`, `--warm`, `--panel`, `--panel-2`, `--line`, `--text`, `--muted`, `--yes`, `--maybe`, `--no`), so light and dark both work inside `.ws`.
- `prefers-reduced-motion: reduce` turns motion off (a still frame or a short opacity fade). `useReducedMotion()` in `composables.js` is the one switch; the gallery's `?motion=reduce` sets `forcedReducedMotion`.
- Decorative layers are `aria-hidden` and `pointer-events: none`. Numbers, verdicts and gauges keep real text or ARIA values for screen readers.
- Sizes are reserved before anything moves, so nothing shifts on load. Nothing overflows a 390 px screen.
- Endless animations pause while the tab is hidden; the marquee has a Pause button (WCAG 2.2.2).

Why not Aceternity UI, Vue Bits or every Inspira UI component: see `marketing/ui-audit/component-catalog.md` (kept outside the repo). Aceternity's licence forbids redistributing source, Vue Bits carries the Commons Clause, and Inspira's Aceternity ports inherit Aceternity's terms. Only MIT sources were used.

## Components

| Component | Source and licence | Use it for | Avoid |
|---|---|---|---|
| `NumberTicker` | Magic UI Number Ticker, MIT | Key numbers that count up once when seen: overview stats, run key numbers, compare deltas | Numbers that update every second |
| `StatTile` | Own wrapper (MagicCard + NumberTicker + BorderBeam) | Overview stat row, run page key numbers, spend panel; `simulated`, `delta`, `loading`, `highlight` | More than one highlighted tile per row |
| `MagicCard` | Magic UI Magic Card, MIT | Pointer spotlight on cards (stat tiles, starter cards, project cards); `#decor` slot for edge effects | Dense tables |
| `BorderBeam` | Magic UI Border Beam, MIT | One moving highlight on the newest decision or a waiting approval | Several on one screen |
| `ShineBorder` | Magic UI Shine Border, MIT | Quieter edge for a pinned or selected card | Error states |
| `VerdictBadge` | Own wrapper (BorderBeam) | Go / iterate / no-go with icon and words; `highlight` for the newest, `simulated` note | Free-form labels |
| `CircularGauge` | Magic UI Animated Circular Progress Bar, MIT | Verdict confidence, spend against the cap, people prepared; `role="meter"` | Values with no fixed maximum |
| `BentoGrid`, `BentoCard` | Magic UI Bento Grid, MIT | Dashboard overview layout; the call to action is always visible | Long forms |
| `AnimatedList` | Magic UI Animated List, MIT | Live activity and job lists (caller passes newest first; `live` makes it a polite live region) | Static lists |
| `ShimmerButton` | Magic UI Shimmer Button, MIT | The single primary action on a screen (Start a test) | Secondary actions |
| `Marquee` | Magic UI Marquee, MIT | Simulated buyer quotes, connector logos on empty and landing screens | Anything the user must read to proceed |
| `BlurFade` | Magic UI Blur Fade, MIT | Report sections and answers entering the view | Content above the fold on every page load |
| `TypingAnimation` | Magic UI Typing Animation, MIT | Example prompts over the empty chat composer (keep the textarea's own label) | Real content |
| `DotPattern`, `GridPattern` | Magic UI Dot Pattern and Grid Pattern, MIT | Faint backgrounds behind empty states, sign-in and page headers | Behind charts or tables |
| `DottedMap` | Own build after Magic UI Dotted Map (MIT); dots from the bundled Natural Earth file (world-atlas, ISC) | Audience countries on overview and run cards; resolve names with `countryCenter` from `workspace/audienceGeography.js` | The full interactive map (keep MapLibre) |
| `Meteors` | Magic UI Meteors, MIT | Sign-in and the first empty state only | Anywhere with data |
| `Ripple` | Magic UI Ripple, MIT | Behind an empty-state icon | Buttons |
| `ShimmerSkeleton` | Own, matches the shadcn-vue Skeleton look | Loading tiles and rows at their final size; wrap groups in `role="status"` | Long waits with no label |
| `FxEmptyState` | Own wrapper (Ripple + DotPattern + Meteors) | No runs, no projects, no skills, missing run, no MCP servers | Errors (use an Alert) |

`motion.js` holds the pure logic (easing, ticker formatting, gauge maths, beam path, typing loop, dotted map decoding), tested in `src/workspace/__tests__/fxMotion.test.js`. `scripts/build-dotted-map.mjs` regenerates `dottedMapData.js`.

## Gallery

`FxGallery.vue` shows every component in light and dark. It is routed only in development; `routes.js` exports the route list (empty in production builds). To turn it on, add to `router/index.js`:

```js
import { fxRoutes } from '../components/fx/routes.js'
// ...
const routes = [
  ...fxRoutes,
  // existing routes
]
```

Then open `/workspace/dev/fx` (`?theme=light`, `?theme=dark`, `?motion=reduce`).

## Example

```vue
<script setup>
import { StatTile, VerdictBadge } from '@/components/fx'
import { Users } from 'lucide-vue-next'
</script>

<template>
  <StatTile label="People simulated" :value="1240" :icon="Users" caption="Across 12 runs" simulated />
  <VerdictBadge :decision="summary.decision" highlight simulated />
</template>
```
