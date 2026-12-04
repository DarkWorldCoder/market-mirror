<!--
  Own wrapper (MarketMirror, AGPL-3.0): an empty state with a Ripple behind the icon and a faint DotPattern (both
  ported from Magic UI, MIT), optional Meteors for the no-runs-yet screen. Text and the action stay ordinary,
  focusable content above the decoration. Fits the audit's Empty slots: no runs, no projects, no skills, missing run.
-->
<template>
  <section class="fx-empty" :class="{ 'fx-empty--compact': compact }" :aria-labelledby="headingId">
    <DotPattern v-if="pattern" :gap="18" />
    <Meteors v-if="meteors" :count="10" />
    <div class="fx-empty__icon">
      <Ripple :size="compact ? 52 : 68" :step="compact ? 30 : 40" :rings="4" />
      <span class="fx-empty__badge"><component :is="icon" v-if="icon" :size="compact ? 20 : 24" aria-hidden="true" /></span>
    </div>
    <component :is="`h${headingLevel}`" :id="headingId" class="fx-empty__title">{{ title }}</component>
    <p v-if="description" class="fx-empty__desc">{{ description }}</p>
    <div v-if="$slots.default" class="fx-empty__actions"><slot /></div>
  </section>
</template>

<script setup>
import { useId } from 'vue'
import DotPattern from './DotPattern.vue'
import Meteors from './Meteors.vue'
import Ripple from './Ripple.vue'

defineProps({
  title: { type: String, required: true },
  description: { type: String, default: '' },
  icon: { type: [Object, Function], default: null },
  headingLevel: { type: Number, default: 2 },
  pattern: { type: Boolean, default: true },
  meteors: { type: Boolean, default: false },
  compact: { type: Boolean, default: false },
})
const headingId = `fx-empty-${useId()}`
</script>

<style scoped>
.fx-empty {
  position: relative; isolation: isolate; overflow: hidden; display: flex; flex-direction: column; align-items: center; text-align: center;
  padding: 40px 20px 32px; min-width: 0; border-radius: var(--radius-lg, 12px);
  border: 1px dashed color-mix(in srgb, var(--line, #dfe2ef) 90%, var(--muted, #626579)); background: var(--panel, #fff); color: var(--text, #242536);
}
.fx-empty--compact { padding: 24px 16px 20px; }
.fx-empty__icon { position: relative; width: 132px; height: 92px; display: grid; place-items: center; margin-bottom: 8px; }
.fx-empty--compact .fx-empty__icon { width: 100px; height: 68px; }
.fx-empty__badge { position: relative; z-index: 1; display: grid; place-items: center; width: 48px; height: 48px; border-radius: 14px; background: var(--panel, #fff); border: 1px solid var(--line, #dfe2ef); color: var(--accent, #70530d); box-shadow: 0 4px 14px rgb(0 0 0 / 6%); }
.fx-empty--compact .fx-empty__badge { width: 40px; height: 40px; border-radius: 12px; }
.fx-empty__title { position: relative; z-index: 1; margin: 0; font-size: 17px; line-height: 1.35; font-weight: 650; }
.fx-empty--compact .fx-empty__title { font-size: 15px; }
.fx-empty__desc { position: relative; z-index: 1; margin: 6px 0 0; max-width: 46ch; font-size: 13px; line-height: 1.6; color: var(--muted, #626579); }
.fx-empty__actions { position: relative; z-index: 1; display: flex; flex-wrap: wrap; justify-content: center; gap: 8px; margin-top: 16px; }
</style>
