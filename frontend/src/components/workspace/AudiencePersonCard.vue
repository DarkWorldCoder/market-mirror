<template>
  <article class="apc" :aria-labelledby="`apc-${person.agent_id}`">
    <header class="apc-head">
      <span class="apc-avatar" :style="{ background: color, color: readableOn(color) }" aria-hidden="true">{{ initials }}</span>
      <div class="apc-who">
        <h4 :id="`apc-${person.agent_id}`">{{ person.name || `Person ${person.agent_id}` }}</h4>
        <p v-if="role" class="apc-role">{{ role }}</p>
        <p v-if="place || (person.segment && !account)" class="apc-meta">
          <span v-if="place"><MapPin :size="13" aria-hidden="true" />{{ place }}</span>
          <span v-if="person.segment && !account" class="apc-seg"><i :style="{ background: color }" aria-hidden="true"></i>{{ person.segment }}</span>
        </p>
      </div>
      <span v-if="verdict && !account" class="apc-verdict-chip" :class="verdict.tone">{{ verdict.label }}</span>
    </header>

    <p v-if="account" class="apc-account"><UsersRound :size="15" aria-hidden="true" />{{ account }}. It posts and replies like a person but is not a buyer, so it was not asked whether it would buy.</p>

    <section v-else class="apc-answer" aria-label="Would they buy?">
      <p class="apc-answer-line"><span class="apc-k">Would they buy?</span> {{ verdict ? verdict.note || verdict.label : 'Not asked. This person did not answer the buyer survey in this run.' }}</p>
      <div v-if="scores.length" class="apc-meters">
        <div v-for="s in scores" :key="s.label" class="apc-meter">
          <span class="apc-meter-k">{{ s.label }}</span>
          <span class="apc-meter-bar" role="meter" :aria-label="s.label" aria-valuemin="0" aria-valuemax="10" :aria-valuenow="s.value" :aria-valuetext="`${s.value} out of 10`"><i :style="{ width: `${Math.max(0, Math.min(100, s.value * 10))}%` }"></i></span>
          <b>{{ s.value }}<small>/10</small></b>
        </div>
      </div>
    </section>

    <figure v-if="answer?.quote" class="apc-quote">
      <blockquote>{{ answer.quote }}</blockquote>
      <figcaption>In their own words</figcaption>
    </figure>

    <div v-if="answer?.main_objection || answer?.would_change_mind" class="apc-pair">
      <section v-if="answer?.main_objection" class="apc-box warn">
        <h5><ThumbsDown :size="14" aria-hidden="true" />What's holding them back</h5>
        <p>{{ answer.main_objection }}</p>
      </section>
      <section v-if="answer?.would_change_mind" class="apc-box good">
        <h5><Lightbulb :size="14" aria-hidden="true" />What would change their mind</h5>
        <p>{{ answer.would_change_mind }}</p>
      </section>
    </div>

    <section class="apc-block">
      <h5><Activity :size="14" aria-hidden="true" />What they did</h5>
      <ul class="apc-did">
        <li><Activity :size="14" aria-hidden="true" /><span>{{ activityLine }}</span></li>
        <li v-for="t in talkedTo" :key="t.label"><component :is="t.icon" :size="14" aria-hidden="true" /><span>{{ t.label }}</span></li>
      </ul>
    </section>

    <section v-if="facts.length" class="apc-block">
      <h5><UserRound :size="14" aria-hidden="true" />About them</h5>
      <dl class="apc-facts">
        <div v-for="f in facts" :key="f.label"><dt>{{ f.label }}</dt><dd>{{ f.value }}</dd></div>
      </dl>
    </section>

    <section v-if="groups.length" class="apc-block">
      <h5><UsersRound :size="14" aria-hidden="true" />Groups they belong to</h5>
      <ul class="apc-groups"><li v-for="g in groups" :key="g">{{ g }}</li></ul>
    </section>

    <section v-if="thoughts.length" class="apc-block">
      <h5><Brain :size="14" aria-hidden="true" />Their thinking, step by step</h5>
      <ol class="apc-thoughts">
        <li v-for="(t, i) in shownThoughts" :key="i">
          <small>{{ plainSource(t) }}</small>
          <p>{{ t.text }}</p>
          <em v-if="t.did">{{ plainDid(t.did) }}</em>
        </li>
      </ol>
      <button v-if="thoughts.length > 4" type="button" class="apc-more" :aria-expanded="all" @click="all = !all">{{ all ? 'Show fewer' : `Show all ${thoughts.length}` }}</button>
    </section>

    <details v-if="person.interview_summary" class="apc-block apc-background">
      <summary>Their background, in their words</summary>
      <p>{{ person.interview_summary }}</p>
    </details>

    <footer v-if="canAsk" class="apc-actions">
      <!-- inside a chat the question stays in the chat; elsewhere it opens the run's Ask mode -->
      <button v-if="nav" type="button" class="apc-ask" @click="nav.askPerson(run, person)"><MessageCircle :size="15" aria-hidden="true" />Ask {{ firstName }} a question</button>
      <RouterLink v-else class="apc-ask" :to="askTo"><MessageCircle :size="15" aria-hidden="true" />Ask {{ firstName }} a question</RouterLink>
      <span class="apc-cost">Uses one model call when you send</span>
    </footer>
  </article>
</template>

<script setup>
// A simulated person in plain words: who they are, their answer and scores, their own words, what holds them back and
// what would change their mind, what they did and with whom, facts about them and their recorded thinking.
import { computed, inject, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { Activity, Brain, Heart, Lightbulb, MapPin, MessageCircle, MessagesSquare, Repeat2, ThumbsDown, UserRound, UsersRound } from 'lucide-vue-next'
import { describeActivity, plainDid, verdictOf } from '../../workspace/runActivity'
import { readableOn } from '../../workspace/geoPlace'

const props = defineProps({
  askTo: { type: Object, default: null },
  // the run's name, for asking from inside a chat
  run: { type: String, default: '' },
  person: { type: Object, required: true },
  color: { type: String, default: '#25785d' },
  answer: { type: Object, default: null },
  stats: { type: Object, default: null },
  thoughts: { type: Array, default: () => [] },
  edges: { type: Array, default: () => [] },
  names: { type: Object, default: () => ({}) }
})
// provided by the chat (workspace/chatNav.js); null on other pages
const nav = inject('chatNav', null)
const all = ref(false)

const items = (v) => {
  if (Array.isArray(v)) return v.map((x) => String(x).trim()).filter(Boolean)
  const s = String(v ?? '').trim()
  if (!s) return []
  if (s.startsWith('[')) {
    try { return JSON.parse(s.replace(/'/g, '"')).map((x) => String(x).trim()).filter(Boolean) } catch { return s.replace(/[[\]']/g, '').split(',').map((x) => x.trim()).filter(Boolean) }
  }
  return s.split(/\s*[,;]\s*/).filter(Boolean)
}
const cap = (s) => (s ? s.charAt(0).toUpperCase() + s.slice(1) : s)
const account = computed(() => (props.person.kind && props.person.kind !== 'persona' ? (props.person.kind === 'community' ? 'A community account' : 'A brand or market account') : ''))
const initials = computed(() => String(props.person.name || '?').split(/\s+/).map((w) => w[0]).slice(0, 2).join('').toUpperCase())
const firstName = computed(() => String(props.person.name || 'this person').split(' ')[0])
const place = computed(() => [props.person.city, props.person.country].filter(Boolean).join(', '))
const role = computed(() => (account.value ? account.value : [props.person.age ? `${props.person.age} years old` : '', props.person.occupation].filter(Boolean).join(' · ')))
const canAsk = computed(() => !account.value && (nav ? !!props.run : !!props.askTo))
const verdict = computed(() => verdictOf(props.answer?.would_convert))
const scores = computed(() => {
  const a = props.answer || {}
  return [['Interest', a.interest], ['Trust', a.trust], ['Would recommend', a.recommend]]
    .filter(([, v]) => typeof v === 'number' && Number.isFinite(v)).map(([label, v]) => ({ label, value: Math.round(v * 10) / 10 }))
})
const activityLine = computed(() => (props.stats ? describeActivity(props.stats) : 'No social activity was recorded for this person.'))
const talkedTo = computed(() => {
  const id = String(props.person.agent_id)
  const name = (x) => (x === null || x === undefined ? 'the brand' : props.names[String(x)] || `Person ${x}`)
  const mine = props.edges.filter((e) => String(e.from) === id), toMe = props.edges.filter((e) => String(e.to) === id)
  const out = []
  const say = (verb, es, key, icon) => {
    if (!es.length) return
    const who = [...new Set(es.map((e) => name(e[key])))]
    out.push({ icon, label: `${verb} ${who.slice(0, 3).join(', ')}${who.length > 3 ? ` and ${who.length - 3} more` : ''}` })
  }
  say('Replied to', mine.filter((e) => e.kind === 'reply'), 'to', MessageCircle)
  say('Liked posts by', mine.filter((e) => e.kind === 'like'), 'to', Heart)
  say('Quoted or shared', mine.filter((e) => e.kind === 'quote'), 'to', Repeat2)
  say('Got replies from', toMe.filter((e) => e.kind === 'reply'), 'from', MessagesSquare)
  say('Liked by', toMe.filter((e) => e.kind === 'like'), 'from', UsersRound)
  return out
})
const facts = computed(() => {
  const p = props.person
  return [
    ['Job', p.occupation], ['Income', p.income_level && `${cap(String(p.income_level).replace(/[-_]/g, ' '))} income`],
    ['Speaks', items(p.languages).join(', ')], ['How they decide', p.decision_role], ['Where they spend time online', p.platform_habits || p.media_diet],
    ['Phone and data', [p.phone, p.data_plan].filter(Boolean).join(' · ')], ['Comfort with tech', p.tech_comfort && cap(p.tech_comfort)],
    ['How they think', p.thinking_style && cap(p.thinking_style)]
  ].filter(([, v]) => v && String(v).trim()).map(([label, value]) => ({ label, value: String(value) }))
})
const groups = computed(() => items(props.person.communities))
const plainSource = (t) => {
  const s = String(t.source || '')
  const ctx = String(t.context || '').replace(/^twitter/i, 'Twitter-style,').replace(/^reddit/i, 'Reddit-style,')
  if (s === 'ad in feed') return `Saw an ad${ctx ? ` (${ctx})` : ''}`
  if (s === 'landing page') return 'Opened the landing page'
  if (s === 'survey') return 'Answered the buyer survey'
  if (s === 'sales pitch') return 'Heard the sales pitch'
  if (s === 'social feed') return `Wrote on social media${ctx ? ` (${ctx})` : ''}`
  if (s === 'thought_test') return 'Private thought'
  return cap(s) || 'Recorded'
}
const shownThoughts = computed(() => (all.value ? props.thoughts : props.thoughts.slice(0, 4)))
</script>

<style scoped>
.apc { container-type: inline-size; margin-top: 14px; padding: 18px; border: 1px solid var(--line); border-radius: 14px; background: var(--panel); color: var(--text); font-size: 13px; line-height: 1.55; min-width: 0; display: grid; gap: 16px; }
.apc h5 { display: flex; align-items: center; gap: 6px; font-size: 12px; font-weight: 600; color: var(--muted); margin: 0 0 6px; }
.apc p { margin: 0; overflow-wrap: anywhere; }

/* header: avatar, who they are, their answer */
.apc-head { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; gap: 12px; align-items: start; }
.apc-avatar { width: 44px; height: 44px; border-radius: 12px; display: grid; place-items: center; font-weight: 700; font-size: 15px; }
.apc-who { min-width: 0; display: grid; gap: 2px; }
.apc-who h4 { margin: 0; font-size: 16px; font-weight: 650; line-height: 1.3; overflow-wrap: anywhere; }
.apc-role { color: var(--muted); font-size: 12.5px; }
.apc-meta { display: flex; flex-wrap: wrap; gap: 4px 12px; font-size: 12.5px; color: var(--muted); }
.apc-meta > span { display: inline-flex; align-items: center; gap: 5px; min-width: 0; }
.apc-seg { color: var(--text); }
.apc-seg i { width: 8px; height: 8px; border-radius: 50%; flex: none; }
.apc-verdict-chip { align-self: start; padding: 2px 10px; border-radius: 999px; border: 1px solid currentColor; font-size: 12px; font-weight: 650; white-space: nowrap; }
.apc-verdict-chip.yes { color: var(--yes); background: color-mix(in srgb, var(--yes) 10%, var(--panel)); }
.apc-verdict-chip.maybe { color: var(--maybe); background: color-mix(in srgb, var(--maybe) 10%, var(--panel)); }
.apc-verdict-chip.no { color: var(--no); background: color-mix(in srgb, var(--no) 10%, var(--panel)); }

.apc-account { display: flex; gap: 8px; padding: 10px 12px; border: 1px dashed var(--line); border-radius: 10px; background: var(--panel-2); color: var(--muted); font-size: 12.5px; }

/* the answer and the three scores */
.apc-answer { display: grid; gap: 12px; padding: 12px 14px; border: 1px solid var(--line); border-radius: 12px; background: var(--panel-2); }
.apc-answer-line { font-size: 13px; }
.apc-k { font-weight: 600; }
.apc-meters { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px 16px; }
.apc-meter { display: grid; grid-template-columns: minmax(0, 1fr) auto; grid-template-areas: 'k v' 'bar bar'; gap: 4px 8px; align-items: baseline; }
.apc-meter-k { grid-area: k; font-size: 12px; color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.apc-meter b { grid-area: v; font-size: 13px; }
.apc-meter b small { font-weight: 400; color: var(--muted); margin-left: 1px; }
.apc-meter-bar { grid-area: bar; height: 6px; border-radius: 6px; background: var(--line); overflow: hidden; }
.apc-meter-bar i { display: block; height: 100%; border-radius: 6px; background: var(--accent, #25785d); }

/* their own words */
.apc-quote { margin: 0; padding: 12px 14px 10px 16px; border-left: 3px solid var(--accent, #25785d); border-radius: 4px 10px 10px 4px; background: var(--panel-2); }
.apc-quote blockquote { margin: 0; font-size: 14px; line-height: 1.55; overflow-wrap: anywhere; }
.apc-quote blockquote::before { content: '\201C'; } .apc-quote blockquote::after { content: '\201D'; }
.apc-quote figcaption { margin-top: 6px; font-size: 12px; color: var(--muted); }

/* holding back and change of mind, side by side when there is room */
.apc-pair { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 10px; }
.apc-box { padding: 10px 12px; border-radius: 10px; border: 1px solid var(--line); min-width: 0; }
.apc-box.warn { background: color-mix(in srgb, var(--no) 7%, var(--panel)); border-color: color-mix(in srgb, var(--no) 30%, var(--line)); }
.apc-box.good { background: color-mix(in srgb, var(--yes) 7%, var(--panel)); border-color: color-mix(in srgb, var(--yes) 30%, var(--line)); }
.apc-box p { white-space: pre-wrap; }

.apc-did { list-style: none; margin: 0; padding: 0; display: grid; gap: 6px; }
.apc-did li { display: grid; grid-template-columns: 16px minmax(0, 1fr); gap: 8px; align-items: start; font-size: 12.5px; }
.apc-did li svg { margin-top: 3px; color: var(--muted); }
.apc-did li span { overflow-wrap: anywhere; }

.apc-facts { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px 16px; margin: 0; }
.apc-facts > div { min-width: 0; padding-bottom: 6px; border-bottom: 1px solid var(--line); }
.apc-facts dt { font-size: 11.5px; color: var(--muted); margin: 0 0 1px; }
.apc-facts dd { margin: 0; font-size: 13px; overflow-wrap: anywhere; }

.apc-groups { list-style: none; margin: 0; padding: 0; display: flex; flex-wrap: wrap; gap: 6px; }
.apc-groups li { padding: 2px 10px; border: 1px solid var(--line); border-radius: 999px; background: var(--panel-2); font-size: 12px; max-width: 100%; overflow-wrap: anywhere; }

.apc-thoughts { list-style: none; margin: 0; padding: 0; }
.apc-thoughts li { border-left: 2px solid var(--line); padding: 2px 0 10px 12px; }
.apc-thoughts small { font-size: 11.5px; color: var(--muted); }
.apc-thoughts p { white-space: pre-wrap; }
.apc-thoughts em { display: block; font-style: normal; font-size: 12px; color: var(--muted); }
.apc-more { min-height: 32px; border: 0; background: none; padding: 0 2px; color: var(--accent, #25785d); cursor: pointer; font: inherit; font-size: 12.5px; font-weight: 600; }
.apc-background summary { cursor: pointer; font-size: 12.5px; font-weight: 600; color: var(--muted); min-height: 28px; display: flex; align-items: center; }
.apc-background p { margin-top: 6px; white-space: pre-wrap; }

.apc-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; padding-top: 14px; border-top: 1px solid var(--line); }
.apc-ask { display: inline-flex; align-items: center; justify-content: center; gap: 8px; min-height: 40px; padding: 0 16px; border: 0; border-radius: 10px; background: var(--text); color: var(--panel); font: inherit; font-size: 13.5px; font-weight: 600; text-decoration: none; cursor: pointer; }
.apc-ask:hover { opacity: .9; }
.apc-cost { font-size: 12px; color: var(--muted); }
.apc-more:focus-visible, .apc-ask:focus-visible, .apc-background summary:focus-visible { outline: 2px solid var(--accent, #25785d); outline-offset: 2px; border-radius: 6px; }

/* phone width (the card's own width, so it also fits narrow columns) */
@container (max-width: 520px) {
  .apc-head { grid-template-columns: auto minmax(0, 1fr); }
  .apc-verdict-chip { grid-column: 2; justify-self: start; }
  .apc-meters { grid-template-columns: 1fr; }
  .apc-facts { grid-template-columns: 1fr; }
  .apc-ask { flex: 1 1 100%; }
}
</style>
