<script setup>
import { computed, ref, watch } from 'vue'
import { Megaphone, MessagesSquare, Search } from 'lucide-vue-next'
import { api } from '../../workspace/api'
import { feedAds, neededRawPosts, platformStyle, socialPosts } from '../../workspace/socialPosts'
import PlatformPost from './PlatformPost.vue'
import LoadingSkeleton from './LoadingSkeleton.vue'
import FeedAdCard from './FeedAdCard.vue'
import WorkspacePager from './WorkspacePager.vue'
import InfoHint from './InfoHint.vue'

const props = defineProps({
  name: { type: String, required: true }, files: { type: Array, required: true },
  // changes when the run page refreshes a run that is still going, so new posts and replies are read again
  refreshKey: { type: [String, Number], default: '' }
})
const story = ref(null), timeline = ref([]), raw = ref({}), feedTest = ref(null), mode = ref('posts')
const loading = ref(false), error = ref(''), partial = ref(false)
const query = ref(''), platform = ref(''), round = ref(''), sort = ref('recorded'), page = ref(0)
const size = 10
let ticket = 0, loadedFor = ''

async function load() {
  const id = ++ticket
  const runName = props.name
  const files = [...props.files]
  const base = `/api/runs/${encodeURIComponent(runName)}/files/`
  const read = file => api(base + encodeURIComponent(file))
  // a refresh of the run already shown keeps the posts on screen; a new run shows the skeleton
  const quiet = loadedFor === runName && !error.value
  if (!quiet) { loading.value = true; error.value = ''; partial.value = false }
  try {
    const social = await Promise.allSettled([
      files.includes('feed_story.json') ? read('feed_story.json') : null,
      files.includes('timeline.json') ? read('timeline.json') : [],
      files.includes('feed_test.json') ? read('feed_test.json') : null
    ])
    const [feed, rounds, ft] = social.map(result => result.status === 'fulfilled' ? result.value : null)
    const alternatives = await Promise.allSettled(neededRawPosts(feed, files).map(async source => {
      const repliesFile = `comments_${source}.json`
      const posts = await read(`posts_${source}.json`)
      const replies = files.includes(repliesFile) ? await read(repliesFile).catch(() => null) : []
      const byPost = new Map()
      for (const reply of Array.isArray(replies) ? replies : []) {
        const key = String(reply.post_id)
        if (!byPost.has(key)) byPost.set(key, [])
        byPost.get(key).push(reply)
      }
      const rows = Array.isArray(posts) ? posts : posts?.posts || []
      return [source, rows.map(post => ({
        ...post, comments: post.comments?.length ? post.comments : byPost.get(String(post.post_id ?? post.id)) || []
      })), replies === null]
    }))
    if (id !== ticket) return
    const available = alternatives.filter(result => result.status === 'fulfilled').map(result => result.value)
    const someUnavailable = [...social, ...alternatives].some(result => result.status === 'rejected') || available.some(row => row[2])
    const nothing = someUnavailable && !feed && !available.length && !(Array.isArray(rounds) && rounds.length)
    // a refresh that reads nothing keeps what is on screen and says some sources could not load
    if (quiet && nothing) { partial.value = true; return }
    // set together, so the "no posts, show the ads" default below never sees ads before the posts arrive
    story.value = feed
    feedTest.value = ft
    timeline.value = Array.isArray(rounds) ? rounds : []
    raw.value = Object.fromEntries(available.map(([source, rows]) => [source, rows]))
    loadedFor = runName
    if (nothing) error.value = 'Could not open the saved social activity. Try loading it again.'
    else partial.value = someUnavailable
  } finally {
    if (id === ticket) loading.value = false
  }
}
// reload when the run, its list of social files or the page's refresh key changes (the key moves only while the run
// is still going), not on every refresh of the run page's file list
const SOCIAL = /^(feed_story|timeline|feed_test)\.json$|^(posts|comments)_\w+\.json$/
watch(() => `${props.name}|${props.files.filter((f) => SOCIAL.test(f)).join(',')}|${props.refreshKey}`, load, { immediate: true })
watch(() => props.name, () => { query.value = ''; platform.value = ''; round.value = ''; sort.value = 'recorded'; page.value = 0; modeFor = '' })

const posts = computed(() => socialPosts(story.value, raw.value))
const ads = computed(() => feedAds(feedTest.value))
// posts first, or ads when a run saved no posts; set once per run so a refresh keeps the reader's choice
let modeFor = ''
watch([posts, ads, loading], ([p, a, busy]) => {
  if (busy || modeFor === props.name || loadedFor !== props.name) return
  mode.value = !p.length && a.length ? 'ads' : 'posts'
  modeFor = props.name
})
const platforms = computed(() => [...new Set(posts.value.map(post => post.platform))])
const rounds = computed(() => [...new Set(posts.value.map(post => post.round).filter(value => Number.isFinite(value)))].sort((a, b) => a - b))
const filtered = computed(() => {
  const term = query.value.trim().toLowerCase()
  const rows = posts.value.filter(post => {
    if (platform.value && post.platform !== platform.value) return false
    if (round.value !== '' && post.round !== round.value) return false
    return !term || [post.who, post.text, post.quote, post.country, post.segment].some(value => value?.toLowerCase().includes(term)) ||
      post.comments.some(reply => [reply.content, reply.text, reply.author?.name].some(value => value?.toLowerCase().includes(term)))
  })
  if (sort.value === 'replies') return rows.sort((a, b) => b.comments.length - a.comments.length)
  if (sort.value === 'likes') return rows.sort((a, b) => (b.likes ?? -1) - (a.likes ?? -1))
  return rows
})
// new filters start at page one; new posts from a refresh keep the page unless it no longer exists
watch([query, platform, round, sort], () => { page.value = 0 })
watch(() => filtered.value.length, (n) => { page.value = Math.min(page.value, Math.max(0, Math.ceil(n / size) - 1)) })
const visible = computed(() => filtered.value.slice(page.value * size, (page.value + 1) * size))
const activity = computed(() => timeline.value
  .filter(row => Number.isFinite(row.round_num) && Number.isFinite(row.total_actions) && row.total_actions >= 0)
  .sort((a, b) => a.round_num - b.round_num))
const maximum = computed(() => Math.max(1, ...activity.value.map(row => row.total_actions)))
const fmt = value => new Intl.NumberFormat().format(value)
</script>

<template>
  <section class="social-feed-card" aria-label="Saved social feed">
    <LoadingSkeleton v-if="loading" :lines="5" label="Loading saved social activity" />
    <p v-else-if="error" class="sf-alert" role="alert"><span>{{ error }}</span><button type="button" class="sf-retry" @click="load">Try again</button></p>
    <template v-else>
      <div class="sf-head">
        <InfoHint :label="mode === 'ads' ? 'About ads in feeds' : 'About the social feed'">{{ mode === 'ads' ? 'Each ad as it appeared in a simulated feed, with what the people who saw it did and thought. Layouts are generic, not the real apps.' : 'What simulated people posted, replied to and liked during the run, laid out like the feeds they ran on.' }}</InfoHint>
        <div v-if="ads.length" class="sf-mode" role="group" aria-label="Show posts or ads">
          <button type="button" :aria-pressed="mode === 'posts'" @click="mode = 'posts'"><MessagesSquare :size="14" aria-hidden="true" />Posts and replies</button>
          <button type="button" :aria-pressed="mode === 'ads'" @click="mode = 'ads'"><Megaphone :size="14" aria-hidden="true" />Ads in feeds <span>{{ ads.length }}</span></button>
        </div>
      </div>
      <p v-if="partial" class="sf-alert" role="status"><span>Some saved social sources could not load.</span><button type="button" class="sf-retry" @click="load">Try again</button></p>

      <template v-if="mode === 'ads' && ads.length">
        <div class="social-posts"><FeedAdCard v-for="ad in ads" :key="ad.id" :ad="ad" /></div>
      </template>

      <template v-else>
        <section v-if="activity.length" class="social-rounds" aria-label="Actions by round">
          <h3>Activity by round</h3>
          <ol>
            <li v-for="row in activity" :key="row.round_num">
              <span>Round {{ row.round_num }}</span>
              <span class="social-round-bar" aria-hidden="true"><i :style="{ width: `${row.total_actions / maximum * 100}%` }"></i></span>
              <strong>{{ fmt(row.total_actions) }}</strong>
            </li>
          </ol>
        </section>
        <div v-if="posts.length" class="social-feed-controls">
          <label class="social-feed-search"><Search :size="15" aria-hidden="true" /><input v-model="query" type="search" aria-label="Search posts and replies" placeholder="Search posts and replies" /></label>
          <select v-if="platforms.length > 1" v-model="platform" aria-label="Filter social platform"><option value="">All feeds</option><option v-for="item in platforms" :key="item" :value="item">{{ platformStyle(item) }}</option></select>
          <select v-if="rounds.length > 1" v-model="round" aria-label="Filter post round"><option value="">All rounds</option><option v-for="item in rounds" :key="item" :value="item">Round {{ item }}</option></select>
          <select v-model="sort" aria-label="Sort social posts"><option value="recorded">Saved order</option><option value="replies">Most replies</option><option value="likes">Most likes</option></select>
        </div>
        <div v-if="visible.length" class="social-posts">
          <WorkspacePager v-if="filtered.length > size" v-model:page="page" :size="size" :total="filtered.length" label="posts" />
          <p v-else class="sf-count">{{ fmt(filtered.length) }} {{ filtered.length === 1 ? 'post' : 'posts' }}</p>
          <PlatformPost v-for="post in visible" :key="post.key" :post="post" :sentiment-method="story?.sentiment_method" />
          <WorkspacePager v-if="filtered.length > size" v-model:page="page" :size="size" :total="filtered.length" label="posts" />
        </div>
        <p v-else class="sf-none">{{ posts.length ? 'No posts match those filters.' : 'No posts were saved for this run.' }}</p>
      </template>
    </template>
  </section>
</template>

<style scoped>
.social-feed-card { display: grid; gap: 12px; min-width: 0; }
.social-feed-card > p { margin: 0; font-size: 12.5px; color: var(--muted); }
.sf-alert { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; padding: 10px 12px; border: 1px solid color-mix(in srgb, var(--no) 40%, var(--line)); border-radius: 12px; background: color-mix(in srgb, var(--no) 7%, var(--panel)); color: var(--text) !important; font-size: 13px !important; }
.sf-alert span { flex: 1 1 200px; }
.sf-retry { min-height: 32px; padding: 0 12px; border: 1px solid var(--line); border-radius: 8px; background: var(--panel); color: var(--text); font: inherit; font-size: 12.5px; cursor: pointer; }
.sf-retry:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.sf-none { margin: 0; padding: 24px; border: 1px dashed var(--line); border-radius: 12px; color: var(--muted); font-size: 13px; text-align: center; }
.sf-count { margin: 0; padding: 4px 0; font-size: 12px; color: var(--muted); }
.social-rounds { padding: 12px 14px; border: 1px solid var(--line); border-radius: 12px; background: var(--panel); }
.social-rounds h3 { margin: 0 0 7px; font-size: 14px; font-weight: 650; }
.social-rounds ol { list-style: none; display: grid; gap: 6px; padding: 0; margin: 0; max-height: 215px; overflow: auto; }
.social-rounds li { display: grid; grid-template-columns: 73px minmax(0,1fr) 64px; align-items: center; gap: 8px; font-size: 12px; font-variant-numeric: tabular-nums; }
.social-rounds strong { text-align: right; }
.social-round-bar { height: 5px; border-radius: 3px; background: var(--panel-2); overflow: hidden; }
.social-round-bar i { display: block; height: 100%; background: var(--accent); }
/* the same toolbar as People and Buyer responses: 36 px controls, 10 px corners, 44 px on a phone */
.social-feed-controls { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.social-feed-search, .social-feed-controls select { min-height: 36px; border: 1px solid var(--line); border-radius: 10px; background: var(--panel); color: var(--text); font: inherit; font-size: 12.5px; }
.social-feed-controls select { padding: 0 8px; max-width: 100%; }
.social-feed-search { display: flex; align-items: center; flex: 1 1 240px; min-width: 0; gap: 8px; padding: 0 12px; color: var(--muted); }
.social-feed-search:focus-within { outline: 2px solid var(--accent); outline-offset: 1px; }
.social-feed-search input { flex: 1; align-self: stretch; min-width: 0; border: 0; outline: 0; background: none; color: var(--text); font: inherit; font-size: 13px; }
.social-feed-controls select:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
.social-posts { display: grid; gap: 12px; min-width: 0; }
.social-posts :deep(.ws-result-pager) { padding: 0; }
.sf-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px; }
.sf-head p, .sf-note { margin: 0; font-size: 12.5px; color: var(--muted); max-width: 60ch; }
.sf-mode { display: inline-flex; gap: 2px; padding: 3px; border: 1px solid var(--line); border-radius: 10px; background: var(--panel-2); }
.sf-mode button { display: inline-flex; align-items: center; gap: 6px; min-height: 32px; border: 0; background: none; border-radius: 7px; padding: 0 12px; font: inherit; font-size: 12.5px; color: var(--muted); cursor: pointer; }
.sf-mode button span { font-size: 11.5px; }
.sf-mode button[aria-pressed='true'] { background: var(--panel); color: var(--text); font-weight: 600; box-shadow: 0 1px 2px rgb(0 0 0 / 8%); }
.sf-mode button:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
@media (max-width: 600px) {
  .social-feed-search, .social-feed-controls select { min-height: 44px; }
  .social-feed-search { flex-basis: 100%; }
  .social-feed-controls select { flex: 1 1 0; min-width: 0; }
  .sf-mode button { min-height: 40px; }
}
</style>
