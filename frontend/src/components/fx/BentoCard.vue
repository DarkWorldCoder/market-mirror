<!--
  Ported to Vue from Magic UI's Bento Card (part of Bento Grid, https://magicui.design/docs/components/bento-grid).
  Magic UI is MIT licensed, Copyright (c) Magic UI; see LICENSE-magicui.md in this folder.
  Changes: the call to action is always visible (the original showed it only on hover, which keyboard and touch
  users never see), workspace tokens, a small hover lift that stays still under reduced motion,
  a `background` slot that is decorative only, and a default slot for real content such as a chart or a list.
-->
<template>
  <article class="fx-bento-card" :style="{ gridColumn: colSpan > 1 ? `span ${colSpan}` : undefined, gridRow: rowSpan > 1 ? `span ${rowSpan}` : undefined }">
    <div v-if="$slots.background" class="fx-bento-card__bg" aria-hidden="true"><slot name="background" /></div>
    <div class="fx-bento-card__head">
      <component :is="icon" v-if="icon" class="fx-bento-card__icon" :size="20" aria-hidden="true" />
      <component :is="`h${headingLevel}`" class="fx-bento-card__title">{{ title }}</component>
      <p v-if="description" class="fx-bento-card__desc">{{ description }}</p>
    </div>
    <div v-if="$slots.default" class="fx-bento-card__content"><slot /></div>
    <div v-if="cta && (href || to)" class="fx-bento-card__foot">
      <component :is="to ? 'RouterLink' : 'a'" :to="to" :href="to ? undefined : href" class="fx-bento-card__cta">{{ cta }}<span aria-hidden="true"> →</span></component>
    </div>
  </article>
</template>

<script setup>
defineProps({
  title: { type: String, required: true },
  description: { type: String, default: '' },
  icon: { type: [Object, Function], default: null },
  href: { type: String, default: '' },
  to: { type: [String, Object], default: null },
  cta: { type: String, default: '' },
  colSpan: { type: Number, default: 1 },
  rowSpan: { type: Number, default: 1 },
  headingLevel: { type: Number, default: 3 },
})
</script>

<style scoped>
.fx-bento-card {
  position: relative; display: flex; flex-direction: column; gap: 12px; min-width: 0; overflow: hidden; padding: 16px;
  border-radius: var(--radius-lg, 12px); border: 1px solid var(--line, #dfe2ef); background: var(--panel, #fff); color: var(--text, #242536);
  box-shadow: 0 1px 2px rgb(0 0 0 / 3%), 0 8px 24px rgb(0 0 0 / 4%);
  transition: transform .25s ease, box-shadow .25s ease;
}
.fx-bento-card:hover { transform: translateY(-2px); box-shadow: 0 2px 4px rgb(0 0 0 / 4%), 0 14px 32px rgb(0 0 0 / 7%); }
.fx-bento-card__bg { position: absolute; inset: 0; pointer-events: none; z-index: 0; }
.fx-bento-card__head, .fx-bento-card__content, .fx-bento-card__foot { position: relative; z-index: 1; min-width: 0; }
.fx-bento-card__icon { color: var(--accent, #70530d); margin-bottom: 6px; }
.fx-bento-card__title { font-size: 15px; line-height: 1.35; font-weight: 600; margin: 0; }
.fx-bento-card__desc { margin: 4px 0 0; font-size: 13px; line-height: 1.55; color: var(--muted, #626579); }
.fx-bento-card__content { flex: 1; }
.fx-bento-card__foot { margin-top: auto; }
.fx-bento-card__cta { display: inline-flex; align-items: center; min-height: 40px; font-size: 13px; font-weight: 600; color: var(--accent, #70530d); text-decoration: none; border-radius: 6px; }
.fx-bento-card__cta:hover { text-decoration: underline; }
.fx-bento-card__cta:focus-visible { outline: 2px solid var(--accent, #70530d); outline-offset: 2px; }
@media (prefers-reduced-motion: reduce) { .fx-bento-card { transition: none; } .fx-bento-card:hover { transform: none; } }
</style>
