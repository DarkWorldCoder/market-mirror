<!-- One theme's worth of the dev gallery (FxGallery.vue renders one pane per theme). Sample data is made up. -->
<template>
  <section class="ws fx-pane" :data-theme="theme" :aria-labelledby="`fx-pane-${theme}`">
    <h2 :id="`fx-pane-${theme}`" class="fx-pane__title">{{ theme === 'dark' ? 'Dark' : 'Light' }} theme</h2>

    <div class="fx-block">
      <h3>StatTile, NumberTicker, MagicCard</h3>
      <div class="fx-stats">
        <StatTile label="People simulated" :value="1240" :icon="Users" caption="Across 12 runs" :delta="180" delta-unit="people" simulated />
        <StatTile label="Would buy" :value="38.4" format="percent" :decimals="1" :icon="Target" :delta="-2.1" delta-unit="pts" caption="Fitloop launch" simulated highlight />
        <StatTile label="Spend this month" :value="4.82" format="currency" :decimals="2" :icon="Wallet" :delta="0.4" good-when="down" caption="Cap $20.00" />
        <StatTile label="Runs finished" :value="null" :icon="FlaskConical" loading />
      </div>
    </div>

    <div class="fx-block">
      <h3>VerdictBadge, BorderBeam, ShineBorder</h3>
      <div class="fx-row">
        <VerdictBadge decision="go" size="sm" />
        <VerdictBadge decision="iterate" />
        <VerdictBadge decision="no_go" simulated />
        <VerdictBadge decision="go" size="lg" highlight simulated />
      </div>
      <div class="fx-two">
        <div class="fx-demo-card">
          <BorderBeam />
          <b>Newest decision</b>
          <p>Iterate: price objections from parents. A border beam marks it as the latest.</p>
        </div>
        <div class="fx-demo-card">
          <ShineBorder />
          <b>Pinned run</b>
          <p>Shine border, quieter, for a selected or pinned card.</p>
        </div>
      </div>
    </div>

    <div class="fx-block">
      <h3>CircularGauge</h3>
      <div class="fx-row fx-row--gauges">
        <CircularGauge :value="72" label="Confidence in the verdict" tone="yes" />
        <CircularGauge :value="4.82" :max="20" label="Spend against the cap" tone="warm" :size="96" text="4.82 of 20 dollars">
          <template #default="{ percent }">{{ percent }}<small>%</small></template>
        </CircularGauge>
        <CircularGauge :value="31" label="Maybe share" tone="maybe" :size="80" :thickness="11" />
      </div>
    </div>

    <div class="fx-block">
      <h3>BentoGrid with DottedMap and AnimatedList</h3>
      <BentoGrid :cols="3">
        <BentoCard title="Where the simulated buyers live" description="Markers sized by people per country." :icon="Globe" :col-span="2" cta="Open the world map" href="#map">
          <DottedMap :markers="markers" label="Simulated buyers by country" caption="Simulated. 6 countries." />
        </BentoCard>
        <BentoCard title="Live activity" description="Newest first." :icon="Activity" :row-span="2">
          <AnimatedList :items="events" :max="5" item-key="id" live>
            <template #default="{ item }"><span class="fx-event"><b>{{ item.who }}</b> {{ item.what }}</span></template>
          </AnimatedList>
        </BentoCard>
        <BentoCard title="Verdict" :icon="Target">
          <div class="fx-row"><VerdictBadge decision="iterate" simulated /><CircularGauge :value="58" label="Confidence" tone="maybe" :size="64" :thickness="10" /></div>
        </BentoCard>
        <BentoCard title="Spend" :icon="Wallet">
          <NumberTicker class="fx-big" :value="4.82" format="currency" :decimals="2" />
        </BentoCard>
      </BentoGrid>
    </div>

    <div class="fx-block">
      <h3>ShimmerButton and TypingAnimation</h3>
      <div class="fx-composer">
        <label :for="`fx-ask-${theme}`" class="fx-sr-only">Ask MarketMirror</label>
        <textarea :id="`fx-ask-${theme}`" v-model="draft" rows="2" placeholder="Ask about a launch, an ad or a price"></textarea>
        <span v-if="!draft" class="fx-composer__hint" aria-hidden="true"><TypingAnimation :phrases="prompts" /></span>
      </div>
      <div class="fx-row"><ShimmerButton><Play :size="15" aria-hidden="true" />Start a test</ShimmerButton><ShimmerButton disabled>Waiting for approval</ShimmerButton><ShimmerButton as="a" href="#report" disabled class="fx-disabled-link">Open report</ShimmerButton></div>
    </div>

    <div class="fx-block">
      <h3>Marquee</h3>
      <Marquee label="buyer quotes" :duration="36">
        <figure v-for="q in quotes" :key="q.who" class="fx-quote"><blockquote>{{ q.text }}</blockquote><figcaption>{{ q.who }}, simulated</figcaption></figure>
      </Marquee>
    </div>

    <div class="fx-block">
      <h3>AnimatedBeam</h3>
      <div ref="beamBox" class="fx-beams">
        <div class="fx-beams__col">
          <span ref="n1" class="fx-node"><ChartLine :size="18" aria-hidden="true" /><span>GA4</span></span>
          <span ref="n2" class="fx-node"><Megaphone :size="18" aria-hidden="true" /><span>Meta ads</span></span>
          <span ref="n3" class="fx-node"><Database :size="18" aria-hidden="true" /><span>CRM</span></span>
        </div>
        <span ref="hub" class="fx-node fx-node--hub"><Sparkles :size="20" aria-hidden="true" /><span>MarketMirror</span></span>
        <AnimatedBeam :container="beamBox" :from="n1" :to="hub" :curvature="30" />
        <AnimatedBeam :container="beamBox" :from="n2" :to="hub" :delay="0.6" />
        <AnimatedBeam :container="beamBox" :from="n3" :to="hub" :curvature="-30" :delay="1.2" />
      </div>
      <p class="fx-note">GA4, Meta ads and a CRM feed MarketMirror. The beams are decoration; this sentence is the description.</p>
    </div>

    <div class="fx-block">
      <h3>FxEmptyState, Ripple, DotPattern, Meteors</h3>
      <div class="fx-two">
        <FxEmptyState title="No runs yet" description="Describe a launch, an ad or a price and MarketMirror builds simulated buyers to react to it." :icon="Inbox" :heading-level="4" meteors>
          <ShimmerButton>Start a test</ShimmerButton>
        </FxEmptyState>
        <FxEmptyState title="No projects" description="Group chats and runs by product." :icon="FolderOpen" :heading-level="4" compact>
          <button type="button" class="fx-plain-btn">New project</button>
        </FxEmptyState>
      </div>
    </div>

    <div class="fx-block">
      <h3>GridPattern, DotPattern and Meteors behind a sign-in card</h3>
      <div class="fx-signin">
        <GridPattern :squares="[[2, 1], [5, 2], [8, 1], [3, 4]]" fade="radial" />
        <Meteors :count="8" :seed="3" />
        <div class="fx-signin__card"><b>Sign in to MarketMirror</b><p>Decoration stays behind the card and never takes clicks.</p><button type="button" class="fx-plain-btn">Continue</button></div>
      </div>
    </div>

    <div class="fx-block">
      <h3>ShimmerSkeleton and BlurFade</h3>
      <div class="fx-two">
        <div class="fx-demo-card" role="status" aria-label="Loading run"><ShimmerSkeleton :lines="3" /></div>
        <BlurFade class="fx-demo-card"><b>Report section</b><p>Fades in when scrolled into view.</p></BlurFade>
      </div>
    </div>
  </section>
</template>

<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { Activity, ChartLine, Database, FlaskConical, FolderOpen, Globe, Inbox, Megaphone, Play, Sparkles, Target, Users, Wallet } from 'lucide-vue-next'
import { countryCenter } from '../../workspace/audienceGeography.js'
import AnimatedBeam from './AnimatedBeam.vue'
import AnimatedList from './AnimatedList.vue'
import BentoCard from './BentoCard.vue'
import BentoGrid from './BentoGrid.vue'
import BlurFade from './BlurFade.vue'
import BorderBeam from './BorderBeam.vue'
import CircularGauge from './CircularGauge.vue'
import DottedMap from './DottedMap.vue'
import FxEmptyState from './FxEmptyState.vue'
import GridPattern from './GridPattern.vue'
import Marquee from './Marquee.vue'
import Meteors from './Meteors.vue'
import NumberTicker from './NumberTicker.vue'
import ShimmerButton from './ShimmerButton.vue'
import ShimmerSkeleton from './ShimmerSkeleton.vue'
import ShineBorder from './ShineBorder.vue'
import StatTile from './StatTile.vue'
import TypingAnimation from './TypingAnimation.vue'
import VerdictBadge from './VerdictBadge.vue'

defineProps({ theme: { type: String, default: 'light' } })

const beamBox = ref(null), n1 = ref(null), n2 = ref(null), n3 = ref(null), hub = ref(null)
const draft = ref('')
const prompts = ['Would parents in Kenya pay $9 a month?', 'Which of these three ads stops the scroll?', 'Test a launch post on Reddit and TikTok']
const markers = [['United States', 120, 'yes'], ['India', 90, 'maybe'], ['Kenya', 60, 'yes'], ['United Kingdom', 45, 'no'], ['Brazil', 30, 'maybe'], ['Australia', 20, 'accent']]
  .map(([country, value, tone]) => { const c = countryCenter(country); return c ? { lon: c[0], lat: c[1], label: country, value, tone } : null })
  .filter(Boolean)
const quotes = [
  { who: 'Amara, 34, Nairobi', text: 'I would try it if the first month were free.' },
  { who: 'Dev, 29, Pune', text: 'The ad looks like every other fitness app.' },
  { who: 'Sarah, 41, Leeds', text: 'Nine dollars is fine. Twelve is not.' },
  { who: 'Lucas, 23, São Paulo', text: 'Show me a real person using it.' },
]
const pool = [['Amara', 'said maybe to the $9 plan'], ['Dev', 'replied to a Reddit post'], ['Sarah', 'clicked the second ad'], ['Lucas', 'shared the launch post'], ['Mei', 'said no: too expensive'], ['Tom', 'asked about family plans']]
let seq = 0
const events = ref(pool.slice(0, 3).map(([who, what]) => ({ id: ++seq, who, what })))
let timer = 0
onMounted(() => { timer = setInterval(() => { const [who, what] = pool[seq % pool.length]; events.value = [{ id: ++seq, who, what }, ...events.value].slice(0, 6) }, 2600) })
onBeforeUnmount(() => clearInterval(timer))
</script>

<style scoped>
.ws.fx-pane { display: block; height: auto; min-height: 0; overflow: visible; grid-template-columns: none; padding: 20px 16px 40px; min-width: 0; color: var(--text); background: var(--bg); }
.fx-pane__title { font-size: 20px; margin: 0 0 12px; }
.fx-block { margin-top: 26px; min-width: 0; }
.fx-block h3 { font-size: 13px; font-weight: 600; color: var(--muted); margin: 0 0 10px; text-transform: none; }
.fx-stats { display: grid; gap: 12px; grid-template-columns: repeat(auto-fit, minmax(min(100%, 200px), 1fr)); }
.fx-row { display: flex; flex-wrap: wrap; align-items: center; gap: 10px 14px; }
.fx-row--gauges { gap: 24px; }
.fx-two { display: grid; gap: 12px; margin-top: 12px; grid-template-columns: repeat(auto-fit, minmax(min(100%, 260px), 1fr)); }
.fx-demo-card { position: relative; padding: 16px; border-radius: 12px; border: 1px solid var(--line); background: var(--panel); min-width: 0; }
.fx-demo-card p { margin: 6px 0 0; font-size: 13px; color: var(--muted); line-height: 1.55; }
.fx-event { font-size: 13px; line-height: 1.45; display: block; padding: 8px 10px; border-radius: 8px; background: var(--panel-2); border: 1px solid var(--line); }
.fx-big { font-size: 30px; font-weight: 650; }
.fx-composer { position: relative; margin-bottom: 12px; }
.fx-composer textarea { display: block; width: 100%; box-sizing: border-box; resize: none; min-height: 64px; padding: 14px 16px; border-radius: 14px; border: 1px solid var(--line); background: var(--panel); color: var(--text); font: inherit; font-size: 14px; }
.fx-composer textarea::placeholder { color: transparent; }
.fx-composer textarea:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
.fx-composer__hint { position: absolute; left: 17px; top: 15px; right: 16px; pointer-events: none; color: var(--muted); font-size: 14px; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.fx-quote { margin: 0; width: 240px; padding: 12px 14px; border-radius: 12px; border: 1px solid var(--line); background: var(--panel); }
.fx-quote blockquote { margin: 0; font-size: 13px; line-height: 1.5; }
.fx-quote figcaption { margin-top: 6px; font-size: 11px; color: var(--muted); }
.fx-beams { position: relative; display: flex; align-items: center; justify-content: space-between; gap: 16px; min-height: 220px; padding: 16px clamp(8px, 5vw, 48px); border-radius: 12px; border: 1px solid var(--line); background: var(--panel); overflow: hidden; }
.fx-beams__col { display: flex; flex-direction: column; gap: 22px; position: relative; z-index: 1; }
.fx-node { position: relative; z-index: 1; display: inline-flex; align-items: center; gap: 8px; padding: 8px 12px; border-radius: 999px; border: 1px solid var(--line); background: var(--panel); font-size: 13px; font-weight: 600; box-shadow: 0 2px 8px rgb(0 0 0 / 5%); color: var(--text); }
.fx-node svg { color: var(--accent); }
.fx-node--hub { padding: 12px 16px; border-color: color-mix(in srgb, var(--accent) 45%, var(--line)); }
.fx-note { font-size: 12px; color: var(--muted); margin: 8px 0 0; }
.fx-signin { position: relative; isolation: isolate; overflow: hidden; display: grid; place-items: center; min-height: 240px; border-radius: 12px; border: 1px solid var(--line); background: var(--panel-2); }
.fx-signin__card { position: relative; z-index: 1; width: min(320px, calc(100% - 32px)); padding: 20px; border-radius: 14px; background: var(--panel); border: 1px solid var(--line); box-shadow: 0 10px 30px rgb(0 0 0 / 8%); }
.fx-signin__card p { margin: 6px 0 12px; font-size: 13px; color: var(--muted); }
.fx-plain-btn { min-height: 40px; padding: 0 14px; border-radius: 8px; border: 1px solid var(--line) !important; background: var(--panel) !important; color: var(--text); font-weight: 600; cursor: pointer; }
.fx-plain-btn:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.fx-sr-only { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; border: 0; }
@media (max-width: 520px) { .fx-node span { display: none; } .fx-node { padding: 10px; } .fx-node--hub span { display: none; } }
</style>
