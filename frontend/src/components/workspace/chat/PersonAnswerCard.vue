<template>
  <!-- One simulated person's answer, in the chat: who they are, what you asked, their reply, and follow-ups that fill
       the message box (each follow-up is one more model call, approved before it runs). -->
  <section v-if="answer" class="pac" :aria-labelledby="`${uid}-name`">
    <header class="pac-head">
      <span class="pac-avatar" aria-hidden="true">{{ initials }}</span>
      <div class="pac-who">
        <h3 :id="`${uid}-name`">{{ answer.name }}</h3>
        <p><template v-if="answer.segment">{{ answer.segment }} · </template>person {{ answer.id }}</p>
      </div>
      <InfoHint label="About this answer" :theme="theme">A model playing this invented person wrote the reply from their saved profile and memories. Use it to explore reasons, not as a real buyer's answer.</InfoHint>
    </header>
    <p v-if="answer.question" class="pac-question"><span class="sr-only">You asked: </span>{{ answer.question }}</p>
    <blockquote class="pac-reply" :class="{ clamped: long && !expanded }">{{ answer.reply }}</blockquote>
    <button v-if="long" type="button" class="pac-link" :aria-expanded="expanded" @click="expanded = !expanded">{{ expanded ? 'Show less' : 'Show the whole answer' }}</button>
    <footer class="pac-actions" aria-label="Follow-ups">
      <button type="button" :disabled="!nav || !answer.run" @click="nav.askPerson(answer.run, { id: answer.id, name: answer.name, segment: answer.segment })"><MessageCircleQuestion :size="15" aria-hidden="true" />Ask a follow-up</button>
      <button type="button" :disabled="!nav || !answer.run" @click="nav.openRun(answer.run, 'people')"><UsersRound :size="15" aria-hidden="true" />Ask someone else</button>
      <span class="pac-cost">{{ answer.calls }} model call{{ answer.calls === 1 ? '' : 's' }}<template v-if="answer.usd != null"> · about {{ usd(answer.usd) }}</template></span>
    </footer>
  </section>
  <p v-else class="pac-empty" role="status">The person did not answer. Try asking again.</p>
</template>

<script setup>
import { computed, ref, useId } from 'vue'
import { MessageCircleQuestion, UsersRound } from 'lucide-vue-next'
import InfoHint from '../InfoHint.vue'
import { useChatNav } from '../../../workspace/chatNav.js'
import { personAnswer } from '../../../workspace/focusGroup.js'

const props = defineProps({ artifact: { type: Object, required: true }, theme: { type: String, default: 'light' } })
const nav = useChatNav()
const uid = useId()
const answer = computed(() => personAnswer(props.artifact))
const initials = computed(() => (answer.value?.name || '?').split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join('').toUpperCase())
const long = computed(() => (answer.value?.reply.length || 0) > 600)
const expanded = ref(false)
const usd = (v) => (v < 0.01 ? `$${v.toFixed(3)}` : `$${v.toFixed(2)}`)
</script>

<style scoped>
.pac { margin-top: 12px; padding: 14px 16px; border: 1px solid var(--line); border-radius: 16px; background: var(--panel); min-width: 0; }
.pac-head { display: flex; align-items: center; gap: 10px; }
.pac-avatar { width: 34px; height: 34px; flex-shrink: 0; display: grid; place-items: center; border-radius: 50%; background: color-mix(in srgb, var(--accent) 14%, var(--panel)); color: var(--text); font-size: 12px; font-weight: 650; }
.pac-who { min-width: 0; flex: 1; }
.pac-who h3 { margin: 0; font-size: 14px; font-weight: 600; overflow-wrap: anywhere; }
.pac-who p { margin: 1px 0 0; font-size: 12px; color: var(--muted); overflow-wrap: anywhere; }
.pac-question { margin: 12px 0 0; padding: 8px 12px; border-radius: 10px; background: var(--panel-2); font-size: 12.5px; color: var(--muted); overflow-wrap: anywhere; }
.pac-reply { margin: 10px 0 0; padding: 0 0 0 12px; border-left: 3px solid color-mix(in srgb, var(--accent) 55%, var(--line)); font-size: 14px; line-height: 1.7; white-space: pre-wrap; overflow-wrap: anywhere; }
.pac-reply.clamped { max-height: 11.5em; overflow: hidden; -webkit-mask-image: linear-gradient(#000 70%, transparent); mask-image: linear-gradient(#000 70%, transparent); }
.pac-link { margin-top: 6px; min-height: 32px; padding: 0; border: 0; background: none; color: var(--accent); font: inherit; font-size: 12.5px; font-weight: 550; cursor: pointer; }
.pac-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: 12px; padding-top: 12px; border-top: 1px solid var(--line); }
.pac-actions button { display: inline-flex; align-items: center; gap: 6px; min-height: 34px; padding: 6px 12px; border: 1px solid var(--line); border-radius: 10px; background: var(--panel); color: var(--text); font: inherit; font-size: 12.5px; font-weight: 500; cursor: pointer; }
.pac-actions button:hover:not(:disabled) { background: var(--panel-2); }
.pac-actions button:disabled { opacity: .5; cursor: not-allowed; }
.pac-actions svg { color: var(--muted); }
.pac-actions button:focus-visible, .pac-link:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.pac-cost { margin-left: auto; font-size: 12px; color: var(--muted); }
.pac-empty { margin-top: 12px; font-size: 13px; color: var(--muted); }
@media (max-width: 600px) {
  .pac { padding: 12px 14px; }
  .pac-actions { display: grid; grid-template-columns: 1fr 1fr; }
  .pac-actions button { min-height: 44px; justify-content: center; }
  .pac-cost { grid-column: 1 / -1; margin-left: 0; }
}
</style>
