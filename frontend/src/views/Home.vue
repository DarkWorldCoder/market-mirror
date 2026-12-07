<template>
  <div class="workflow-app" :class="{ embedded, 'in-shell': inShell, 'ws-light': inShell }">
    <a v-if="standalone" class="skip-link" href="#workspace">Skip to content</a>
    <header v-if="standalone" class="app-header">
      <RouterLink to="/" class="brand" @click="home" aria-label="MarketMirror home">
        <MarketMirrorLogo class="home-brand-mark" :size="28" />
        <span>MarketMirror</span><span class="home-app-tag">Workspace</span>
      </RouterLink>
      <nav aria-label="Main navigation">
        <a href="https://darkworldcoder.github.io/market-mirror/" target="_blank" rel="noopener noreferrer">Website</a>
        <RouterLink to="/workspace">Dashboard</RouterLink
        ><a :href="demo" target="_blank" rel="noopener noreferrer">Saved demo</a
        ><a
          :href="settings"
          target="_blank"
          rel="noopener noreferrer"
          @click="openSettings"
          >Model settings</a
        ><a
          href="https://github.com/DarkWorldCoder/market-mirror"
          target="_blank"
          rel="noopener noreferrer"
          >GitHub</a
        >
      </nav>
    </header>
    <component :is="standalone ? 'main' : 'div'" :id="standalone ? 'workspace' : undefined" class="app-main">
      <p v-if="error" ref="errorNotice" class="notice error" role="alert" tabindex="-1">
        {{ error }}
        <button class="text-button" @click="dismissError">Dismiss</button>
      </p>
      <p v-if="message" class="notice" role="status">{{ message }}</p>
      <p v-if="!token" class="notice">
        Open this workspace with <code>./mm app</code> to connect securely to
        your local projects. The saved demo needs no provider.
      </p>
      <p v-if="settingsOpened" class="notice">
        Finished connecting a model?
        <button class="text-button" @click="refreshConnection">
          Refresh connection status
        </button>
      </p>

      <template v-if="screen === 'home'">
        <section v-if="!embedded" class="welcome" aria-labelledby="home-title">
          <div class="welcome-copy">
            <p class="local-label"><span aria-hidden="true"></span>Your local market rehearsal</p>
            <h1 id="home-title">Rehearse your<br />next move.</h1>
            <p class="welcome-subtitle">Before you go to market.</p>
            <p class="intro">Test ads, pricing and pitches with AI-simulated buyers. Explore their objections and decide what to test with real people.</p>
            <div class="actions">
              <RouterLink class="primary" to="/workspace"><LayoutDashboard :size="16" aria-hidden="true" />Open workspace</RouterLink>
              <button class="secondary" @click="begin('ads')"><Split :size="16" aria-hidden="true" />Compare two ideas</button>
            </div>
            <a class="home-demo-link" :href="demo" target="_blank" rel="noopener noreferrer">Explore the saved demo <ArrowUpRight :size="14" aria-hidden="true" /></a>
            <p class="small-note home-evidence-note">Simulated buyers. Inspectable results. Your real-world test comes next.</p>
          </div>
          <div class="rehearsal-preview" role="group" aria-label="Illustrative workflow showing product context, a simulated audience, and a saved decision report">
            <div class="preview-topline"><span><MarketMirrorLogo class="preview-mark" :size="20" />Inside a market rehearsal</span><span class="preview-label">Workflow preview</span></div>
            <div class="preview-brief"><span class="preview-icon"><FileText :size="18" aria-hidden="true" /></span><div><strong>Your product, in context</strong><p>Brief · Research · Two ideas</p></div><span class="preview-source-label">Start here</span></div>
            <div class="preview-connection" aria-hidden="true"></div>
            <div class="preview-audience">
              <div class="preview-person person-one"><UserRound :size="19" aria-hidden="true" /><span>Needs clarity</span></div>
              <div class="preview-person person-two"><UserRound :size="19" aria-hidden="true" /><span>Questions the price</span></div>
              <div class="preview-person person-three"><UserRound :size="19" aria-hidden="true" /><span>Looks for proof</span></div>
              <div class="preview-audience-label">A simulated audience with different points of view</div>
            </div>
            <div class="preview-connection" aria-hidden="true"></div>
            <div class="preview-report"><span class="preview-icon"><ChartNoAxesCombined :size="18" aria-hidden="true" /></span><div><strong>A direction you can inspect</strong><p>Responses, objections and a saved report</p></div><Files :size="17" aria-hidden="true" /></div>
            <div class="preview-bottomline"><span class="preview-check"><Check :size="13" aria-hidden="true" /></span>Choose the next experiment with real buyers.</div>
          </div>
        </section>
        <section v-if="!embedded" class="home-pathways" aria-label="Explore your workspace">
          <RouterLink to="/workspace/skills"><span class="home-pathway-icon"><Shapes :size="19" aria-hidden="true" /></span><div><strong>Choose a test</strong><span>Research, pricing, campaigns and sales</span></div><ChevronRight :size="16" aria-hidden="true" /></RouterLink>
          <RouterLink to="/workspace"><span class="home-pathway-icon"><UsersRound :size="19" aria-hidden="true" /></span><div><strong>Explore your audience</strong><span>Personas, market maps and activity</span></div><ChevronRight :size="16" aria-hidden="true" /></RouterLink>
          <RouterLink to="/workspace/reports"><span class="home-pathway-icon"><Files :size="19" aria-hidden="true" /></span><div><strong>Follow the evidence</strong><span>Every saved run, report and response</span></div><ChevronRight :size="16" aria-hidden="true" /></RouterLink>
        </section>
        <section>
          <div class="section-heading">
            <h2>What are you deciding?</h2>
            <RouterLink class="home-all-skills" to="/workspace/skills">Explore all skills <ArrowUpRight :size="14" aria-hidden="true" /></RouterLink>
          </div>
          <div
            v-for="group in recipeGroups"
            :key="group.name"
            class="recipe-group"
          >
            <h3 class="recipe-group-name">{{ group.name }}</h3>
            <div class="recipes-grid">
              <button
                v-for="recipe in group.recipes"
                :key="recipe.id"
                class="recipe"
                @click="begin(recipe.id)"
              >
                <span class="recipe-symbol" aria-hidden="true">{{
                  symbols[recipe.id]
                }}</span
                ><strong>{{ recipe.name }}</strong
                ><span>{{ recipe.question }}</span
                ><span class="recipe-arrow" aria-hidden="true">↗</span>
              </button>
            </div>
          </div>
        </section>
        <section class="recent">
          <div class="section-heading">
            <h2>Recent comparisons</h2>
            <RouterLink to="/workspace/reports">All saved reports</RouterLink>
          </div>
          <p v-if="!recent.length" class="empty-state">
            Start a comparison above. Your drafts and completed tests will
            appear here.
          </p>
          <RouterLink
            v-for="item in recent"
            :key="item.id"
            :to="embedded ? route.fullPath : `/workflows/${item.id}`"
            class="recent-row"
            @click.capture="embedded && ($event.preventDefault(), action(() => load(item.id)), emit('workflow', item.id))"
            ><div>
              <strong>{{ item.inputs.name || 'Untitled comparison' }}</strong
              ><span
                >{{ item.inputs.country || 'Draft' }} · Revision
                {{ item.revision }}</span
              >
            </div>
            <span>{{ statusLabel(item) }}</span
            ><span aria-hidden="true">↗</span></RouterLink
          >
        </section>
      </template>

      <template v-else>
        <div class="workspace-heading">
          <button class="text-button" @click="home">← All comparisons</button
          ><span>{{
            record
              ? `Revision ${record.revision} · Saved locally`
              : 'New comparison'
          }}</span>
        </div>
        <ol class="stepper" aria-label="Comparison progress">
          <li
            v-for="(label, index) in steps"
            :key="label"
            :class="{ current: stepIndex === index, done: stepIndex > index }"
            :aria-current="stepIndex === index ? 'step' : undefined"
          >
            <span>{{ index + 1 }}</span
            >{{ label }}
          </li>
        </ol>
        <div class="workspace-layout">
          <section class="editor">
            <div class="editor-heading">
              <p>{{ recipe.name }}</p>
              <h1 tabindex="-1">
                {{
                  screen === 'brief'
                    ? 'Tell us what is true.'
                    : screen === 'variants'
                      ? 'Put your ideas side by side.'
                      : results
                        ? 'A direction to investigate.'
                        : 'Review before model calls.'
                }}
              </h1>
            </div>
            <form
              v-if="screen === 'brief' && embedded"
              class="lean-form"
              novalidate
              @submit.prevent="submitBrief"
            >
              <div class="lean-field" :class="{ invalid: shown('brief', 'name') }">
                <label :for="fid('name')">Product name<span class="required-mark" aria-hidden="true">*</span></label>
                <input :id="fid('name')" v-model="inputs.name" type="text" required :maxlength="LIMITS.name" autocomplete="off"
                  placeholder="Your product or business" :aria-invalid="!!shown('brief', 'name')"
                  :aria-describedby="shown('brief', 'name') ? fid('name-error') : undefined" @blur="touch('name')" />
                <p v-if="shown('brief', 'name')" :id="fid('name-error')" class="field-error">{{ shown('brief', 'name') }}</p>
              </div>
              <div class="lean-field" :class="{ invalid: shown('brief', 'product') }">
                <label :for="fid('product')">What does it do, and for whom?<span class="required-mark" aria-hidden="true">*</span></label>
                <textarea :id="fid('product')" v-model="inputs.product" v-autogrow rows="2" required :maxlength="LIMITS.product"
                  placeholder="Plain words. Include the actual price if it matters." :aria-invalid="!!shown('brief', 'product')"
                  :aria-describedby="describedBy(fid('product-count'), pasteNotes.product && fid('product-paste'), shown('brief', 'product') && fid('product-error'))"
                  @paste="onPaste('product', LIMITS.product, $event)" @input="clearPaste('product', $event)" @blur="touch('product')"></textarea>
                <p :id="fid('product-count')" class="field-count">{{ charCount(inputs.product, LIMITS.product) }}</p>
                <p v-if="pasteNotes.product" :id="fid('product-paste')" class="field-count" role="status">{{ pasteNotes.product }}</p>
                <p v-if="shown('brief', 'product')" :id="fid('product-error')" class="field-error">{{ shown('brief', 'product') }}</p>
              </div>
              <div class="lean-field" :class="{ invalid: shown('brief', 'source_url') }">
                <label :for="fid('source_url')">Product page <span class="optional-mark">optional</span></label>
                <div class="lean-inline">
                  <input :id="fid('source_url')" v-model.trim="inputs.source_url" type="url" inputmode="url" :maxlength="LIMITS.source_url"
                    placeholder="https://your-product.com" :aria-invalid="!!shown('brief', 'source_url')"
                    :aria-describedby="shown('brief', 'source_url') ? fid('source_url-error') : undefined" @blur="touch('source_url')" />
                  <button class="secondary" type="button" :disabled="busy || !isWebUrl(inputs.source_url)" @click="readUrl">Read page</button>
                </div>
                <p v-if="shown('brief', 'source_url')" :id="fid('source_url-error')" class="field-error">{{ shown('brief', 'source_url') }}</p>
              </div>
              <div class="lean-field">
                <label :for="fid('file')">Or a document <span class="optional-mark">PDF, Markdown or text</span></label>
                <input :id="fid('file')" type="file" accept=".pdf,.md,.txt" @change="readFile" />
              </div>
              <div class="lean-field" :class="{ invalid: shown('brief', 'facts') }">
                <label :for="fid('facts')">Verified details and policies
                  <span class="optional-mark">{{ ['saas', 'ecommerce'].includes(inputs.recipe) ? 'billing, shipping or returns' : 'optional' }}</span></label>
                <textarea :id="fid('facts')" v-model="inputs.facts" v-autogrow rows="3" :maxlength="LIMITS.facts"
                  placeholder="Actual features, prices and policies" :aria-invalid="!!shown('brief', 'facts')"
                  :aria-describedby="describedBy(fid('facts-count'), pasteNotes.facts && fid('facts-paste'))"
                  @paste="onPaste('facts', LIMITS.facts, $event)" @input="clearPaste('facts', $event)" @blur="touch('facts')"></textarea>
                <p :id="fid('facts-count')" class="field-count">{{ charCount(inputs.facts, LIMITS.facts) }}</p>
                <p v-if="pasteNotes.facts" :id="fid('facts-paste')" class="field-count" role="status">{{ pasteNotes.facts }}</p>
                <p v-if="shown('brief', 'facts')" class="field-error">{{ shown('brief', 'facts') }}</p>
              </div>
              <div class="actions">
                <button class="primary" :disabled="busy">Continue to ideas</button>
                <button class="secondary" type="button" :disabled="busy" @click="saveDraft">Save draft</button>
              </div>
              <p class="lean-note">Saved on this computer. Paid steps ask first.</p>
            </form>
            <form
              v-if="screen === 'variants' && embedded"
              class="lean-form"
              novalidate
              @submit.prevent="submitIdeas"
            >
              <div class="variants-grid">
                <div v-for="(variant, index) in inputs.variants" :key="variant.id" class="variant-editor">
                  <div class="lean-field" :class="{ invalid: shown('ideas', `label${index}`) }">
                    <label :for="fid(`label${index}`)"><span class="version-tag">{{ 'ABCD'[index] }}</span> Version name<span class="required-mark" aria-hidden="true">*</span></label>
                    <input :id="fid(`label${index}`)" v-model="variant.label" type="text" required :maxlength="LIMITS.label"
                      :aria-invalid="!!shown('ideas', `label${index}`)" @blur="touch(`label${index}`)" />
                    <p v-if="shown('ideas', `label${index}`)" class="field-error">{{ shown('ideas', `label${index}`) }}</p>
                  </div>
                  <div class="lean-field" :class="{ invalid: shown('ideas', `text${index}`) }">
                    <label :for="fid(`text${index}`)">Message<span class="required-mark" aria-hidden="true">*</span></label>
                    <textarea :id="fid(`text${index}`)" v-model="variant.text" v-autogrow rows="4" required :maxlength="LIMITS.text"
                      :placeholder="index ? 'The alternative version' : 'Your current version'" :aria-invalid="!!shown('ideas', `text${index}`)"
                      :aria-describedby="describedBy(fid(`text${index}-count`), pasteNotes[`text${index}`] && fid(`text${index}-paste`), shown('ideas', `text${index}`) && fid(`text${index}-error`), index === 0 && recipe.hint && fid('hint'))"
                      @paste="onPaste(`text${index}`, LIMITS.text, $event)" @input="clearPaste(`text${index}`, $event)" @blur="touch(`text${index}`)"></textarea>
                    <p :id="fid(`text${index}-count`)" class="field-count">{{ charCount(variant.text, LIMITS.text) }}</p>
                    <p v-if="pasteNotes[`text${index}`]" :id="fid(`text${index}-paste`)" class="field-count" role="status">{{ pasteNotes[`text${index}`] }}</p>
                    <p v-if="shown('ideas', `text${index}`)" :id="fid(`text${index}-error`)" class="field-error">{{ shown('ideas', `text${index}`) }}</p>
                  </div>
                </div>
              </div>
              <p v-if="recipe.hint" :id="fid('hint')" class="field-hint">{{ recipe.hint }}</p>
              <div class="lean-field" :class="{ invalid: shown('ideas', 'audience') }">
                <label :for="fid('audience')">Who should consider this?<span class="required-mark" aria-hidden="true">*</span></label>
                <textarea :id="fid('audience')" v-model="inputs.audience" v-autogrow rows="1" required :maxlength="LIMITS.audience"
                  placeholder="For example, busy parents looking for home workouts" :aria-invalid="!!shown('ideas', 'audience')"
                  @blur="touch('audience')"></textarea>
                <p v-if="shown('ideas', 'audience')" class="field-error">{{ shown('ideas', 'audience') }}</p>
              </div>
              <div class="field-pair">
                <div class="lean-field" :class="{ invalid: shown('ideas', 'country') }">
                  <label :for="fid('country')">Country or market<span class="required-mark" aria-hidden="true">*</span></label>
                  <select :id="fid('country')" :value="countryChoice" required :aria-invalid="!!shown('ideas', 'country')"
                    @change="pick('country', $event.target.value)" @blur="touch('country')">
                    <option value="" disabled>Choose a country</option>
                    <option v-for="item in COUNTRIES" :key="item" :value="item">{{ item }}</option>
                    <option :value="OTHER">Another country or region</option>
                  </select>
                  <input v-if="countryChoice === OTHER" :id="fid('country-other')" v-model="inputs.country" type="text" required
                    :maxlength="LIMITS.country" placeholder="Country or region" aria-label="Country or region" @blur="touch('country')" />
                  <p v-if="shown('ideas', 'country')" class="field-error">{{ shown('ideas', 'country') }}</p>
                </div>
                <div class="lean-field" :class="{ invalid: shown('ideas', 'language') }">
                  <label :for="fid('language')">Language<span class="required-mark" aria-hidden="true">*</span></label>
                  <select :id="fid('language')" :value="languageChoice" required :aria-invalid="!!shown('ideas', 'language')"
                    @change="pick('language', $event.target.value)" @blur="touch('language')">
                    <option value="" disabled>Choose a language</option>
                    <option v-for="item in LANGUAGES" :key="item" :value="item">{{ item }}</option>
                    <option :value="OTHER">Another language</option>
                  </select>
                  <input v-if="languageChoice === OTHER" :id="fid('language-other')" v-model="inputs.language" type="text" required
                    :maxlength="LIMITS.language" placeholder="Language" aria-label="Language" @blur="touch('language')" />
                  <p v-if="shown('ideas', 'language')" class="field-error">{{ shown('ideas', 'language') }}</p>
                </div>
              </div>
              <fieldset class="lean-field segmented-field" :class="{ invalid: shown('ideas', 'people') }">
                <legend>Simulated buyers<span class="required-mark" aria-hidden="true">*</span></legend>
                <div class="segmented">
                  <label v-for="size in AUDIENCE_SIZES" :key="size" :class="{ selected: Number(inputs.people) === size }">
                    <input v-model.number="inputs.people" type="radio" :name="fid('people')" :value="size" />{{ size }}
                  </label>
                  <input :id="fid('people')" v-model.number="inputs.people" class="segmented-number" type="number" :min="LIMITS.peopleMin"
                    :max="LIMITS.peopleMax" step="1" inputmode="numeric" required aria-label="Number of simulated buyers"
                    :aria-invalid="!!shown('ideas', 'people')" @blur="touch('people')" />
                </div>
                <p v-if="shown('ideas', 'people')" class="field-error">{{ shown('ideas', 'people') }}</p>
              </fieldset>
              <fieldset class="lean-field segmented-field">
                <legend>Channel<span class="required-mark" aria-hidden="true">*</span></legend>
                <div class="segmented">
                  <label v-for="item in PLATFORMS" :key="item.id" :class="{ selected: inputs.platform === item.id }">
                    <input v-model="inputs.platform" type="radio" :name="fid('platform')" :value="item.id" />{{ item.label }}
                  </label>
                </div>
              </fieldset>
              <div class="field-pair">
                <div class="lean-field" :class="{ invalid: shown('ideas', 'ad_budget') }">
                  <label :for="fid('ad_budget')">Advertising budget <span class="optional-mark">optional</span></label>
                  <input :id="fid('ad_budget')" v-model.number="inputs.ad_budget" type="number" min="0" :max="LIMITS.budgetMax" step="0.01"
                    inputmode="decimal" placeholder="Not model-call cost" :aria-invalid="!!shown('ideas', 'ad_budget')" @blur="touch('ad_budget')" />
                  <p v-if="shown('ideas', 'ad_budget')" class="field-error">{{ shown('ideas', 'ad_budget') }}</p>
                </div>
                <div class="lean-field">
                  <label :for="fid('currency')">Currency</label>
                  <select :id="fid('currency')" v-model="inputs.currency">
                    <option v-for="item in currencyOptions" :key="item" :value="item">{{ item }}</option>
                  </select>
                </div>
              </div>
              <div class="lean-field">
                <label :for="fid('claim_evidence')">Evidence for claims <span class="optional-mark">customer counts, testimonials, guarantees</span></label>
                <textarea :id="fid('claim_evidence')" v-model="inputs.claim_evidence" v-autogrow rows="1" :maxlength="LIMITS.claim_evidence"
                  placeholder="Source, or leave empty"></textarea>
              </div>
              <div class="actions">
                <button class="secondary" type="button" @click="screen = 'brief'">Back</button>
                <button class="primary" :disabled="busy">Review audience and costs</button>
                <button class="text-button" type="button" :disabled="busy" @click="saveDraft">Save draft</button>
              </div>
              <p class="lean-note">Saved on this computer. Paid steps ask first.</p>
            </form>
            <form
              v-if="screen === 'brief' && !embedded"
              @submit.prevent="advance('variants')"
            >
              <label
                >Product name<input
                  v-model="inputs.name"
                  required
                  maxlength="120"
                  placeholder="Your product or business" /></label
              ><label
                >What does it do, and for whom?<textarea
                  v-model="inputs.product"
                  required
                  rows="3"
                  maxlength="5000"
                  placeholder="Describe the product in plain words. Include its actual price if relevant."
                ></textarea>
              </label>
              <details class="source-box">
                <summary>Bring details from a website or document</summary>
                <label
                  >Public product URL<input
                    v-model="inputs.source_url"
                    type="url"
                    placeholder="https://your-product.com" /></label
                ><button
                  class="secondary"
                  type="button"
                  :disabled="busy || !inputs.source_url"
                  @click="readUrl"
                >
                  Read page text</button
                ><label
                  >Or add a PDF, Markdown or text document<input
                    type="file"
                    accept=".pdf,.md,.txt"
                    @change="readFile"
                /></label>
                <p class="small-note">
                  No model calls. Reading a URL contacts that website. Review
                  imported text below.
                </p>
              </details>
              <label
                >Verified details and policies<textarea
                  v-model="inputs.facts"
                  rows="5"
                  maxlength="24000"
                  placeholder="Actual features, billing rules, shipping or returns. Correct any imported text."
                ></textarea>
              </label>
              <p
                v-if="['saas', 'ecommerce'].includes(inputs.recipe)"
                class="help"
              >
                This recipe needs your actual billing, shipping or return
                policies.
              </p>
              <div class="actions">
                <button class="primary" :disabled="busy">
                  Continue to ideas</button
                ><button
                  class="secondary"
                  type="button"
                  :disabled="busy"
                  @click="saveDraft"
                >
                  Save draft
                </button>
              </div>
            </form>
            <form
              v-if="screen === 'variants' && !embedded"
              @submit.prevent="advance('review')"
            >
              <p class="help">{{ recipe.hint }}</p>
              <div class="variants-grid">
                <div
                  v-for="(variant, index) in inputs.variants"
                  :key="variant.id"
                  class="variant-editor"
                >
                  <label
                    ><span class="version-tag">{{ 'ABCD'[index] }}</span> Version
                    name<input
                      v-model="variant.label"
                      required
                      maxlength="80" /></label
                  ><label
                    >Message<textarea
                      v-model="variant.text"
                      rows="6"
                      required
                      maxlength="8000"
                      :placeholder="
                        index
                          ? 'The alternative version'
                          : 'Your current version'
                      "
                    ></textarea>
                  </label>
                </div>
              </div>
              <label
                >Who should consider this?<input
                  v-model="inputs.audience"
                  required
                  maxlength="1500"
                  placeholder="For example, busy parents looking for home workouts"
              /></label>
              <div class="field-pair">
                <label
                  >Country or market<input
                    v-model="inputs.country"
                    required
                    maxlength="120"
                    placeholder="For example, Nepal" /></label
                ><label
                  >Language<input
                    v-model="inputs.language"
                    required
                    maxlength="80"
                /></label>
              </div>
              <label
                >Evidence for claims, if used<textarea
                  v-model="inputs.claim_evidence"
                  rows="2"
                  maxlength="4000"
                  placeholder="Source for customer counts, testimonials, guarantees or cancellation terms. Leave empty if none."
                ></textarea>
              </label>
              <details>
                <summary>Audience and planning settings</summary>
                <div class="field-pair">
                  <label
                    >Simulated buyers<input
                      v-model.number="inputs.people"
                      type="number"
                      min="4"
                      max="60"
                      required /></label
                  ><label
                    >Channel<select v-model="inputs.platform">
                      <option v-for="p in platforms" :key="p" :value="p">
                        {{ p }}
                      </option>
                    </select></label
                  >
                </div>
                <div class="field-pair">
                  <label
                    >Advertising budget, optional<input
                      v-model.number="inputs.ad_budget"
                      type="number"
                      min="0"
                      step="0.01"
                      placeholder="Not model-call cost" /></label
                  ><label
                    >Currency<input v-model="inputs.currency" maxlength="8"
                  /></label>
                </div>
                <p class="small-note">
                  One seed. No social rounds, analyst panels or advertising
                  spend.
                </p>
              </details>
              <div class="actions">
                <button
                  class="secondary"
                  type="button"
                  @click="screen = 'brief'"
                >
                  Back</button
                ><button class="primary" :disabled="busy">
                  Review audience and costs</button
                ><button
                  class="text-button"
                  type="button"
                  :disabled="busy"
                  @click="saveDraft"
                >
                  Save draft
                </button>
              </div>
            </form>

            <template v-if="screen === 'review'">
              <div v-if="!results?.complete" class="review-facts">
                <strong>{{ inputs.name }}</strong>
                <p>{{ inputs.product }}</p>
                <p>
                  {{ inputs.audience }} · {{ inputs.country }} ·
                  {{ inputs.language }}
                </p>
                <div
                  v-for="variant in inputs.variants"
                  :key="variant.id"
                  class="review-variant"
                >
                  <strong>{{ variant.label }}</strong>
                  <p>{{ variant.text }}</p>
                </div>
              </div>
              <button
                class="text-button"
                :disabled="busy || running"
                @click="editComparison"
              >
                {{ hasHistory ? 'Edit as a new comparison' : 'Edit details' }}
              </button>
              <p v-if="!provider.configured" class="notice">
                Connect a model in
                <a
                  :href="settings"
                  target="_blank"
                  rel="noopener noreferrer"
                  @click="openSettings"
                  >Model settings</a
                >, then refresh the connection. Drafts and the saved demo need
                no provider.
              </p>
              <section v-if="!results?.complete" class="execution">
                <h2>
                  {{
                    prepared
                      ? 'Approve the comparison'
                      : 'Prepare a practice audience'
                  }}
                </h2>
                <p>
                  {{
                    prepared
                      ? 'Review the fictional people below. Every version uses the same people, with no memory carried between versions.'
                      : 'Preparing profiles uses model calls too. Review the estimate before generating anyone.'
                  }}
                </p>
                <p v-if="activeStage" class="stage-status">
                  {{ activeStage.status }} · {{ activeStage.calls_used }} /
                  {{ activeStage.call_limit }} calls reserved
                </p>
                <p v-if="activeStage?.error" class="notice error" role="alert">
                  {{ activeStage.error }}
                </p>
                <p
                  role="status"
                  style="position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap"
                >{{ progressSpoken }}</p>
                <div v-if="running">
                  <p>{{ progress }}</p>
                  <p class="small-note">
                    You can close this page. Reopening does not start more model
                    calls.
                  </p>
                </div>
                <button
                  v-else-if="!quote"
                  class="secondary"
                  :disabled="busy || !provider.configured"
                  @click="reviewEstimate"
                >
                  {{
                    ['failed', 'interrupted'].includes(activeStage?.status)
                      ? 'Review remaining work'
                      : 'Review model-call estimate'
                  }}
                </button>
                <form v-else class="approval" @submit.prevent="approveCalls">
                  <h3>Cost unavailable</h3>
                  <p>{{ quote.explanation }}</p>
                  <dl>
                    <div>
                      <dt>Model</dt>
                      <dd>
                        {{
                          quote.provider.models[0]?.model || 'Not configured'
                        }}
                      </dd>
                    </div>
                    <div>
                      <dt>
                        Remaining {{ prepared ? 'exposures' : 'profiles' }}
                      </dt>
                      <dd>{{ quote.remaining_items }}</dd>
                    </div>
                    <div>
                      <dt>Estimated calls before retries</dt>
                      <dd>{{ quote.estimated_calls }} calls</dd>
                    </div>
                    <!-- [chat-forms] the comparison's dollar limit, which the server holds for both approvals -->
                    <div v-if="quote.max_spend_usd != null" class="spend-limit-row">
                      <dt>Spend limit</dt>
                      <dd>{{ usd(quote.max_spend_usd) }} · {{ usd(quote.spent_usd) }} spent · room for {{ quote.spend_cap_calls }} calls</dd>
                    </div>
                  </dl>
                  <p v-if="spendBlock" class="notice error" role="alert">{{ spendBlock }}</p>
                  <p v-else-if="shortCallLimit" class="notice error" role="alert">
                    The call limit is below the {{ quote.estimated_calls }} answers still needed, so the comparison would stop partway.
                  </p>
                  <label
                    >Total call limit for this stage<input
                      v-model.number="callLimit"
                      type="number"
                      :min="quote.calls_used + 1"
                      :max="quote.spend_cap_calls ?? 1000"
                      required
                  /></label>
                  <p class="small-note">
                    Includes {{ quote.calls_used }} calls already reserved. A
                    call limit is not a dollar cap. No advertising budget is
                    spent.
                  </p>
                  <label class="checkbox-label"
                    ><input v-model="consent" type="checkbox" required />I
                    approve these model calls using my connected
                    provider.</label
                  ><button class="primary" :disabled="busy || !consent || !!spendBlock || shortCallLimit">
                    {{
                      prepared
                        ? 'Approve and compare'
                        : 'Approve and prepare audience'
                    }}
                  </button>
                </form>
              </section>

              <section v-if="results" class="results">
                <span class="simulation-label"
                  >Simulated comparison{{
                    results.complete ? '' : ' · partial results'
                  }}</span
                >
                <h2>{{ results.verdict }}</h2>
                <p>{{ results.what_differed }}</p>
                <p class="help">{{ results.limits }}</p>
                <p
                  v-if="results.failed_exposures"
                  class="notice error"
                  role="status"
                >
                  {{ results.failed_exposures }} exposures returned no usable
                  answer and are excluded from scores. Review remaining work to
                  retry.
                </p>
                <div class="result-variants">
                  <article
                    v-for="variant in results.variants"
                    :key="variant.id"
                  >
                    <h3>{{ variant.label }}</h3>
                    <p class="result-number">
                      {{
                        variant.mean === null
                          ? 'Qualitative evidence'
                          : `${Math.round(variant.mean * 100)}%`
                      }}
                    </p>
                    <p class="small-note">
                      {{ results.metric_label }} · {{ variant.answered }} saved
                      exposures
                    </p>
                    <h4>Likely objections</h4>
                    <ul v-if="variant.objections.length">
                      <li
                        v-for="objection in variant.objections"
                        :key="objection"
                      >
                        {{ objection }}
                      </li>
                    </ul>
                    <p v-else>
                      No usable objections recorded. Review the detailed
                      evidence before drawing a conclusion.
                    </p>
                    <template v-if="variant.riskiest_phrases?.length">
                      <h4>Words that bothered people</h4>
                      <ul>
                        <li
                          v-for="item in variant.riskiest_phrases"
                          :key="item.phrase"
                        >
                          “{{ item.phrase }}” · {{ item.people }}
                        </li>
                      </ul>
                    </template>
                    <p
                      v-if="
                        variant.would_do && Object.keys(variant.would_do).length
                      "
                      class="small-note"
                    >
                      Would do:
                      {{
                        Object.entries(variant.would_do)
                          .map(([k, n]) => `${k.replaceAll('_', ' ')} ${n}`)
                          .join(' · ')
                      }}
                    </p>
                    <p
                      v-if="variant.fit && Object.keys(variant.fit).length"
                      class="small-note"
                    >
                      Think they qualify:
                      {{
                        Object.entries(variant.fit)
                          .map(([k, n]) => `${k} ${n}`)
                          .join(' · ')
                      }}
                    </p>
                    <p v-if="variant.moved_by?.length" class="small-note">
                      Moved by: {{ variant.moved_by.join(' · ') }}
                    </p>
                    <p v-if="variant.instead?.length" class="small-note">
                      Use today instead: {{ variant.instead.join(' · ') }}
                    </p>
                    <details v-if="variant.reactions.length">
                      <summary>AI-generated buyer reactions</summary>
                      <blockquote
                        v-for="reaction in variant.reactions"
                        :key="reaction"
                      >
                        {{ reaction }}
                      </blockquote>
                    </details>
                  </article>
                </div>
                <details>
                  <summary>How to read the comparison</summary>
                  <p class="help">{{ results.difference }}</p>
                  <p class="help">
                    Missing answers are not zero-interest votes. Errors remain
                    visible in run status.
                  </p>
                </details>
                <div class="next-test">
                  <h3>What to change and test next</h3>
                  <p>{{ results.next_action }}</p>
                  <a
                    href="https://darkworldcoder.github.io/market-mirror/guides/first-real-test/"
                    target="_blank"
                    rel="noopener noreferrer"
                    >See a worked real-world test</a
                  ><label
                    >Your real-test worksheet<textarea
                      v-model="worksheet"
                      rows="12"
                      maxlength="30000"
                    ></textarea>
                  </label>
                  <div class="actions">
                    <button
                      class="secondary"
                      :disabled="busy"
                      @click="saveWorksheet"
                    >
                      Save worksheet</button
                    ><button class="text-button" @click="downloadWorksheet">
                      Download Markdown
                    </button>
                  </div>
                </div>
                <button
                  class="text-button evidence-button"
                  :disabled="busy"
                  @click="openEvidence"
                >
                  Explore the evidence ↗
                </button>
              </section>
              <section v-if="record?.people.length" class="audience">
                <div class="section-heading">
                  <h2>Your simulated audience</h2>
                  <span>{{ record.people.length }} fictional people</span>
                </div>
                <div class="people-grid">
                  <article
                    v-for="person in record.people"
                    :key="person.agent_id"
                  >
                    <span class="person-initial" aria-hidden="true">{{
                      person.name?.slice(0, 1)
                    }}</span>
                    <h3>{{ person.name }}</h3>
                    <p>{{ person.age }} · {{ person.country }}</p>
                    <p>{{ person.occupation }}</p>
                    <details>
                      <summary>Background and concerns</summary>
                      <p>{{ person.persona }}</p>
                    </details>
                  </article>
                </div>
              </section>
            </template>
          </section>
          <aside v-if="!embedded">
            <h2>One decision at a time.</h2>
            <p>{{ recipe.question }}</p>
            <hr />
            <p>
              <strong>Keep the offer honest.</strong><br />Use actual features
              and policies. Add a source for proof claims.
            </p>
            <p>
              <strong>Rehearse, then validate.</strong><br />AI-generated buyers
              can help you spot questions. They cannot establish real customer
              demand.
            </p>
            <p class="small-note">
              Projects are saved on this computer. Model calls send product and
              audience context to your connected provider. Reading a source URL
              contacts that website.
            </p>
            <a :href="demo" target="_blank" rel="noopener noreferrer"
              >See the saved example</a
            >
          </aside>
        </div>
      </template>
    </component>
    <footer v-if="standalone" class="app-footer">
      <span>MarketMirror · Open source · Local workspace</span>
      <div class="home-footer-links"><a href="https://darkworldcoder.github.io/market-mirror/" target="_blank" rel="noopener noreferrer">About MarketMirror</a><RouterLink to="/legacy">Legacy projects</RouterLink><span>Rehearse. Learn. Test with real people.</span></div>
    </footer>
  </div>
</template>

<script setup>
import MarketMirrorLogo from '../components/MarketMirrorLogo.vue'

import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import { ArrowUpRight, ChartNoAxesCombined, Check, ChevronRight, Files, FileText, LayoutDashboard, Shapes, Split, UserRound, UsersRound } from 'lucide-vue-next'
import { AUDIENCE_SIZES, COUNTRIES, CURRENCIES, LANGUAGES, LIMITS, OTHER, PLATFORMS, briefErrors, charCount, choiceOf, endsPasteNotice, ideasErrors, isWebUrl, pasteCut } from '../workspace/setupFields'
import { progressUpdate } from '../workspace/progressAnnounce'
// Inside the chat the setup runs as one step of the conversation: no page header, landing hero or address changes;
// the draft id is handed back to the chat message so reopening the chat reopens the draft.
// inShell: /start inside the workspace shell, which brings its own sidebar, top bar and Settings dialog (#746).
const props = defineProps({ embedded: { type: Boolean, default: false }, inShell: { type: Boolean, default: false }, initialWorkflow: { type: String, default: '' } })
const standalone = computed(() => !props.embedded && !props.inShell)
const emit = defineEmits(['workflow', 'settings'])
const route = useRoute(),
  router = useRouter()
const demo = 'https://darkworldcoder.github.io/market-mirror/demo/'
const steps = ['Product', 'Ideas', 'Review and compare']
const platforms = ['instagram', 'facebook', 'tiktok', 'linkedin', 'x', 'reddit']
const symbols = {
  ads: 'A/B',
  landing: '▤',
  saas: '◷',
  ecommerce: '▱',
  email: '✉',
  committee: '◎',
  concept: '◇',
  statement: '❝',
  job: '⚑',
  appeal: '♡',
  regional: '文'
}
// Shown before the local backend answers; /api/workflows/meta replaces it (same ids, names and questions).
const recipes = ref(
  [
    ['ads', 'Ads or headlines', 'Which idea is clearer?'],
    ['landing', 'Landing-page clarity', 'Do people understand what I sell?'],
    ['email', 'Email subject and CTA', 'Which email communicates the offer?'],
    ['regional', 'Regional messaging', 'Does the wording make sense in this market?'],
    ['saas', 'SaaS trial offer', 'Is the billing or card requirement confusing?'],
    ['ecommerce', 'Ecommerce offer', 'Is shipping, price or returns causing hesitation?'],
    ['concept', 'Product or pack concept', 'Which idea would people buy?'],
    ['committee', 'B2B buying committee', 'What might the team question?'],
    ['statement', 'Announcement or crisis statement', 'Which wording keeps more trust?'],
    ['job', 'Job posting', 'Would the right people apply?'],
    ['appeal', 'Fundraising appeal', 'Which appeal moves people to give?']
  ].map(([id, name, question]) => ({ id, name, question, hint: '' }))
)
const groupOf = {
  ads: 'Ads, pages and emails',
  landing: 'Ads, pages and emails',
  email: 'Ads, pages and emails',
  regional: 'Ads, pages and emails',
  saas: 'Offers, products and sales',
  ecommerce: 'Offers, products and sales',
  concept: 'Offers, products and sales',
  committee: 'Offers, products and sales',
  statement: 'Announcements, hiring and fundraising',
  job: 'Announcements, hiring and fundraising',
  appeal: 'Announcements, hiring and fundraising'
}
const recipeGroups = computed(() => {
  const groups = []
  for (const recipe of recipes.value) {
    const name = groupOf[recipe.id] || 'More comparisons'
    let group = groups.find((g) => g.name === name)
    if (!group) groups.push((group = { name, recipes: [] }))
    group.recipes.push(recipe)
  }
  return groups
})
const token = ref(''),
  provider = ref({ configured: false, models: [] }),
  screen = ref('home')
const record = ref(null),
  recent = ref([]),
  quote = ref(null),
  results = ref(null),
  worksheet = ref('')
const busy = ref(false),
  error = ref(''),
  message = ref(''),
  consent = ref(false),
  callLimit = ref(120),
  settingsOpened = ref(false)
let timer,
  polling = false,
  activeSeconds = 0,
  lastActivity = Date.now()
const empty = (recipe = 'ads') => ({
  recipe,
  name: '',
  product: '',
  facts: '',
  source_url: '',
  audience: '',
  country: '',
  language: 'English',
  platform: 'instagram',
  people: 20,
  seed: 7,
  seeds: 1,
  ad_budget: null,
  currency: 'USD',
  claim_evidence: '',
  variants: [
    { id: 'v1', label: 'Version A', text: '' },
    { id: 'v2', label: 'Version B', text: '' }
  ]
})
const inputs = ref(empty())
// Embedded (chat) setup: typed fields with inline messages. Ids are per instance; a chat can show more than one.
const uid = `mm${Math.random().toString(36).slice(2, 8)}`
const fid = (name) => `${uid}-${name}`
const describedBy = (...ids) => ids.filter(Boolean).join(' ') || undefined
// Paste notice under a long field when the browser cut the pasted text at the limit.
const pasteNotes = ref({})
function onPaste(key, limit, event) {
  const el = event.target
  const cut = pasteCut(el.value, el.selectionStart, el.selectionEnd, event.clipboardData?.getData('text') ?? '', limit)
  pasteNotes.value = { ...pasteNotes.value, [key]: cut ? `Pasted text was cut at ${limit} characters. Shorten it or paste the rest in parts.` : '' }
}
function clearPaste(key, event) {
  if (endsPasteNotice(event?.inputType) && pasteNotes.value[key]) pasteNotes.value = { ...pasteNotes.value, [key]: '' }
}
const touched = ref({}),
  attempted = ref({ brief: false, ideas: false }),
  otherChoice = ref({ country: false, language: false })
const issues = computed(() => ({ brief: briefErrors(inputs.value), ideas: ideasErrors(inputs.value) }))
function shown(form, key) {
  const text = issues.value[form][key]
  return text && (attempted.value[form] || touched.value[key]) ? text : ''
}
function touch(key) {
  touched.value = { ...touched.value, [key]: true }
}
const savedSnapshot = ref('')
const unsavedEdits = computed(() => screen.value !== 'home' && savedSnapshot.value !== JSON.stringify(clean()))
function beforeUnload(event) {
  if (!unsavedEdits.value) return
  event.preventDefault()
  event.returnValue = ''
}
function resetChecks() {
  touched.value = {}
  attempted.value = { brief: false, ideas: false }
  otherChoice.value = { country: false, language: false }
}
const countryChoice = computed(() => (otherChoice.value.country ? OTHER : choiceOf(inputs.value.country, COUNTRIES)))
const languageChoice = computed(() => (otherChoice.value.language ? OTHER : choiceOf(inputs.value.language, LANGUAGES)))
const currencyOptions = computed(() =>
  inputs.value.currency && !CURRENCIES.includes(inputs.value.currency) ? [inputs.value.currency, ...CURRENCIES] : CURRENCIES
)
function pick(field, value) {
  const listed = field === 'country' ? COUNTRIES : LANGUAGES
  if (value === OTHER) {
    otherChoice.value = { ...otherChoice.value, [field]: true }
    if (listed.includes(inputs.value[field])) inputs.value[field] = ''
    requestAnimationFrame(() => document.getElementById(fid(`${field}-other`))?.focus())
  } else {
    otherChoice.value = { ...otherChoice.value, [field]: false }
    inputs.value[field] = value
  }
  touch(field)
}
function firstInvalid(form, errors) {
  attempted.value = { ...attempted.value, [form]: true }
  const key = Object.keys(errors)[0]
  if (!key) return false
  requestAnimationFrame(() => document.getElementById(fid(key))?.focus())
  return true
}
function submitBrief() {
  if (!firstInvalid('brief', issues.value.brief)) advance('variants')
}
function submitIdeas() {
  if (!firstInvalid('ideas', issues.value.ideas)) advance('review')
}
// Long answers grow with their text instead of scrolling inside a small box.
function grow(el) {
  el.style.height = 'auto'
  el.style.height = `${el.scrollHeight + 2}px`
}
const vAutogrow = { mounted: grow, updated: grow }
const settings = computed(() => `/setup#t=${encodeURIComponent(token.value)}`)
const recipe = computed(
  () =>
    recipes.value.find((r) => r.id === inputs.value.recipe) || recipes.value[0]
)
const prepared = computed(
  () => record.value?.stages.prepare?.status === 'completed'
)
const phase = computed(() => (prepared.value ? 'test' : 'prepare'))
const activeStage = computed(() => record.value?.stages[phase.value])
const running = computed(() =>
  Object.values(record.value?.stages || {}).some((s) => s.status === 'running')
)
const hasHistory = computed(
  () => Object.keys(record.value?.stages || {}).length > 0
)
const stepIndex = computed(() =>
  screen.value === 'brief' ? 0 : screen.value === 'variants' ? 1 : 2
)
// [chat-forms] a spend limit that cannot finish the comparison is refused here and on the server: stopping partway
// would mean preparing the people again (and paying again) to finish
const usd = (n) => `$${Number(n || 0).toFixed(2)}`
const spendBlock = computed(() => {
  const q = quote.value
  if (!q || q.max_spend_usd == null) return ''
  if (q.spend_limit_reached) return `The ${usd(q.max_spend_usd)} spend limit for this comparison is used up. Save it as a new comparison with a higher limit to go on.`
  if (q.spend_enough === false) return `The ${usd(q.max_spend_usd)} spend limit is less than the rest of this comparison needs (about ${usd(q.spend_needed_usd)}). It would stop partway, and finishing would mean preparing the people again. Save it as a new comparison with a higher limit.`
  return ''
})
const shortCallLimit = computed(() => {
  const q = quote.value
  return !!(q && prepared.value && Number(callLimit.value) < q.calls_used + q.estimated_calls)
})
const progressCounts = computed(() =>
  prepared.value
    ? {
        done: Object.keys(record.value?.exposures || {}).length,
        total: (record.value?.people.length || 0) * (inputs.value.variants?.length || 2),
        unit: 'exposures saved'
      }
    : {
        done: record.value?.people.length || 0,
        total: inputs.value.people,
        unit: 'fictional buyers prepared'
      }
)
const progress = computed(
  () =>
    `${progressCounts.value.done} of ${progressCounts.value.total} ${progressCounts.value.unit}`
)
// Spoken progress: only at 25/50/75/100 percent or every 30 seconds (see progressAnnounce.js).
const progressSpoken = ref('')
let progressState = null
async function api(path = '', options = {}) {
  const response = await fetch(`/api/workflows${path}`, {
    ...options,
    headers: {
      'X-Setup-Token': token.value,
      ...(options.body instanceof FormData
        ? {}
        : { 'Content-Type': 'application/json' })
    },
    cache: 'no-store'
  })
  if (options.raw && response.ok) return response.text()
  const data = await response.json().catch(() => ({}))
  if (!response.ok || !data.success)
    throw new Error(
      response.status === 403
        ? 'Reopen this app with ./mm app on this computer to access your local workspace.'
        : data.error ||
          'Could not reach the local backend. Run ./mm app and try again.'
    )
  return data.data
}
const json = (method, body) => ({ method, body: JSON.stringify(body) })
async function action(work) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  message.value = ''
  try {
    return await work()
  } catch (e) {
    error.value =
      e.message === 'Failed to fetch'
        ? 'Connection to the local backend was lost. Run ./mm app, reopen the saved comparison, and retry.'
        : e.message || 'Could not complete that action. Try again.'
  } finally {
    busy.value = false
  }
}
// When an action fails, move focus to the error notice (focus() also scrolls it into view),
// and remember the control that had focus so Dismiss can return to it.
const errorNotice = ref(null)
let errorReturn = null
watch(error, (value, before) => {
  if (!value) return
  if (!before) errorReturn = document.activeElement
  requestAnimationFrame(() => errorNotice.value?.focus())
})
function dismissError() {
  const target = errorReturn
  errorReturn = null
  error.value = ''
  requestAnimationFrame(() => {
    if (target?.isConnected) target.focus()
  })
}
function activity() {
  lastActivity = Date.now()
}
function localEvent(name, extra = {}) {
  if (token.value)
    api('/events', json('POST', { name, ...extra })).catch(() => {})
}
function openSettings(event) {
  // Inside the workspace the in-app Settings dialog opens instead of a new tab.
  if (!standalone.value) { event?.preventDefault(); emit('settings') }
  settingsOpened.value = true
  localEvent('setup_opened')
}
function focusTitle() {
  requestAnimationFrame(() =>
    document.querySelector('.editor-heading h1')?.focus()
  )
}
function begin(kind) {
  record.value = null
  results.value = null
  worksheet.value = ''
  quote.value = null
  inputs.value = empty(kind)
  resetChecks()
  savedSnapshot.value = JSON.stringify(clean())
  screen.value = 'brief'
  error.value = ''
  message.value = ''
  focusTitle()
}
function home() {
  if (unsavedEdits.value && !confirm('Leave this comparison without saving? Your unsaved edits will be lost.')) return
  screen.value = 'home'
  record.value = null
  results.value = null
  quote.value = null
  if (!props.embedded) router.push('/start')
  else emit('workflow', '')
  if (token.value)
    refreshRecent().catch((e) => {
      error.value = e.message
    })
}
async function refreshRecent() {
  recent.value = await api()
}
async function refreshConnection() {
  await action(async () => {
    const meta = await api('/meta')
    if (meta.provider.configured) localEvent('setup_connected')
    provider.value = meta.provider
    recipes.value = meta.recipes
    settingsOpened.value = false
    quote.value = null
    message.value = provider.value.configured
      ? 'Provider configured. Review the estimate before making model calls.'
      : 'No provider connected. Open Model settings to choose one.'
  })
}
function clean() {
  return {
    ...inputs.value,
    ad_budget: inputs.value.ad_budget === '' ? null : inputs.value.ad_budget
  }
}
async function persist() {
  const value = await api(
    record.value ? `/${record.value.id}` : '',
    json(record.value ? 'PUT' : 'POST', { inputs: clean() })
  )
  record.value = value
  savedSnapshot.value = JSON.stringify(clean())
  if (props.embedded) emit('workflow', value.id)
  else await router.replace(`/workflows/${value.id}`)
  if (activeSeconds) {
    localEvent('active_seconds', {
      workflow_id: value.id,
      seconds: activeSeconds
    })
    activeSeconds = 0
  }
  return value
}
async function saveDraft() {
  await action(async () => {
    await persist()
    message.value = 'Draft saved on this computer.'
  })
}
async function advance(next) {
  await action(async () => {
    if (
      next === 'variants' &&
      inputs.value.recipe === 'landing' &&
      !inputs.value.variants[0].text &&
      inputs.value.facts
    ) {
      inputs.value.variants[0].text = inputs.value.facts.slice(0, 8000)
    }
    await persist()
    screen.value = next
    quote.value = null
    focusTitle()
  })
}
async function editComparison() {
  if (!hasHistory.value) {
    screen.value = 'brief'
    quote.value = null
    return
  }
  await action(async () => {
    record.value = await api(
      '',
      json('POST', { inputs: clean(), parent_id: record.value.id })
    )
    results.value = null
    quote.value = null
    worksheet.value = ''
    screen.value = 'brief'
    if (props.embedded) emit('workflow', record.value.id)
    else await router.replace(`/workflows/${record.value.id}`)
    focusTitle()
  })
}
async function readUrl() {
  await action(async () => {
    const value = await api(
      '/source',
      json('POST', { url: inputs.value.source_url })
    )
    inputs.value.facts = value.text
    message.value =
      'Page text imported. Correct and remove irrelevant text before continuing.'
  })
}
async function readFile(event) {
  const file = event.target.files?.[0]
  if (!file) return
  await action(async () => {
    const form = new FormData()
    form.append('file', file)
    const value = await api('/source', { method: 'POST', body: form })
    inputs.value.facts = [inputs.value.facts, value.text]
      .filter(Boolean)
      .join('\n\n')
      .slice(0, 24000)
    message.value = 'Document imported. Review the text before testing.'
  })
  event.target.value = ''
}
async function reviewEstimate() {
  await action(async () => {
    await persist()
    quote.value = await api(
      `/${record.value.id}/estimate`,
      json('POST', { phase: phase.value })
    )
    callLimit.value = quote.value.suggested_call_limit
    consent.value = false
  })
}
async function approveCalls() {
  await action(async () => {
    if (!consent.value || !quote.value) return
    const stage = phase.value
    record.value = await api(
      `/${record.value.id}/approve`,
      json('POST', {
        approved: true,
        phase: stage,
        digest: quote.value.digest,
        call_limit: callLimit.value,
        retry: ['failed', 'interrupted'].includes(activeStage.value?.status)
      })
    )
    quote.value = null
    consent.value = false
    message.value =
      stage === 'prepare'
        ? 'Preparing the approved audience. Testing needs a separate approval.'
        : 'Comparison started. You can return later.'
  })
}
async function load(id) {
  const value = await api(`/${id}`)
  record.value = value
  inputs.value = structuredClone(value.inputs)
  resetChecks()
  savedSnapshot.value = JSON.stringify(clean())
  screen.value = Object.keys(value.stages).length ? 'review' : 'brief'
  quote.value = null
  results.value = null
  worksheet.value = ''
  await loadResults()
}
async function loadResults() {
  if (!record.value || !Object.keys(record.value.exposures).length) return
  results.value = await api(`/${record.value.id}/results`)
  if (!worksheet.value) worksheet.value = results.value.worksheet
}
async function poll() {
  if (polling || busy.value || !record.value || !running.value) return
  polling = true
  try {
    record.value = await api(`/${record.value.id}`)
    await loadResults()
    if (running.value) {
      const update = progressUpdate(
        progressState,
        progressCounts.value.done,
        progressCounts.value.total,
        Date.now()
      )
      progressState = update.state
      if (update.due) progressSpoken.value = progress.value
    } else {
      progressState = null
      quote.value = null
      consent.value = false
      message.value =
        prepared.value && !record.value.stages.test
          ? 'Audience prepared. Review the fictional people, then approve the comparison separately.'
          : 'Progress saved.'
    }
  } catch (e) {
    error.value = e.message
  } finally {
    polling = false
  }
}
async function saveWorksheet() {
  await action(async () => {
    await api(
      `/${record.value.id}/worksheet`,
      json('PUT', { text: worksheet.value })
    )
    message.value = 'Worksheet saved locally.'
  })
}
function downloadWorksheet() {
  const url = URL.createObjectURL(
    new Blob([worksheet.value], { type: 'text/markdown' })
  )
  const a = document.createElement('a')
  a.href = url
  a.download = 'marketmirror-real-test.md'
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
async function openEvidence() {
  await action(async () => {
    const content = await api(`/${record.value.id}/evidence`, { raw: true })
    const url = URL.createObjectURL(new Blob([content], { type: 'text/html' }))
    window.open(url, '_blank', 'noopener,noreferrer')
    setTimeout(() => URL.revokeObjectURL(url), 60000)
  })
}
function statusLabel(item) {
  const stage = item.stages.test || item.stages.prepare
  return stage
    ? `${item.stages.test ? 'Comparison' : 'Audience'} ${stage.status}`
    : 'Draft'
}
watch(
  () => route.params.workflowId,
  (id) => {
    if (id && !props.embedded) action(() => load(id))
  }
)
onMounted(async () => {
  const supplied = new URLSearchParams(location.hash.slice(1)).get('t')
  try {
    token.value =
      supplied || sessionStorage.getItem('marketmirror-session') || ''
    if (supplied) sessionStorage.setItem('marketmirror-session', supplied)
  } catch {
    token.value = supplied || ''
  }
  if (supplied)
    window.history.replaceState(
      window.history.state,
      '',
      location.pathname + location.search
    )
  if (token.value)
    await action(async () => {
      const meta = await api('/meta')
      recipes.value = meta.recipes
      provider.value = meta.provider
      await refreshRecent()
      const startId = props.embedded ? props.initialWorkflow : route.params.workflowId
      if (startId) await load(startId)
    })
  document.addEventListener('keydown', activity)
  document.addEventListener('pointerdown', activity)
  timer = setInterval(() => {
    if (
      screen.value !== 'home' &&
      !running.value &&
      document.visibilityState === 'visible' &&
      Date.now() - lastActivity < 60000
    )
      activeSeconds++
    poll()
  }, 1000)
})
onMounted(() => {
  window.addEventListener('beforeunload', beforeUnload)
})
onBeforeRouteLeave(() => {
  if (!unsavedEdits.value) return true
  return confirm('Leave this comparison without saving? Your unsaved edits will be lost.')
})
onUnmounted(() => {
  window.removeEventListener('beforeunload', beforeUnload)
  clearInterval(timer)
  document.removeEventListener('keydown', activity)
  document.removeEventListener('pointerdown', activity)
})
</script>

<style scoped src="../assets/workflows.css"></style>

<style scoped>
/* Inside the workspace shell the canvas already gives the page its frame and scroll. */
.workflow-app.in-shell { min-height: 0; background: transparent; color-scheme: light; }
.workflow-app.in-shell .app-main { padding: 28px 32px 64px; }
@media (max-width: 600px) { .workflow-app.in-shell .app-main { padding: 20px 16px 48px; } }
</style>
