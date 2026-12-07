<template>
  <ExperimentSetup v-if="handedOff" embedded :initial-workflow="workflowId" @workflow="(id) => emit('workflow', id)" @settings="emit('settings')" />
  <div v-else ref="rootEl" class="xf" :data-form-id="uid" @keydown.esc="onEscape">
    <p class="sr-only" role="status" aria-live="polite">{{ announce }}</p>
    <div v-if="fill && (fill.changed?.length || fill.unplaced || fill.error)" class="xf-fill">
      <div v-if="fill.error" class="xf-fill-row" role="alert">
        <CircleAlert :size="15" aria-hidden="true" /><span>{{ fill.error }}</span>
        <button type="button" class="xf-x" aria-label="Dismiss" @click="fill = null"><X :size="14" aria-hidden="true" /></button>
      </div>
      <div v-if="fill.changed?.length" class="xf-fill-row">
        <Sparkles :size="15" aria-hidden="true" />
        <span>{{ fill.source === 'page' ? `Filled from ${fill.host}` : fill.source === 'model' ? 'Placed by MarketMirror' : 'Filled from your message' }}: <b>{{ fill.changed.map((k) => FIELD_LABELS[k] || k).join(', ') }}</b><template v-if="fill.dropped"> · kept the first 4 ideas</template><template v-for="n in fill.notes || []" :key="n"> · {{ n }}</template></span>
        <button v-if="fill.before" type="button" class="xf-link" @click="undoFill"><Undo2 :size="14" aria-hidden="true" />Undo</button>
        <button type="button" class="xf-x" aria-label="Dismiss" @click="fill = null"><X :size="14" aria-hidden="true" /></button>
      </div>
      <div v-if="fill.unplaced" class="xf-fill-row xf-unplaced">
        <CircleHelp :size="15" aria-hidden="true" />
        <span>Where does “<b>{{ short(fill.unplaced, 90) }}</b>” go?</span>
        <span class="xf-place">
          <button type="button" @click="placeAs('product')">One line</button>
          <button type="button" @click="placeAs('audience')">Audience</button>
          <button type="button" @click="placeAs('facts')">Details</button>
          <button type="button" @click="placeAs('idea')">An idea</button>
          <span class="xf-ai-wrap">
            <button type="button" class="xf-ai" :disabled="busy" @click="placeWithModel"><LoaderCircle v-if="placing" :size="13" class="spin" aria-hidden="true" />Let MarketMirror place it</button>
            <InfoHint label="About letting MarketMirror place it" :theme="theme">Makes one call to the model chosen in the chat, with no tools and nothing else run. The other buttons make no call.</InfoHint>
          </span>
          <button type="button" class="xf-x" aria-label="Leave it out" @click="fill.unplaced = ''"><X :size="14" aria-hidden="true" /></button>
        </span>
      </div>
    </div>

    <!-- in the review the plan table stands in for the step rows, each with its own Edit -->
    <FormStep v-for="(s, i) in STEPS" v-show="openStep !== 'review' || s.id === 'review'" :key="s.id" :index="i + 1" :title="s.title" :summary="rowSummary(s.id)"
      :open="openStep === s.id" :done="s.id !== 'review' && stepDone(s.id, form)" :has-errors="s.id !== 'review' && !!tried[s.id] && !stepDone(s.id, form)"
      @toggle="toggle(s.id)">
      <!-- 1. decision -->
      <template v-if="s.id === 'decision'">
        <DecisionPicker ref="pickerEl" v-model="form.recipe" :recipes="recipes" :class="{ filled: recent.has('recipe') }"
          @update:model-value="(id) => { edited('recipe'); id && next('decision') }" @explore="emit('explore')" />
        <p v-if="shown('decision', 'recipe')" class="xf-error" role="alert">{{ shown('decision', 'recipe') }}</p>
      </template>

      <!-- 2. product -->
      <form v-else-if="s.id === 'product'" class="xf-fields" novalidate @submit.prevent="next('product')">
        <div class="xf-field" :class="cls('product', 'name')">
          <label :for="fid('name')">Name<span class="xf-req" aria-hidden="true">*</span></label>
          <input :id="fid('name')" v-model="form.name" type="text" :maxlength="LIMITS.name" autocomplete="off" placeholder="Your product or business"
            required :aria-invalid="!!shown('product', 'name')" :aria-describedby="err('product', 'name')" @input="edited('name')" @blur="touch('name')" />
          <p v-if="shown('product', 'name')" :id="fid('name-e')" class="xf-error">{{ shown('product', 'name') }}</p>
        </div>
        <div class="xf-field" :class="cls('product', 'source_url')">
          <span class="xf-label-row"><label :for="fid('source_url')">Link <span class="xf-opt">optional</span></label>
            <InfoHint label="About reading a page or a document" :theme="theme">Read page copies the text of that public page into the form so you can check it; it contacts the website. A PDF, Markdown or text document up to 5 MB is read on this computer. Neither makes a model call.</InfoHint></span>
          <div class="xf-inline">
            <input :id="fid('source_url')" v-model.trim="form.source_url" type="url" inputmode="url" :maxlength="LIMITS.source_url" placeholder="https://your-product.com"
              :aria-invalid="!!shown('product', 'source_url')" :aria-describedby="err('product', 'source_url')" @input="edited('source_url')" @blur="touch('source_url'); normalizeUrl()" />
            <button type="button" class="xf-btn" :disabled="busy || !isWebUrl(urlValue)" @click="readPage">
              <LoaderCircle v-if="reading" :size="14" class="spin" aria-hidden="true" /><Globe v-else :size="14" aria-hidden="true" />{{ readHost === hostOf(urlValue) ? 'Read again' : 'Read page' }}
            </button>
          </div>
          <label class="xf-btn xf-file" :class="{ disabled: busy }">
            <LoaderCircle v-if="uploading" :size="14" class="spin" aria-hidden="true" /><FileUp v-else :size="14" aria-hidden="true" />Add a document
            <input type="file" accept=".pdf,.md,.txt" :disabled="busy" aria-label="Add a PDF, Markdown or text document about the product" @change="readFile" />
          </label>
          <p v-if="shown('product', 'source_url')" :id="fid('source_url-e')" class="xf-error">{{ shown('product', 'source_url') }}</p>
          <p v-else-if="isWebUrl(urlValue) && readHost !== hostOf(urlValue) && (!form.product || !form.name)" class="xf-offer">
            Fill the rest from {{ hostOf(urlValue) }}? <button type="button" class="xf-link" :disabled="busy" @click="readPage">Read it</button>
          </p>
        </div>
        <div class="xf-field" :class="cls('product', 'product')">
          <label :for="fid('product')">In one line, what is it and who is it for?<span class="xf-req" aria-hidden="true">*</span></label>
          <textarea :id="fid('product')" v-model="form.product" v-autogrow rows="2" :maxlength="LIMITS.product" placeholder="For example, a running app for beginners"
            required :aria-invalid="!!shown('product', 'product')" :aria-describedby="err('product', 'product')" @input="edited('product')" @blur="touch('product')"></textarea>
          <p v-if="shown('product', 'product')" :id="fid('product-e')" class="xf-error">{{ shown('product', 'product') }}</p>
        </div>
        <details class="xf-more" :open="needsFacts(form.recipe) || !!form.facts || recent.has('facts')">
          <summary>{{ needsFacts(form.recipe) ? (form.recipe === 'saas' ? 'Trial and billing terms' : 'Shipping, price and returns') : 'More details' }}<span v-if="!needsFacts(form.recipe)" class="xf-opt"> optional</span></summary>
          <div class="xf-field" :class="cls('product', 'facts')">
            <label :for="fid('facts')" class="sr-only">Details</label>
            <textarea :id="fid('facts')" v-model="form.facts" v-autogrow rows="3" :maxlength="LIMITS.facts" placeholder="Real features, prices and policies"
              :aria-invalid="!!shown('product', 'facts')" :aria-describedby="err('product', 'facts')" @input="edited('facts')" @blur="touch('facts')"></textarea>
            <p v-if="shown('product', 'facts')" :id="fid('facts-e')" class="xf-error">{{ shown('product', 'facts') }}</p>
          </div>
        </details>
        <div class="xf-actions"><button class="xf-primary">Continue</button></div>
      </form>

      <!-- 3. audience -->
      <form v-else-if="s.id === 'audience'" class="xf-fields" novalidate @submit.prevent="next('audience')">
        <div class="xf-field" :class="cls('audience', 'audience')">
          <label :for="fid('audience')">Who should consider this?<span class="xf-req" aria-hidden="true">*</span></label>
          <textarea :id="fid('audience')" v-model="form.audience" v-autogrow rows="1" :maxlength="LIMITS.audience - 130" placeholder="For example, beginners who want to run their first 5k"
            required :aria-invalid="!!shown('audience', 'audience')" :aria-describedby="err('audience', 'audience')" @input="edited('audience')" @blur="touch('audience')"></textarea>
          <p v-if="shown('audience', 'audience')" :id="fid('audience-e')" class="xf-error">{{ shown('audience', 'audience') }}</p>
        </div>
        <div class="xf-pair">
          <div class="xf-field" :class="cls('audience', 'country')">
            <label :for="fid('country')">Country or market<span class="xf-req" aria-hidden="true">*</span></label>
            <input :id="fid('country')" v-model="form.country" type="text" :list="fid('countries')" :maxlength="LIMITS.country" autocomplete="off" placeholder="For example, India"
              required :aria-invalid="!!shown('audience', 'country')" :aria-describedby="err('audience', 'country')" @input="edited('country')" @change="countryChanged" @blur="touch('country')" />
            <datalist :id="fid('countries')"><option v-for="c in COUNTRIES" :key="c" :value="c" /></datalist>
            <p v-if="shown('audience', 'country')" :id="fid('country-e')" class="xf-error">{{ shown('audience', 'country') }}</p>
          </div>
          <div class="xf-field" :class="cls('audience', 'region')">
            <label :for="fid('region')">City or region <span class="xf-opt">optional</span></label>
            <input :id="fid('region')" v-model="form.region" type="text" maxlength="80" autocomplete="off" placeholder="For example, Pune" @input="edited('region')" />
          </div>
        </div>
        <div class="xf-field xf-narrow" :class="cls('audience', 'language')">
          <label :for="fid('language')">Language<span class="xf-req" aria-hidden="true">*</span></label>
          <input :id="fid('language')" v-model="form.language" type="text" :list="fid('languages')" :maxlength="LIMITS.language" autocomplete="off"
            required :aria-invalid="!!shown('audience', 'language')" :aria-describedby="err('audience', 'language')" @input="edited('language'); form.auto.language = false" @blur="touch('language')" />
          <datalist :id="fid('languages')"><option v-for="l in LANGUAGES" :key="l" :value="l" /></datalist>
          <p v-if="shown('audience', 'language')" :id="fid('language-e')" class="xf-error">{{ shown('audience', 'language') }}</p>
        </div>
        <fieldset class="xf-field" :class="cls('audience', 'platform')">
          <legend>Where they see it</legend>
          <div class="xf-seg">
            <label v-for="p in PLATFORMS" :key="p.id" :class="{ on: form.platform === p.id }">
              <input v-model="form.platform" type="radio" :name="fid('platform')" :value="p.id" @change="edited('platform')" />{{ p.label }}
            </label>
          </div>
        </fieldset>
        <div class="xf-actions"><button class="xf-primary">Continue</button></div>
      </form>

      <!-- 4. ideas -->
      <form v-else-if="s.id === 'ideas'" class="xf-fields" novalidate @submit.prevent="next('ideas')">
        <p v-if="recipe.hint" class="xf-hint">{{ recipe.hint }}</p>
        <div v-for="(v, n) in form.variants" :key="v.id" class="xf-idea" :class="{ filled: recent.has('variants') }">
          <div class="xf-idea-head">
            <span class="xf-tag" aria-hidden="true">{{ 'ABCD'[n] }}</span>
            <label :for="fid(`label${n}`)" class="sr-only">Name of idea {{ 'ABCD'[n] }}</label>
            <input :id="fid(`label${n}`)" v-model="v.label" class="xf-idea-name" type="text" :maxlength="LIMITS.label" :aria-invalid="!!shown('ideas', `label${n}`)"
              :aria-describedby="err('ideas', `label${n}`)" @input="edited('variants')" @blur="touch(`label${n}`)" />
            <button v-if="form.variants.length > MIN_IDEAS" type="button" class="xf-x" :aria-label="`Remove ${v.label || `idea ${'ABCD'[n]}`}`" @click="removeIdea(n)"><Trash2 :size="15" aria-hidden="true" /></button>
          </div>
          <p v-if="shown('ideas', `label${n}`)" :id="fid(`label${n}-e`)" class="xf-error">{{ shown('ideas', `label${n}`) }}</p>
          <label :for="fid(`text${n}`)" class="sr-only">Text of {{ v.label || `idea ${'ABCD'[n]}` }}</label>
          <textarea :id="fid(`text${n}`)" v-model="v.text" v-autogrow rows="2" :maxlength="LIMITS.text" :placeholder="n ? 'The alternative' : 'Your current version'"
            :aria-invalid="!!shown('ideas', `text${n}`)" :aria-describedby="err('ideas', `text${n}`)" @input="edited('variants')" @blur="touch(`text${n}`)"></textarea>
          <p v-if="shown('ideas', `text${n}`)" :id="fid(`text${n}-e`)" class="xf-error">{{ shown('ideas', `text${n}`) }}</p>
          <p v-else-if="v.text.length > LIMITS.text * 0.8" class="xf-count">{{ v.text.length.toLocaleString('en') }} of {{ LIMITS.text.toLocaleString('en') }} characters</p>
        </div>
        <button v-if="form.variants.length < MAX_IDEAS" type="button" class="xf-btn xf-add" @click="addIdea"><Plus :size="15" aria-hidden="true" />Add another idea</button>
        <p v-else class="xf-hint">Four ideas is the most one comparison takes.</p>
        <div v-if="hasClaim(form) || form.claim_evidence" class="xf-field" :class="cls('ideas', 'claim_evidence')">
          <label :for="fid('claim_evidence')">Source for the claim<span class="xf-req" aria-hidden="true">*</span></label>
          <textarea :id="fid('claim_evidence')" v-model="form.claim_evidence" v-autogrow rows="1" :maxlength="LIMITS.claim_evidence" placeholder="Where the customer count, testimonial or guarantee comes from"
            :aria-invalid="!!shown('ideas', 'claim_evidence')" :aria-describedby="err('ideas', 'claim_evidence')" @input="edited('claim_evidence')" @blur="touch('claim_evidence')"></textarea>
          <p v-if="shown('ideas', 'claim_evidence')" :id="fid('claim_evidence-e')" class="xf-error">{{ shown('ideas', 'claim_evidence') }}</p>
        </div>
        <div class="xf-actions"><button class="xf-primary">Continue</button></div>
      </form>

      <!-- 5. size and budget -->
      <form v-else-if="s.id === 'size'" class="xf-fields" novalidate @submit.prevent="next('size')">
        <fieldset class="xf-field" :class="cls('size', 'people')">
          <legend>How many people</legend>
          <div class="xf-seg">
            <label v-for="n in PEOPLE_SIZES" :key="n" :class="{ on: Number(form.people) === n }"><input v-model.number="form.people" type="radio" :name="fid('people-r')" :value="n" @change="edited('people')" />{{ n }}</label>
            <input :id="fid('people')" v-model.number="form.people" class="xf-num" type="number" :min="LIMITS.peopleMin" :max="LIMITS.peopleMax" step="1" inputmode="numeric"
              aria-label="Number of people" :aria-invalid="!!shown('size', 'people')" :aria-describedby="err('size', 'people')" @input="edited('people')" @blur="touch('people')" />
          </div>
          <p v-if="shown('size', 'people')" :id="fid('people-e')" class="xf-error">{{ shown('size', 'people') }}</p>
        </fieldset>
        <div class="xf-pair">
          <div class="xf-field" :class="cls('size', 'spend_limit')">
            <span class="xf-label-row"><label :for="fid('spend_limit')">Spend limit in USD <span class="xf-opt">optional</span></label>
              <InfoHint label="About the spend limit" :theme="theme">A dollar limit for the whole comparison, preparing the people and comparing the ideas together, at your model's list price. The server checks what each call really used before the next one and refuses a plan that could not finish under it. Your provider bills the real amount.</InfoHint></span>
            <input :id="fid('spend_limit')" v-model.number="form.spend_limit" type="number" min="0.05" max="50" step="0.05" inputmode="decimal" placeholder="No limit"
              :aria-invalid="!!shown('size', 'spend_limit')" :aria-describedby="err('size', 'spend_limit')" @input="edited('spend_limit')" @blur="touch('spend_limit')" />
            <p v-if="shown('size', 'spend_limit')" :id="fid('spend_limit-e')" class="xf-error">{{ shown('size', 'spend_limit') }}</p>
          </div>
          <div class="xf-field" :class="cls('size', 'ad_budget')">
            <span class="xf-label-row"><label :for="fid('ad_budget')">Ad budget <span class="xf-opt">optional</span></label>
              <InfoHint label="About the ad budget" :theme="theme">Context for the plan only. Nothing is published and no ad money is spent.</InfoHint></span>
            <div class="xf-inline">
              <input :id="fid('ad_budget')" v-model.number="form.ad_budget" type="number" min="0" step="1" inputmode="decimal" placeholder="None"
                :aria-invalid="!!shown('size', 'ad_budget')" :aria-describedby="err('size', 'ad_budget')" @input="edited('ad_budget')" @blur="touch('ad_budget')" />
              <label :for="fid('currency')" class="sr-only">Currency</label>
              <select :id="fid('currency')" v-model="form.currency" class="xf-cur" @change="form.auto.currency = false; edited('currency')">
                <option v-for="c in currencies" :key="c" :value="c">{{ c }}</option>
              </select>
            </div>
            <p v-if="shown('size', 'ad_budget')" :id="fid('ad_budget-e')" class="xf-error">{{ shown('size', 'ad_budget') }}</p>
          </div>
        </div>
        <div class="xf-actions"><button class="xf-primary">Review the plan</button></div>
      </form>

      <!-- 6. review -->
      <div v-else-if="s.id === 'review'" class="xf-review">
        <template v-if="firstOpen !== 'review'">
          <p class="xf-hint">Finish <button type="button" class="xf-link" @click="openAt(firstOpen)">{{ STEPS.find((x) => x.id === firstOpen).title.toLowerCase() }}</button> to see the plan and the cost.</p>
        </template>
        <template v-else>
          <dl class="xf-plan">
            <div v-for="x in STEPS.slice(0, -1)" :key="x.id">
              <dt>{{ x.title }}</dt>
              <dd><span>{{ stepSummary(x.id, form, recipes) }}</span><button type="button" class="xf-link" :aria-label="`Edit ${x.title}`" @click="openAt(x.id)">Edit</button></dd>
            </div>
          </dl>
          <div class="xf-people">
            <UsersRound :size="18" aria-hidden="true" />
            <p><b>{{ form.people }} people</b> who match “{{ short(toWorkflowInputs(form).audience, 80) }}” in {{ form.country }} each see all {{ form.variants.length }} ideas, one at a time.
              You meet them before the ideas are shown.</p>
          </div>
          <LoadingSkeleton v-if="reviewBusy" :lines="2" label="Working out the cost" />
          <p v-else-if="alreadyRan" class="xf-offer" role="status">This comparison has already started, so it cannot change here. <button type="button" class="xf-link" @click="handedOff = true">Show its progress</button></p>
          <p v-else-if="reviewError" class="xf-error" role="alert">{{ reviewError }} <button type="button" class="xf-link" @click="prepareReview">Try again</button></p>
          <template v-else-if="quote">
            <div class="xf-cost-head"><h4>Cost</h4>
              <InfoHint label="How the cost is worked out" :theme="theme">A rough figure at {{ quote.model || 'your model' }}'s list price for typical calls. Retries can raise it to about {{ money(quote.rough_usd_high, 'USD') }}. Your provider bills the real amount. Preparing the people and comparing the ideas are approved one at a time.</InfoHint></div>
            <dl class="xf-costs">
              <div><dt>Prepare {{ form.people }} people</dt><dd>about {{ quote.estimated_calls }} calls · {{ money(quote.rough_usd, 'USD') }}</dd></div>
              <div><dt>Compare the ideas, after you meet them</dt><dd>about {{ quote.later_calls }} calls · {{ money(quote.rough_usd_later ?? round2(quote.later_calls * quote.usd_per_call), 'USD') }}</dd></div>
              <div class="xf-total"><dt>Total</dt><dd>about {{ money(quote.rough_usd_total, 'USD') }}</dd></div>
              <div v-if="form.spend_limit"><dt>Spend limit, both steps</dt><dd>{{ money(form.spend_limit, 'USD') }}<template v-if="quote.spend_needed_usd != null">, about {{ money(quote.spend_needed_usd, 'USD') }} needed</template></dd></div>
              <div><dt>Model</dt><dd>{{ quote.provider?.models?.[0]?.model || 'Not connected' }}</dd></div>
            </dl>
            <p v-if="spendTooLow(quote, form.spend_limit)" class="xf-error" role="alert">The spend limit is less than the whole comparison needs<template v-if="quote.spend_needed_usd != null"> (about {{ money(quote.spend_needed_usd, 'USD') }} on {{ quote.model || 'this model' }})</template>. It would stop partway, and finishing would mean preparing the people again. <button type="button" class="xf-link" @click="openAt('size')">Raise it, or use fewer people or ideas</button></p>
            <p v-if="!quote.provider?.configured" class="xf-offer">Connect a model to approve. <button type="button" class="xf-link" @click="emit('settings')">Open model settings</button></p>
            <p v-if="approveError" class="xf-error" role="alert">{{ approveError }}</p>
            <div class="xf-actions">
              <button type="button" class="xf-primary" :disabled="busy || !quote.provider?.configured || spendTooLow(quote, form.spend_limit)" @click="approve">
                <Check :size="15" aria-hidden="true" />Approve and prepare {{ form.people }} people · {{ money(quote.rough_usd, 'USD') }}
              </button>
            </div>
          </template>
        </template>
      </div>
    </FormStep>
  </div>
</template>

<script setup>
import { computed, defineAsyncComponent, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Check, CircleAlert, CircleHelp, FileUp, Globe, LoaderCircle, Plus, Sparkles, Trash2, Undo2, UsersRound, X } from 'lucide-vue-next'
import FormStep from './FormStep.vue'
import DecisionPicker from './DecisionPicker.vue'
import InfoHint from '../InfoHint.vue'
import LoadingSkeleton from '../LoadingSkeleton.vue'
import { api } from '../../../workspace/api.js'
import { COUNTRIES, CURRENCIES, LANGUAGES, LIMITS, PLATFORMS, isWebUrl } from '../../../workspace/setupFields.js'
import { FIELD_LABELS, MAX_IDEAS, MIN_IDEAS, applyFill, blankIdea, extractFields, findUrls } from '../../../workspace/formFill.js'
import { PEOPLE_SIZES, RECIPES, STEPS, callLimitFor, clearDraft, draftKey, emptyForm, firstOpenStep, fromWorkflowInputs, hasClaim, loadDraft, money, needsFacts, pruneOldDrafts, saveDraft, saveWorkflow, spendTooLow, stepDone, stepErrors, stepSummary, toWorkflowInputs } from '../../../workspace/experimentForm.js'
import { useChatForm } from './chatForms.js'

const ExperimentSetup = defineAsyncComponent(() => import('../../../views/Home.vue'))
// latest: this form is the newest message in the chat, so typing in the composer fills it
const props = defineProps({ chatId: { type: String, default: '' }, messageId: { type: String, default: '' }, workflow: { type: String, default: '' }, theme: { type: String, default: 'light' }, latest: { type: Boolean, default: true } })
const emit = defineEmits(['workflow', 'settings', 'explore'])

const uid = `xf${Math.random().toString(36).slice(2, 8)}`
const fid = (name) => `${uid}-${name}`
const key = computed(() => draftKey(props.chatId, props.messageId))
const rootEl = ref(null), pickerEl = ref(null)
const form = ref(emptyForm())
const recipes = ref(RECIPES)
const openStep = ref('decision')
const tried = ref({}), touched = ref({})
const fill = ref(null), recent = ref(new Set()), announce = ref('')
const busy = ref(false), reading = ref(false), uploading = ref(false), placing = ref(false), readHost = ref(''), alreadyRan = ref(false)
const workflowId = ref(props.workflow), handedOff = ref(false)
const quote = ref(null), reviewBusy = ref(false), reviewError = ref(''), approveError = ref('')
const perCall = ref(0.005)
const ready = ref(false)

const recipe = computed(() => recipes.value.find((r) => r.id === form.value.recipe) || {})
const firstOpen = computed(() => firstOpenStep(form.value))
const urlValue = computed(() => String(form.value.source_url || '').trim())
const currencies = computed(() => (form.value.currency && !CURRENCIES.includes(form.value.currency) ? [form.value.currency, ...CURRENCIES] : CURRENCIES))
const short = (s, n) => { const t = String(s || '').replace(/\s+/g, ' ').trim(); return t.length > n ? `${t.slice(0, n - 1)}…` : t }
const hostOf = (u) => { try { return new URL(u).hostname.replace(/^www\./, '') } catch { return '' } }
const round2 = (n) => Math.round(n * 100) / 100
const reduced = () => typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches

// ---- inline checks -------------------------------------------------------------------------------------------
function shown(step, field) {
  const text = stepErrors(step, form.value)[field]
  return text && (tried.value[step] || touched.value[field]) ? text : ''
}
const err = (step, field) => (shown(step, field) ? fid(`${field}-e`) : undefined)
const cls = (step, field) => ({ invalid: !!shown(step, field), filled: recent.value.has(field) })
// A field shows its message on blur only after the person typed in it; an untouched empty field waits for Continue.
// (Showing it on a plain blur moves the Continue button under the pointer and swallows the click.)
const dirty = new Set()
function touch(field) {
  const group = /^(?:text|label)\d$/.test(field) ? 'variants' : field
  // a short wait lets a click on Continue land before the message pushes the button down
  if (dirty.has(field) || dirty.has(group)) setTimeout(() => { touched.value = { ...touched.value, [field]: true } }, 180)
}
function edited(field) {
  dirty.add(field)
  if (recent.value.has(field)) { const r = new Set(recent.value); r.delete(field); recent.value = r }
}

// Long answers grow with their text up to a point, then scroll.
function grow(el) { el.style.height = 'auto'; el.style.height = `${Math.min(el.scrollHeight + 2, 320)}px` }
const vAutogrow = { mounted: grow, updated: grow }

// ---- steps ---------------------------------------------------------------------------------------------------
const NEEDS = { recipe: 'a decision', name: 'a name', product: 'a one-line description', source_url: 'a full link', facts: 'the details',
  audience: 'who it is for', country: 'a country', language: 'a language', platform: 'a channel', claim_evidence: 'a source for the claim',
  variants: 'two ideas', people: 'a number of people', spend_limit: 'a valid spend limit', ad_budget: 'a valid ad budget' }
// A collapsed row: the summary when the step is complete, what is missing once something was entered, else nothing.
function rowSummary(step) {
  if (step === 'review') return firstOpen.value === 'review' ? 'Plan, people and cost' : 'Opens when the steps above are done'
  const f = form.value
  const keys = Object.keys(stepErrors(step, f))
  if (!keys.length) return stepSummary(step, f, recipes.value)
  const started = { decision: false, product: f.name || f.product || f.source_url, audience: f.audience || f.country,
    ideas: f.variants.some((v) => v.text.trim()), size: true }[step]
  if (!started) return ''
  const needs = [...new Set(keys.map((k) => NEEDS[k] || (k.startsWith('text') ? `idea ${'ABCD'[k.slice(4)]}` : 'a name for each idea')))]
  return `Needs ${needs.join(', ')}`
}

async function openAt(step, focus = true) {
  openStep.value = step
  if (step === 'review') prepareReview()
  if (!focus) return
  await nextTick()
  const body = rootEl.value?.querySelector('.fs.open .fs-body')
  if (step === 'decision') pickerEl.value?.[0]?.focus?.() ?? pickerEl.value?.focus?.()
  else body?.querySelector('input:not([type=radio]), textarea, button')?.focus()
  body?.closest('.fs')?.scrollIntoView({ block: 'nearest', behavior: reduced() ? 'auto' : 'smooth' })
}
function toggle(step) { openStep.value === step ? (openStep.value = '') : openAt(step) }
function next(step) {
  tried.value = { ...tried.value, [step]: true }
  const errors = stepErrors(step, form.value)
  const first = Object.keys(errors)[0]
  if (first) {
    nextTick(() => requestAnimationFrame(() => focusField(first)))
    announce.value = errors[first]
    return
  }
  const order = STEPS.map((s) => s.id)
  const later = order.slice(order.indexOf(step) + 1).find((id) => id === 'review' || !stepDone(id, form.value))
  openAt(later || 'review')
}
// the element that holds a field's problem: the tile picker, the first channel, the first idea, or the input itself
function focusField(field) {
  if (field === 'recipe') return (pickerEl.value?.[0] ?? pickerEl.value)?.focus?.()
  if (field === 'platform') return rootEl.value?.querySelector(`input[name="${fid('platform')}"]`)?.focus()
  document.getElementById(fid(field === 'variants' ? 'text0' : field))?.focus()
}
// Escape: first the message bar, then the open step (focus returns to its heading)
function onEscape(event) {
  if (event.defaultPrevented) return
  if (fill.value) { fill.value = null; event.preventDefault(); return }
  if (!openStep.value) return
  const head = rootEl.value?.querySelector('.fs.open .fs-head button')
  openStep.value = ''
  event.preventDefault()
  nextTick(() => head?.focus())
}
function addIdea() {
  if (form.value.variants.length >= MAX_IDEAS) return
  form.value.variants.push(blankIdea(form.value.variants.length))
  nextTick(() => document.getElementById(fid(`text${form.value.variants.length - 1}`))?.focus())
}
function removeIdea(n) {
  const removed = form.value.variants[n]
  form.value.variants.splice(n, 1)
  // ids follow position; default names follow their letter
  form.value.variants = form.value.variants.map((v, i) => ({ ...v, id: `v${i + 1}`, label: /^Version [A-D]$/.test(v.label) ? `Version ${'ABCD'[i]}` : v.label }))
  announce.value = `Removed ${removed.label || 'an idea'}.`
  nextTick(() => document.getElementById(fid(`text${Math.max(0, n - 1)}`))?.focus())
}
function normalizeUrl() {
  const u = urlValue.value
  if (u && !/^https?:\/\//i.test(u)) { const found = findUrls(u)[0]; if (found) form.value.source_url = found.url }
}
function countryChanged() {
  // a smart default: the language and currency follow the market until the person picks them
  const { form: nextForm } = applyFill(form.value, { country: form.value.country.trim() })
  form.value.language = nextForm.language
  form.value.currency = nextForm.currency
}

// ---- filling from text, a page or one model call -------------------------------------------------------------
function applyFound(found, source, extra = {}) {
  const before = JSON.parse(JSON.stringify(form.value))
  const { form: nextForm, changed, dropped, notes } = applyFill(form.value, found)
  form.value = nextForm
  recent.value = new Set(changed)
  fill.value = { source, before, changed, dropped, notes, unplaced: found.unplaced || '', ...extra }
  if (changed.includes('source_url')) readHost.value = ''
  announce.value = changed.length ? `Filled ${changed.map((k) => FIELD_LABELS[k] || k).join(', ')}. Undo is available.` : found.unplaced ? 'Choose where that text goes.' : ''
  const target = firstOpenStep(form.value)
  if (changed.length && (openStep.value === '' || stepDone(openStep.value, form.value) || openStep.value === 'decision')) openAt(target, false)
  nextTick(() => (rootEl.value?.querySelector('.fs.open') || rootEl.value)?.scrollIntoView({ block: 'nearest', behavior: reduced() ? 'auto' : 'smooth' }))
  return changed
}
function fillFromText(text) {
  const found = extractFields(text)
  if (!Object.keys(found).length) return false
  applyFound(found, 'message', { text })
  return true
}
function undoFill() {
  if (!fill.value?.before) return
  form.value = fill.value.before
  recent.value = new Set()
  fill.value = null
  announce.value = 'Undone.'
}
function placeAs(where) {
  const text = fill.value?.unplaced
  if (!text) return
  const f = form.value
  if (where === 'idea') {
    const empty = f.variants.findIndex((v) => !v.text.trim())
    if (empty >= 0) f.variants[empty].text = text
    else if (f.variants.length < MAX_IDEAS) f.variants.push({ ...blankIdea(f.variants.length), text })
  } else if (where === 'facts') f.facts = [f.facts, text].filter(Boolean).join('\n')
  else f[where] = f[where] && where === 'audience' ? `${f[where]}, ${text}` : text
  const field = where === 'idea' ? 'variants' : where
  recent.value = new Set([...recent.value, field])
  fill.value = { ...fill.value, unplaced: '', changed: [...new Set([...(fill.value.changed || []), field])] }
}
async function readPage() {
  const url = urlValue.value
  if (!isWebUrl(url) || busy.value) return
  busy.value = true; reading.value = true
  try {
    const page = await api('/api/workflows/source', { method: 'POST', body: { url } })
    const title = String(page.title || '').split(/\s[|\-–—:·]\s/)[0].trim().slice(0, 80)
    const line = String(page.description || page.h1 || '').trim().slice(0, 300)
    const found = {}
    if (!form.value.name && title) found.name = title
    if (!form.value.product && line) found.product = line
    const before = JSON.parse(JSON.stringify(form.value))
    applyFound(found, 'page', { host: hostOf(url) })
    if (!form.value.facts && page.text) {
      form.value.facts = String(page.text).trim().slice(0, 6000)
      fill.value = { ...fill.value, before, changed: [...fill.value.changed, 'facts'] }
      recent.value = new Set([...recent.value, 'facts'])
    }
    readHost.value = hostOf(url)
  } catch (e) {
    alertText(e.message || 'Could not read that page. Paste the details instead.')
  } finally { busy.value = false; reading.value = false }
}
async function readFile(event) {
  const file = event.target.files?.[0]
  event.target.value = ''
  if (!file || busy.value) return
  busy.value = true; uploading.value = true
  try {
    const data = new FormData()
    data.append('file', file)
    const doc = await api('/api/workflows/source', { method: 'POST', body: data })
    const text = String(doc.text || '').trim()
    if (!text) { alertText(`${file.name} has no text to read. Paste the details instead.`); return }
    const before = JSON.parse(JSON.stringify(form.value))
    form.value.facts = [form.value.facts, text].filter(Boolean).join('\n\n').slice(0, LIMITS.facts)
    recent.value = new Set(['facts'])
    fill.value = { source: 'page', host: file.name, before, changed: ['facts'], unplaced: '' }
    announce.value = `Added the text of ${file.name} to the details. Undo is available.`
  } catch (e) {
    alertText(e.message || 'Could not read that document. Paste its text instead.')
  } finally { busy.value = false; uploading.value = false }
}
function alertText(text) { announce.value = text; fill.value = { source: 'error', before: null, changed: [], unplaced: '', error: text } }
// The local reader could not place this. On request only: one model call with no tools (POST /api/workflows/extract),
// on the model chosen in the chat.
async function placeWithModel() {
  const text = fill.value?.unplaced
  if (!text || busy.value) return
  busy.value = true; placing.value = true
  try {
    const model = chatForms?.model?.value || undefined
    const reply = await api('/api/workflows/extract', { method: 'POST', body: { text: text.slice(0, 2000), ...(model ? { model } : {}) } })
    const data = reply?.fields || {}
    const str = (v, n = 400) => (typeof v === 'string' && v.trim() ? v.trim().slice(0, n) : undefined)
    const found = {
      name: str(data.name, 120), product: str(data.product), audience: str(data.audience), country: str(data.country, 120), region: str(data.city, 80),
      language: str(data.language, 80), people: Number.isInteger(data.people) && data.people > 0 ? data.people : undefined,
      variants: Array.isArray(data.ideas) ? data.ideas.map((x) => str(x, 2000)).filter(Boolean) : undefined
    }
    Object.keys(found).forEach((k) => found[k] === undefined && delete found[k])
    const details = str(data.details, 4000)
    const changed = applyFound(found, 'model')
    if (details) { form.value.facts = [form.value.facts, details].filter(Boolean).join('\n'); fill.value.changed = [...changed, 'facts'] }
    if (!changed.length && !details) alertText('MarketMirror could not place that either. Pick a field for it, or leave it out.')
  } catch (e) {
    alertText(e.message || 'Could not reach the model. Pick a field for it instead.')
  } finally { busy.value = false; placing.value = false }
}

// ---- review and approval -------------------------------------------------------------------------------------
let reviewTicket = 0
async function prepareReview() {
  quote.value = null; reviewError.value = ''; approveError.value = ''; alreadyRan.value = false
  if (firstOpenStep(form.value) !== 'review') return
  const ticket = ++reviewTicket
  reviewBusy.value = true
  try {
    const inputs = toWorkflowInputs(form.value)
    // a failed save never falls through to a second, separately paid comparison (see saveWorkflow)
    const saved = await saveWorkflow(api, workflowId.value, inputs)
    if (saved.alreadyRan) { if (ticket === reviewTicket) alreadyRan.value = true; return }
    const record = saved.record
    if (ticket !== reviewTicket) return
    if (record.id !== workflowId.value) { workflowId.value = record.id; emit('workflow', record.id) }
    const q = await api(`/api/workflows/${record.id}/estimate`, { method: 'POST', body: { phase: 'prepare' } })
    if (ticket !== reviewTicket) return
    quote.value = q
    if (q.usd_per_call) perCall.value = q.usd_per_call
  } catch (e) {
    if (ticket === reviewTicket) reviewError.value = e.message || 'Could not work out the cost. Try again.'
  } finally { if (ticket === reviewTicket) reviewBusy.value = false }
}
async function approve() {
  if (!quote.value || busy.value) return
  busy.value = true; approveError.value = ''
  try {
    await api(`/api/workflows/${workflowId.value}/approve`, { method: 'POST', body: {
      approved: true, phase: 'prepare', digest: quote.value.digest, call_limit: callLimitFor(quote.value, form.value.spend_limit), retry: false } })
    clearDraft(key.value)
    handedOff.value = true
  } catch (e) {
    approveError.value = e.message || 'Could not start. Review the plan again.'
  } finally { busy.value = false }
}

// ---- drafts and loading --------------------------------------------------------------------------------------
let saveTimer = null
watch([form, openStep], () => {
  if (!ready.value || handedOff.value) return
  clearTimeout(saveTimer)
  saveTimer = setTimeout(() => saveDraft(key.value, { form: form.value, open: openStep.value, workflow: workflowId.value }), 250)
}, { deep: true })
onBeforeUnmount(() => clearTimeout(saveTimer))
// any change after the cost was shown asks for a fresh estimate
watch(form, () => { if (openStep.value === 'review' && quote.value && !reviewBusy.value) { quote.value = null; prepareReview() } }, { deep: true })

onMounted(async () => {
  pruneOldDrafts()
  const draft = loadDraft(key.value)
  if (draft) {
    form.value = { ...emptyForm(), ...draft.form, auto: { language: true, currency: true, ...(draft.form.auto || {}) } }
    openStep.value = draft.open ?? firstOpenStep(form.value)
    if (draft.workflow && !workflowId.value) workflowId.value = draft.workflow
  }
  ready.value = true
  try {
    const meta = await api('/api/workflows/meta')
    if (Array.isArray(meta?.recipes) && meta.recipes.length) recipes.value = meta.recipes
  } catch { /* the built-in list stays */ }
  if (workflowId.value) {
    try {
      const record = await api(`/api/workflows/${workflowId.value}`)
      if (Object.keys(record.stages || {}).length) { handedOff.value = true; return }
      if (!draft) { form.value = fromWorkflowInputs(record.inputs); openStep.value = firstOpenStep(form.value) }
    } catch { /* a missing draft starts fresh */ }
  }
  if (openStep.value === 'review') prepareReview()
})

const { forms: chatForms } = useChatForm({ id: uid, label: 'experiment', fill: fillFromText },
  { enabled: () => !handedOff.value, latest: () => props.latest, root: rootEl })
</script>

<style scoped>
.xf { position: relative; }
.sr-only { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
.xf-fill { position: sticky; top: 0; z-index: 3; border-bottom: 1px solid var(--line); background: color-mix(in srgb, var(--accent) 7%, var(--panel)); box-shadow: 0 6px 14px -12px rgb(0 0 0 / 35%); }
.xf-fill-row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; padding: 10px 16px; font-size: 13px; line-height: 1.45; }
.xf-fill-row > svg { color: var(--accent); flex-shrink: 0; }
.xf-fill-row > span:first-of-type { flex: 1; min-width: 180px; overflow-wrap: anywhere; }
.xf-unplaced { border-top: 1px dashed var(--line); }
.xf-place { display: flex; flex-wrap: wrap; gap: 6px; flex-basis: 100%; padding-left: 23px; }
.xf-place button { border: 1px solid var(--line); background: var(--panel); color: var(--text); border-radius: 999px; padding: 5px 11px; font: inherit; font-size: 12.5px; cursor: pointer; min-height: 32px; display: inline-flex; align-items: center; gap: 6px; }
.xf-place button:hover { border-color: var(--accent); }
.xf-ai-wrap { display: inline-flex; align-items: center; gap: 2px; }
.xf-file { position: relative; justify-self: start; }
.xf-file input { position: absolute; inset: 0; opacity: 0; cursor: pointer; width: 100%; }
.xf-file:focus-within { outline: 2px solid var(--accent); outline-offset: 2px; }
.xf-file.disabled { opacity: .55; }
.xf-link { display: inline-flex; align-items: center; gap: 4px; border: 0; background: transparent; color: var(--accent); font: inherit; font-weight: 600; cursor: pointer; padding: 4px 6px; border-radius: 6px; min-height: 28px; }
.xf-link:hover { background: var(--panel-2); }
.xf-x { display: inline-grid; place-items: center; width: 32px; height: 32px; border: 0; border-radius: 8px; background: transparent; color: var(--muted); cursor: pointer; flex-shrink: 0; }
.xf-x:hover { background: var(--panel-2); color: var(--text); }
:is(.xf-link, .xf-x, .xf-place button, .xf-btn, .xf-primary):focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.xf-fields { display: grid; gap: 14px; }
.xf-field { display: grid; gap: 6px; min-width: 0; border: 0; margin: 0; padding: 0; }
.xf-field > label, .xf-field > legend, .xf-label-row label { font-size: 13px; font-weight: 600; color: var(--text); padding: 0; }
.xf-label-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.xf-req { color: var(--no, #b42318); margin-left: 2px; }
.xf-opt { font-weight: 400; color: var(--muted); }
.xf-field input:not([type=radio]), .xf-field textarea, .xf-field select, .xf-idea input, .xf-idea textarea {
  width: 100%; box-sizing: border-box; border: 1px solid var(--line); border-radius: 9px; background: var(--bg); color: var(--text); font: inherit; font-size: 14px; padding: 9px 11px; min-height: 40px; }
.xf-field textarea, .xf-idea textarea { resize: vertical; line-height: 1.45; overflow-wrap: anywhere; }
:is(.xf-field, .xf-idea) :is(input, textarea, select):focus { outline: 2px solid var(--accent); outline-offset: 0; border-color: var(--accent); }
.xf-field.invalid :is(input, textarea, select), .xf-idea [aria-invalid=true] { border-color: var(--no, #b42318); }
.filled :is(input:not([type=radio]), textarea), .xf-idea.filled textarea, .filled.dp { background: color-mix(in srgb, var(--accent) 8%, var(--bg)); border-color: color-mix(in srgb, var(--accent) 55%, var(--line)); }
.filled :is(input, textarea) { animation: xf-glow 1.2s ease-out 1; }
@keyframes xf-glow { from { box-shadow: 0 0 0 4px color-mix(in srgb, var(--accent) 30%, transparent); } to { box-shadow: 0 0 0 0 transparent; } }
.xf-error { margin: 0; font-size: 12.5px; color: var(--no, #b42318); }
.xf-hint, .xf-count { margin: 0; font-size: 13px; color: var(--muted); }
.xf-offer { margin: 0; font-size: 13px; color: var(--text); display: flex; align-items: center; flex-wrap: wrap; gap: 4px; }
.xf-inline { display: flex; gap: 8px; align-items: stretch; }
.xf-inline input { flex: 1; min-width: 0; }
.xf-pair { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.xf-narrow { max-width: 260px; }
.xf-cur { width: auto !important; flex: 0 0 auto; }
.xf-btn { display: inline-flex; align-items: center; gap: 6px; border: 1px solid var(--line); border-radius: 9px; background: var(--panel); color: var(--text); font: inherit; font-size: 13px; font-weight: 600; padding: 0 12px; min-height: 40px; cursor: pointer; white-space: nowrap; }
.xf-btn:disabled { opacity: .55; cursor: not-allowed; }
.xf-add { justify-self: start; }
.xf-more summary { cursor: pointer; font-size: 13px; font-weight: 600; padding: 4px 0; min-height: 28px; }
.xf-more .xf-field { margin-top: 8px; }
.xf-seg { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.xf-seg label { position: relative; display: inline-flex; align-items: center; border: 1px solid var(--line); border-radius: 999px; padding: 6px 13px; font-size: 13px; cursor: pointer; min-height: 34px; background: var(--panel); }
.xf-seg label.on { border-color: var(--accent); background: color-mix(in srgb, var(--accent) 12%, var(--panel)); font-weight: 600; }
.xf-seg input[type=radio] { position: absolute; opacity: 0; inset: 0; margin: 0; cursor: pointer; }
.xf-seg label:has(input:focus-visible) { outline: 2px solid var(--accent); outline-offset: 2px; }
.xf-num { width: 84px !important; }
.xf-idea { display: grid; gap: 6px; padding: 10px; border: 1px solid var(--line); border-radius: 12px; background: var(--panel); }
.xf-idea-head { display: flex; align-items: center; gap: 8px; }
.xf-tag { display: grid; place-items: center; width: 26px; height: 26px; border-radius: 7px; background: var(--accent); color: var(--bg); font-size: 12px; font-weight: 700; flex-shrink: 0; }
.xf-idea-name { max-width: 240px; min-height: 34px !important; padding: 5px 9px !important; font-weight: 600; }
.xf-actions { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.xf-primary { display: inline-flex; align-items: center; gap: 6px; border: 0; border-radius: 10px; background: var(--accent); color: var(--bg); font: inherit; font-size: 14px; font-weight: 600; padding: 0 16px; min-height: 40px; cursor: pointer; }
.xf-primary:disabled { opacity: .5; cursor: not-allowed; }
.xf-approve-note { font-size: 13px; color: var(--muted); }
.xf-review { display: grid; gap: 14px; }
.xf-plan { margin: 0; display: grid; gap: 0; border: 1px solid var(--line); border-radius: 12px; overflow: hidden; }
.xf-plan > div { display: grid; grid-template-columns: 150px 1fr; gap: 10px; padding: 8px 12px; border-top: 1px solid var(--line); align-items: center; }
.xf-plan > div:first-child { border-top: 0; }
.xf-plan dt { font-size: 13px; color: var(--muted); }
.xf-plan dd { margin: 0; display: flex; align-items: center; justify-content: space-between; gap: 8px; font-size: 13.5px; min-width: 0; }
.xf-plan dd span { overflow-wrap: anywhere; }
.xf-people { display: flex; gap: 10px; align-items: flex-start; padding: 12px; border-radius: 12px; background: var(--panel-2); font-size: 13.5px; line-height: 1.5; }
.xf-people svg { color: var(--accent); flex-shrink: 0; margin-top: 2px; }
.xf-people p { margin: 0; overflow-wrap: anywhere; }
.xf-cost-head { display: flex; align-items: center; justify-content: space-between; }
.xf-cost-head h4 { margin: 0; font-size: 14px; }
.xf-costs { margin: 0; display: grid; gap: 6px; }
.xf-costs > div { display: flex; justify-content: space-between; gap: 12px; font-size: 13.5px; }
.xf-costs dt { color: var(--muted); }
.xf-costs dd { margin: 0; text-align: right; font-variant-numeric: tabular-nums; }
.xf-total { border-top: 1px solid var(--line); padding-top: 6px; font-weight: 600; }
.xf-total dt { color: var(--text); }
.spin { animation: xf-spin 1s linear infinite; }
@keyframes xf-spin { to { transform: rotate(360deg); } }
@media (max-width: 560px) {
  .xf-pair { grid-template-columns: 1fr; }
  .xf-narrow { max-width: none; }
  .xf-plan > div { grid-template-columns: 1fr; gap: 2px; }
  .xf-costs > div { flex-direction: column; gap: 0; }
  .xf-costs dd { text-align: left; }
  .xf-inline { flex-wrap: wrap; }
  .xf-place { padding-left: 0; }
  .xf-review .xf-primary { width: 100%; justify-content: center; padding: 10px 14px; }
}
@media (prefers-reduced-motion: reduce) { .filled :is(input, textarea) { animation: none; } .spin { animation: none; } }
</style>
