// Fills the chat's experiment form (and the agent's "a few details" card) from what a person types in the composer.
// Deterministic and local: no model call. It reads links, money, quoted ideas or "X vs Y", countries and cities
// (English and native names), languages, channels, people counts and a few sentence shapes ("it's a ... for ...").
// Whatever it cannot place is returned as `unplaced` so the form can ask where it goes.

// Word edges for Latin-script names; Japanese, Chinese or Thai text has no spaces, so only Latin letters, digits
// and combining marks count as "inside a word".
const before = '(?<![\\p{Script=Latin}\\p{Script=Cyrillic}\\p{N}])'
const after = '(?![\\p{Script=Latin}\\p{Script=Cyrillic}\\p{N}\\p{M}])'
const escape = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

// ---- places --------------------------------------------------------------------------------------------------
// name, aliases, cities, default ad language, currency. Names that are also ordinary words ("us", "turkey",
// "china", "LA") only count when typed with the capitals shown in CASED.
const PLACES = [
  ['United States', ['USA', 'U.S.A.', 'U.S.', 'US', 'America', 'United States of America', 'the States'], ['New York', 'NYC', 'Los Angeles', 'LA', 'San Francisco', 'Chicago', 'Austin', 'Seattle', 'Boston', 'Miami'], 'English', 'USD'],
  ['United Kingdom', ['UK', 'U.K.', 'Britain', 'Great Britain', 'England', 'Scotland', 'Wales'], ['London', 'Manchester', 'Birmingham', 'Edinburgh', 'Glasgow'], 'English', 'GBP'],
  ['Canada', [], ['Toronto', 'Vancouver', 'Montreal', 'Montréal', 'Calgary'], 'English', 'CAD'],
  ['Australia', [], ['Sydney', 'Melbourne', 'Brisbane', 'Perth'], 'English', 'AUD'],
  ['New Zealand', ['Aotearoa'], ['Auckland', 'Wellington'], 'English', 'NZD'],
  ['Ireland', ['Éire'], ['Dublin', 'Cork'], 'English', 'EUR'],
  ['India', ['Bharat', 'भारत', 'Hindustan'], ['Mumbai', 'Bombay', 'New Delhi', 'Delhi', 'Bengaluru', 'Bangalore', 'Chennai', 'Hyderabad', 'Kolkata', 'Pune', 'Ahmedabad', 'Jaipur', 'मुंबई', 'दिल्ली'], 'English', 'INR'],
  ['Nepal', ['नेपाल'], ['Kathmandu', 'काठमाडौं', 'Pokhara', 'Lalitpur', 'Biratnagar'], 'English', 'NPR'],
  ['Pakistan', ['پاکستان'], ['Karachi', 'Lahore', 'Islamabad'], 'English', 'PKR'],
  ['Bangladesh', ['বাংলাদেশ'], ['Dhaka', 'ঢাকা', 'Chittagong'], 'English', 'BDT'],
  ['Sri Lanka', [], ['Colombo', 'Kandy'], 'English', 'LKR'],
  ['Singapore', [], [], 'English', 'SGD'],
  ['Malaysia', [], ['Kuala Lumpur', 'KL', 'Penang'], 'English', 'MYR'],
  ['Indonesia', [], ['Jakarta', 'Bali', 'Surabaya', 'Bandung'], 'Indonesian', 'IDR'],
  ['Philippines', ['Pilipinas', 'Filipinas', 'the Philippines'], ['Metro Manila', 'Manila', 'Quezon City', 'Cebu', 'Davao'], 'English', 'PHP'],
  ['Vietnam', ['Việt Nam', 'Viet Nam'], ['Hanoi', 'Hà Nội', 'Ho Chi Minh City', 'Saigon', 'Sài Gòn'], 'Vietnamese', 'VND'],
  ['Thailand', ['ประเทศไทย'], ['Bangkok', 'กรุงเทพ', 'Chiang Mai'], 'Thai', 'THB'],
  ['Japan', ['日本', 'Nippon', 'Nihon'], ['Tokyo', '東京', 'Osaka', '大阪', 'Kyoto'], 'Japanese', 'JPY'],
  ['South Korea', ['Korea', '한국', '대한민국'], ['Seoul', '서울', 'Busan'], 'Korean', 'KRW'],
  ['China', ['中国', 'PRC'], ['Beijing', '北京', 'Shanghai', '上海', 'Shenzhen', 'Guangzhou'], 'Chinese', 'CNY'],
  ['United Arab Emirates', ['UAE', 'U.A.E.', 'the Emirates'], ['Dubai', 'Abu Dhabi', 'Sharjah'], 'English', 'AED'],
  ['Saudi Arabia', ['KSA', 'السعودية'], ['Riyadh', 'Jeddah'], 'Arabic', 'SAR'],
  ['Egypt', ['مصر', 'Misr'], ['Cairo', 'القاهرة', 'Alexandria'], 'Arabic', 'EGP'],
  ['Nigeria', [], ['Lagos', 'Abuja', 'Ibadan'], 'English', 'NGN'],
  ['Kenya', [], ['Nairobi', 'Mombasa', 'Kisumu', 'Nakuru'], 'English', 'KES'],
  ['South Africa', ['RSA', 'Mzansi'], ['Johannesburg', 'Joburg', 'Cape Town', 'Durban', 'Pretoria'], 'English', 'ZAR'],
  ['Germany', ['Deutschland'], ['Berlin', 'München', 'Munich', 'Hamburg', 'Köln', 'Cologne', 'Frankfurt'], 'German', 'EUR'],
  ['France', [], ['Paris', 'Lyon', 'Marseille', 'Toulouse'], 'French', 'EUR'],
  ['Spain', ['España', 'Espana'], ['Madrid', 'Barcelona', 'Valencia', 'Sevilla', 'Seville'], 'Spanish', 'EUR'],
  ['Italy', ['Italia'], ['Rome', 'Roma', 'Milan', 'Milano', 'Naples', 'Napoli', 'Turin'], 'Italian', 'EUR'],
  ['Netherlands', ['Nederland', 'Holland', 'the Netherlands'], ['Amsterdam', 'Rotterdam', 'Utrecht'], 'Dutch', 'EUR'],
  ['Sweden', ['Sverige'], ['Stockholm', 'Göteborg', 'Gothenburg'], 'Swedish', 'SEK'],
  ['Poland', ['Polska'], ['Warsaw', 'Warszawa', 'Kraków', 'Krakow'], 'Polish', 'PLN'],
  ['Turkey', ['Türkiye', 'Turkiye'], ['Istanbul', 'İstanbul', 'Ankara', 'Izmir'], 'Turkish', 'TRY'],
  ['Brazil', ['Brasil'], ['São Paulo', 'Sao Paulo', 'Rio de Janeiro', 'Brasília', 'Belo Horizonte'], 'Portuguese', 'BRL'],
  ['Mexico', ['México'], ['Mexico City', 'Ciudad de México', 'CDMX', 'Guadalajara', 'Monterrey'], 'Spanish', 'MXN'],
  ['Argentina', [], ['Buenos Aires', 'Córdoba', 'Rosario'], 'Spanish', 'ARS'],
  ['Colombia', [], ['Bogotá', 'Bogota', 'Medellín', 'Medellin', 'Cali'], 'Spanish', 'COP'],
  ['Chile', [], ['Santiago', 'Valparaíso'], 'Spanish', 'CLP'],
  ['Switzerland', ['Schweiz', 'Suisse', 'Svizzera'], ['Zürich', 'Zurich', 'Geneva', 'Genève', 'Basel'], 'German', 'CHF'],
  ['Portugal', [], ['Lisbon', 'Lisboa', 'Porto'], 'Portuguese', 'EUR'],
  ['Ghana', [], ['Accra', 'Kumasi'], 'English', 'GHS'],
  ['Uganda', [], ['Kampala'], 'English', 'UGX'],
  ['Tanzania', [], ['Dar es Salaam', 'Dodoma'], 'English', 'TZS'],
  ['Peru', ['Perú'], ['Lima', 'Cusco'], 'Spanish', 'PEN']
].map(([country, aliases, cities, language, currency]) => ({ country, aliases, cities, language, currency }))

const CASED = new Set(['US', 'U.S.', 'LA', 'KL', 'PRC', 'RSA', 'KSA', 'Turkey', 'China', 'Chile', 'Cork', 'Perth', 'Cali', 'Lima', 'Bali', 'Wales', 'Nice'])

// Every name, longest first so "New Delhi" beats "Delhi" and "Metro Manila" beats "Manila".
const PLACE_NAMES = PLACES.flatMap((p) => [
  [p.country, p, ''], ...p.aliases.map((a) => [a, p, '']), ...p.cities.map((c) => [c, p, c])
]).sort((a, b) => b[0].length - a[0].length)

const PLACE_RE = new RegExp(`${before}(${PLACE_NAMES.map(([n]) => escape(n)).join('|')})${after}`, 'giu')

export function placeInfo(country) {
  return PLACES.find((p) => p.country === country) || null
}
export function defaultLanguage(country) { return placeInfo(country)?.language || '' }
export function defaultCurrency(country) { return placeInfo(country)?.currency || '' }

export function findPlaces(text) {
  const found = []
  for (const m of String(text).matchAll(PLACE_RE)) {
    const raw = m[1]
    const entry = PLACE_NAMES.find(([n]) => n.toLowerCase() === raw.toLowerCase())
    if (!entry) continue
    if (CASED.has(entry[0]) && raw !== entry[0]) continue
    found.push({ country: entry[1].country, city: entry[2], index: m.index, length: raw.length, raw })
  }
  return found
}

// ---- money ---------------------------------------------------------------------------------------------------
const SYMBOLS = [
  ['US$', 'USD'], ['NZ$', 'NZD'], ['HK$', 'HKD'], ['A$', 'AUD'], ['C$', 'CAD'], ['S$', 'SGD'], ['R$', 'BRL'],
  ['KShs', 'KES'], ['KSh', 'KES'], ['Ksh', 'KES'], ['Rs.', 'INR'], ['Rs', 'INR'], ['Rp', 'IDR'], ['RM', 'MYR'],
  ['$', 'USD'], ['€', 'EUR'], ['£', 'GBP'], ['₹', 'INR'], ['¥', 'JPY'], ['₱', 'PHP'], ['₦', 'NGN'], ['₩', 'KRW'],
  ['₺', 'TRY'], ['৳', 'BDT'], ['₫', 'VND'], ['฿', 'THB'], ['₪', 'ILS'], ['रू', 'NPR'], ['रु', 'NPR']
]
const CODES = ['USD', 'EUR', 'GBP', 'INR', 'NPR', 'KES', 'PHP', 'NGN', 'AUD', 'CAD', 'SGD', 'AED', 'JPY', 'BRL', 'MXN',
  'ZAR', 'PKR', 'BDT', 'LKR', 'IDR', 'MYR', 'THB', 'VND', 'KRW', 'CNY', 'TRY', 'CHF', 'SEK', 'NOK', 'DKK', 'PLN',
  'EGP', 'SAR', 'NZD', 'HKD', 'GHS', 'UGX', 'TZS', 'ARS', 'COP', 'CLP', 'PEN']
const WORDS = [['dollars', 'USD'], ['dollar', 'USD'], ['bucks', 'USD'], ['euros', 'EUR'], ['euro', 'EUR'], ['pounds', 'GBP'],
  ['quid', 'GBP'], ['rupees', 'INR'], ['rupee', 'INR'], ['shillings', 'KES'], ['shilling', 'KES'], ['pesos', 'PHP'],
  ['naira', 'NGN'], ['yen', 'JPY'], ['rand', 'ZAR'], ['dirhams', 'AED'], ['ringgit', 'MYR']]
const NUM = '\\d{1,3}(?:[,.\\s]\\d{2,3})+(?:[.,]\\d{1,2})?|\\d+(?:[.,]\\d{1,2})?'
const SCALE = '\\s?(?:k|K|m|M|mn|lakhs?|lacs?|crores?|cr)(?![\\p{L}])'
const PREFIX = `(${SYMBOLS.map(([s]) => escape(s)).join('|')}|${CODES.join('|')})\\s?(${NUM})(${SCALE})?`
const SUFFIX = `(${NUM})(${SCALE})?\\s?(€|₹|£|¥|₱|${CODES.join('|')}|${WORDS.map(([w]) => w).join('|')})${after}`
const MONEY_RE = new RegExp(`${before}(?:${PREFIX}|${SUFFIX})`, 'giu')

function number(raw, currency) {
  let s = raw.replace(/\s/g, '')
  const comma = s.lastIndexOf(','), dot = s.lastIndexOf('.')
  if (comma >= 0 && dot >= 0) s = comma > dot ? s.replace(/\./g, '').replace(',', '.') : s.replace(/,/g, '')
  else if (comma >= 0) s = /,\d{3}$/.test(s) || /,\d{2},\d{3}/.test(s) ? s.replace(/,/g, '') : s.replace(',', '.')
  else if (dot >= 0 && /\.\d{3}$/.test(s) && (currency === 'EUR' || (s.match(/\./g) || []).length > 1)) s = s.replace(/\./g, '')
  return Number(s)
}
function scaled(value, scale) {
  const k = String(scale || '').trim().toLowerCase()
  if (!k) return value
  if (k === 'k') return value * 1e3
  if (k === 'm' || k === 'mn') return value * 1e6
  if (k.startsWith('lakh') || k.startsWith('lac')) return value * 1e5
  if (k.startsWith('crore') || k === 'cr') return value * 1e7
  return value
}
const symbolCode = (s) => SYMBOLS.find(([x]) => x.toLowerCase() === s.toLowerCase())?.[1] || (CODES.includes(s.toUpperCase()) ? s.toUpperCase() : '')

export function findMoney(text) {
  const out = []
  for (const m of String(text).matchAll(MONEY_RE)) {
    let currency, raw, scale
    if (m[1] !== undefined) {
      // a bare upper-case code must be typed in capitals ("php" in a sentence about code is not pesos)
      if (CODES.includes(m[1].toUpperCase()) && m[1] !== m[1].toUpperCase()) continue
      currency = symbolCode(m[1]); raw = m[2]; scale = m[3]
    } else {
      const unit = m[6]
      if (/^[a-z]{3}$/i.test(unit) && CODES.includes(unit.toUpperCase()) && unit !== unit.toUpperCase()) continue
      currency = symbolCode(unit) || WORDS.find(([w]) => w === unit.toLowerCase())?.[1] || ''
      raw = m[4]; scale = m[5]
    }
    const amount = scaled(number(raw, currency), scale)
    if (!currency || !Number.isFinite(amount)) continue
    out.push({ amount: Math.round(amount * 100) / 100, currency, index: m.index, length: m[0].length, raw: m[0] })
  }
  return out
}

// ---- links ---------------------------------------------------------------------------------------------------
const TLDS = 'com|app|io|co|ai|org|net|dev|in|uk|de|fr|es|it|nl|se|pl|ke|ph|np|ng|za|au|ca|nz|ie|sg|my|id|vn|th|jp|kr|cn|ae|sa|eg|br|mx|ar|cl|pe|eu|us|me|so|xyz|shop|store|tech|site|online|info|biz|health|fit|club|life|today|page|link|gg|tv|fm|ly|to|studio|design|agency|world|cloud|run|fitness'
const URL_RE = new RegExp(`(?<![@\\w.])(?:https?:\\/\\/[^\\s<>"'\`)\\]]+|(?:www\\.)?[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\\.[a-z0-9-]{1,63})*\\.(?:${TLDS})(?::\\d{2,5})?(?:\\/[^\\s<>"'\`)\\]]*)?)(?![\\w@])`, 'gi')

export function findUrls(text) {
  const out = []
  for (const m of String(text).matchAll(URL_RE)) {
    let raw = m[0].replace(/[.,;:!?]+$/, '')
    const href = /^https?:\/\//i.test(raw) ? raw : `https://${raw}`
    try {
      const url = new URL(href)
      if (url.username || url.password || !/^https?:$/.test(url.protocol)) continue
      out.push({ url: url.href.replace(/\/$/, url.pathname === '/' && !raw.endsWith('/') ? '' : '/'), host: url.hostname.replace(/^www\./, ''), index: m.index, length: raw.length })
    } catch { /* not a web address */ }
  }
  return out
}

// "fitloop.app" -> "Fitloop", "get-pocketcoach.co.uk" -> "Get Pocketcoach"
export function nameFromHost(host) {
  const first = String(host || '').replace(/^www\./, '').split('.')[0] || ''
  return first.split(/[-_]/).filter(Boolean).map((w) => w[0].toUpperCase() + w.slice(1)).join(' ')
}

// ---- ideas ---------------------------------------------------------------------------------------------------
const QUOTE_RE = /"([^"\n]{2,400})"|“([^”\n]{2,400})”|«([^»\n]{2,400})»|„([^“”\n]{2,400})[“”]|「([^」\n]{2,400})」|‘([^’\n]{2,400})’|(?<=^|[\s(:[,])'([^'\n]{2,400}?)'(?=$|[\s,.;:!?)\]])/gu

export function findQuotes(text) {
  return [...String(text).matchAll(QUOTE_RE)].map((m) => ({ text: m.slice(1).find((x) => x !== undefined).trim(), index: m.index, length: m[0].length }))
    .filter((q) => q.text)
}

const VS = /\s+(?:vs\.?|versus|v\.|or)\s+/i
function splitVs(clause) {
  const lead = /^(?:\s*(?:and|also|then|so|please|pls)\b)?\s*(?:i want to |we want to |let'?s |can you |please )?(?:test(?:ing)?|compare|comparing|try|trying|pit|check|between|headlines?|taglines?|ads?|ideas?|options?|versions?|subject lines?)\b[\s:]*(?:(?:headlines?|taglines?|ideas?|options?|versions?|subject lines?|between)\b[\s:]*)?/i
  const hasLead = lead.test(clause)
  let body = clause.replace(lead, '')
  // "our pricing page headlines: A vs B" keeps what follows the colon
  const colon = body.search(/\s(?:vs|versus|v\.|or)\s/i)
  if (colon > 0 && body.lastIndexOf(':', colon) >= 0) body = body.slice(body.lastIndexOf(':', colon) + 1)
  const parts = body.split(/\s+(?:vs\.?|versus|v\.)\s+/i)
  if (parts.length < 2) {
    // "X or Y" only counts after "test" / "compare", or the text would split ordinary sentences
    if (!hasLead) return []
    const ors = body.split(/\s+or\s+/i)
    if (ors.length < 2) return []
    return ors.map((p) => p.trim()).filter(Boolean)
  }
  return parts.map((p) => p.replace(/^(?:and|with)\s+/i, '').trim()).filter(Boolean)
}

// ---- languages, channels, decisions --------------------------------------------------------------------------
const LANGS = [
  ['English', ['English']], ['Spanish', ['Spanish', 'español', 'espanol', 'castellano']], ['French', ['French', 'français', 'francais']],
  ['German', ['German', 'Deutsch']], ['Portuguese', ['Portuguese', 'português', 'portugues']], ['Italian', ['Italian', 'italiano']],
  ['Dutch', ['Dutch', 'Nederlands']], ['Hindi', ['Hindi', 'हिन्दी', 'हिंदी', 'Hinglish']], ['Nepali', ['Nepali', 'नेपाली']],
  ['Bengali', ['Bengali', 'Bangla', 'বাংলা']], ['Urdu', ['Urdu', 'اردو']], ['Arabic', ['Arabic', 'العربية']],
  ['Chinese', ['Chinese', 'Mandarin', '中文']], ['Japanese', ['Japanese', '日本語']], ['Korean', ['Korean', '한국어']],
  ['Indonesian', ['Indonesian', 'Bahasa Indonesia', 'Bahasa']], ['Vietnamese', ['Vietnamese', 'Tiếng Việt']], ['Thai', ['Thai', 'ภาษาไทย']],
  ['Turkish', ['Turkish', 'Türkçe']], ['Polish', ['Polish', 'polski']], ['Swedish', ['Swedish', 'svenska']],
  ['Swahili', ['Swahili', 'Kiswahili']], ['Tagalog', ['Tagalog', 'Filipino', 'Taglish']], ['Tamil', ['Tamil', 'தமிழ்']]
]
const LANG_NAMES = LANGS.flatMap(([lang, names]) => names.map((n) => [n, lang])).sort((a, b) => b[0].length - a[0].length)
const LANG_ALT = LANG_NAMES.map(([n]) => escape(n)).join('|')
const LANG_RE = new RegExp(`${before}(?:(?:in|auf|en|em|written in|copy in|ads? in|language:?|speak(?:s|ing|ers)?)\\s+(${LANG_ALT})|(${LANG_ALT})(?:[- ]language|[- ]speaking| copy| ads?| version| speakers))${after}`, 'giu')

const PLATFORM_RE = [
  ['instagram', /\b(?:instagram|insta|reels)\b/i], ['instagram', /\bIG\b/], ['facebook', /\b(?:facebook|fb)\b/i], ['tiktok', /\btik ?tok\b/i],
  ['linkedin', /\blinked ?in\b/i], ['x', /\btwitter\b|\b(?:on|via) X\b|\bX\.com\b/], ['reddit', /\breddit\b|\bsubreddits?\b/i]
]

const RECIPES = [
  ['email', /\b(?:e-?mails?|subject lines?|newsletters?|preheaders?)\b/i],
  ['landing', /\blanding[- ]?pages?\b|\bhome ?page\b|\bhero section\b/i],
  ['saas', /\bfree trial\b|\btrial offer\b|\bsaas\b|\bcard (?:up ?front|required)\b/i],
  ['ecommerce', /\bshipping\b|\breturns? policy\b|\bcheckout\b|\be-?commerce\b|\bonline store\b/i],
  ['committee', /\bb2b\b|\bbuying committee\b|\bprocurement\b/i],
  ['concept', /\bproduct concept\b|\bpack(?:aging|age)? (?:design|concept)\b|\bconcept test\b|\bnew product idea\b/i],
  ['statement', /\bannouncement\b|\bpress release\b|\bcrisis\b|\bapology\b|\bstatement\b/i],
  ['job', /\bjob (?:post(?:ing)?|ad|description)\b|\bhiring\b|\bvacancy\b/i],
  ['appeal', /\bfundrais\w*|\bdonat\w*|\bcharity appeal\b/i],
  ['regional', /\bregional messaging\b|\blocali[sz]\w*|\btranslat\w*/i],
  ['ads', /\bads?\b|\bheadlines?\b|\btaglines?\b|\bad copy\b|\bcaptions?\b|\bcreatives?\b|\bslogans?\b/i]
]

// ---- key: value lines ----------------------------------------------------------------------------------------
const KEYS = [
  ['name', /^(?:product name|brand name|brand|name|company)$/],
  ['url', /^(?:link|url|site|website|web ?site|page|product page)$/],
  ['product', /^(?:product|what it is|what|description|about|one line|one-liner|pitch|offer)$/],
  ['audience', /^(?:audience|who|target|target audience|buyers|customers|for)$/],
  ['where', /^(?:where|country|market|region|location|city|geo)$/],
  ['language', /^(?:language|lang)$/],
  ['platform', /^(?:channel|platform|network)$/],
  ['people', /^(?:people|size|sample|sample size|panel|personas|buyers count|how many)$/],
  ['budget', /^(?:budget|spend|spend limit|spending limit|cap|max spend|limit)$/],
  ['adBudget', /^(?:ad budget|ads budget|media budget|advertising budget|campaign budget)$/],
  ['price', /^(?:price|pricing|cost)$/],
  ['variant', /^(?:(?:idea|version|variant|option|headline|ad)\s*)?([a-d1-4])$/]
]
const KV_RE = /(^|\n|;\s*)\s*([A-Za-z][A-Za-z -]{0,24}?)\s*[:=]\s*([^\n;]+)/g

const FILLER = new Set(('a an the and or but with for of in on at to from by it its it\'s is are was be this that these those i we our my me us you your ' +
  'please pls also just so then let\'s lets want would like can could should test testing compare comparing try link url budget spend ' +
  'vs versus called named here there some about around maybe ok okay hi hello thanks thank people buyers idea ideas version versions ' +
  'setup set up make run do using use need needs new').split(' '))

const clean = (s) => String(s || '').replace(/\s+/g, ' ').replace(/^[\s,;:.\-–—]+|[\s,;:\-–—]+$/g, '').trim()
const cap = (s) => (s ? s[0].toUpperCase() + s.slice(1) : s)

function moneyKind(text, m) {
  // only the words in the same clause as the amount decide what it is
  const start = Math.max(text.lastIndexOf(',', m.index), text.lastIndexOf(';', m.index), text.lastIndexOf('\n', m.index)) + 1
  const ends = [',', ';', '\n'].map((c) => text.indexOf(c, m.index + m.length)).filter((i) => i >= 0)
  const around = text.slice(start, ends.length ? Math.min(...ends) : text.length).toLowerCase()
  if (/(?:\/|\bper\b|\ba\b)\s*(?:mo|month|year|yr|week|day|user|seat)\b|\bpric(?:e|ed|ing)\b|\bcosts?\b|\bsubscription\b|\bplans?\b/.test(around)) return 'price'
  if (/\b(?:ads?|advert\w*|media|campaign|boost\w*|promot\w*|marketing)\b/.test(around)) return 'adBudget'
  if (m.currency === 'USD' && m.amount <= 100) return 'spend'
  return /\b(?:budget|spend|cap|limit|max)\b/.test(around) && m.currency === 'USD' && m.amount <= 100 ? 'spend' : 'adBudget'
}

function placeValue(text) {
  const places = findPlaces(text)
  const city = places.find((p) => p.city)
  const country = places[0]?.country || ''
  return { country: city?.country || country, region: city?.city || '' }
}

function audienceFrom(phrase) {
  let a = clean(phrase)
  for (const p of findPlaces(a)) a = a.replace(new RegExp(`\\s*(?:in|across|from|around)?\\s*${escape(p.raw)}`, 'iu'), '')
  a = clean(a.replace(/\b(?:link|url|test|budget|on (?:instagram|facebook|tiktok|linkedin|reddit))\b.*$/i, ''))
  return a.length >= 2 ? cap(a) : ''
}

/**
 * Read a typed message. Returns only what it found:
 * { url, name, nameFromUrl, product, audience, country, region, language, platform, people, spendLimit,
 *   adBudget: {amount, currency}, price, variants: [], recipe, unplaced }
 */
export function extractFields(input) {
  const text = String(input ?? '').slice(0, 12000)
  const out = {}
  const mask = new Uint8Array(text.length)
  const use = (i, n) => { for (let k = Math.max(0, i); k < Math.min(text.length, i + n); k++) mask[k] = 1 }
  const free = (i, n) => { for (let k = i; k < i + n; k++) if (mask[k]) return false; return true }

  // 1. "label: value" lines win over everything else
  const variantsByKey = []
  for (const m of text.matchAll(KV_RE)) {
    const label = m[2].trim().toLowerCase(), value = clean(m[3])
    const start = m.index + m[1].length
    const key = KEYS.find(([, re]) => re.test(label))
    if (!key || !value) continue
    use(start, m[0].length - m[1].length)
    const [field] = key
    if (field === 'variant') variantsByKey.push(value.replace(/^["“'‘]|["”'’]$/g, ''))
    else if (field === 'url') { const u = findUrls(value)[0]; if (u) { out.url = u.url; out.host = u.host } }
    else if (field === 'where') { const p = placeValue(value); if (p.country) Object.assign(out, p); else out.region = value }
    else if (field === 'language') out.language = LANG_NAMES.find(([n]) => n.toLowerCase() === value.toLowerCase())?.[1] || cap(value)
    else if (field === 'platform') out.platform = PLATFORM_RE.find(([, re]) => re.test(value))?.[0] || out.platform
    else if (field === 'people') { const n = parseInt(value, 10); if (Number.isFinite(n)) out.people = n }
    else if (field === 'budget' || field === 'adBudget') {
      const money = findMoney(value)[0] || (/^\d+(?:\.\d+)?$/.test(value) ? { amount: Number(value), currency: 'USD', index: 0, length: value.length } : null)
      if (money) {
        if (field === 'adBudget' || moneyKind(value, money) === 'adBudget') out.adBudget = { amount: money.amount, currency: money.currency }
        else out.spendLimit = money.amount
      }
    } else if (field === 'price') out.price = value
    else if (field === 'audience') out.audience = audienceFrom(value) || cap(value)
    else if (field === 'name') out.name = value
    else if (field === 'product') out.product = cap(value)
  }

  // 2. quoted ideas
  const quotes = findQuotes(text).filter((q) => free(q.index, q.length))
  for (const q of quotes) use(q.index, q.length)

  // 3. links (not inside quotes); "link fitloop.app" also uses the word "link"
  for (const u of findUrls(text)) {
    if (!free(u.index, u.length)) continue
    if (!out.url) { out.url = u.url; out.host = u.host }
    use(u.index, u.length)
    const lead = /(?:\b(?:link|url|site|website|at|on|page)\s*[:\-–]?\s*)$/i.exec(text.slice(Math.max(0, u.index - 12), u.index))
    if (lead) use(u.index - lead[0].length, lead[0].length)
  }

  // 4. money
  for (const m of findMoney(text)) {
    if (!free(m.index, m.length)) continue
    const kind = moneyKind(text, m)
    const lead = /(?:\b(?:ad budget|ads budget|budget|spend(?: limit)?|cap|limit|max|price|priced at|costs?|at)\s*(?:is|of|=|:)?\s*)$/i.exec(text.slice(Math.max(0, m.index - 20), m.index))
    const tail = /^\s*(?:(?:a|per|\/)\s*(?:mo|month|year|yr|week|day|user|seat)\b|budget\b|(?:in )?(?:ad|ads) budget\b|(?:spend )?limit\b|cap\b)/i.exec(text.slice(m.index + m.length))
    const start = m.index - (lead ? lead[0].length : 0), len = m.length + (lead ? lead[0].length : 0) + (tail ? tail[0].length : 0)
    use(start, len)
    if (kind === 'price' && !out.price) out.price = clean(text.slice(m.index, m.index + m.length + (tail ? tail[0].length : 0)))
    else if (kind === 'spend' && out.spendLimit == null) out.spendLimit = m.amount
    else if (kind === 'adBudget' && !out.adBudget) out.adBudget = { amount: m.amount, currency: m.currency }
  }

  // 5. people counts
  const people = /\b(\d{1,4})\s*(?:simulated\s+|fictional\s+)?(?:people|persons|buyers|personas|respondents|participants|testers|shoppers)\b|\b(?:panel|sample|audience|group) of (\d{1,4})\b|\bn\s*=\s*(\d{1,4})\b/i.exec(text)
  if (people && free(people.index, people[0].length) && out.people == null) {
    out.people = Number(people[1] || people[2] || people[3])
    use(people.index, people[0].length)
    const lead = /(?:\b(?:with|use|using|for|ask)\s+)$/i.exec(text.slice(Math.max(0, people.index - 8), people.index))
    if (lead) use(people.index - lead[0].length, lead[0].length)
  }

  // 6. channel
  if (!out.platform) for (const [id, re] of PLATFORM_RE) {
    const m = re.exec(text)
    if (m && free(m.index, m[0].length)) {
      out.platform = id; use(m.index, m[0].length)
      const lead = /(?:\b(?:on|via|for|through)\s+)$/i.exec(text.slice(Math.max(0, m.index - 9), m.index))
      if (lead) use(m.index - lead[0].length, lead[0].length)
      break
    }
  }

  // 7. language
  if (!out.language) for (const m of text.matchAll(LANG_RE)) {
    if (!free(m.index, m[0].length)) continue
    const name = m[1] || m[2]
    out.language = LANG_NAMES.find(([n]) => n.toLowerCase() === name.toLowerCase())[1]
    use(m.index, m[0].length)
    break
  }

  // 8. ideas from "X vs Y" (or "test X or Y") when nothing was quoted
  let variants = variantsByKey.length ? variantsByKey : quotes.map((q) => q.text)
  if (variants.length < 2) {
    const prepared = text.replace(/\bvs\./gi, 'vs ').replace(/\bv\.(?=\s)/g, 'vs ')
    const clauses = [...prepared.matchAll(/[^,;.\n!?]+/g)]
    for (const c of clauses) {
      if (!/\s(?:vs|versus|or)\s/i.test(c[0]) || !free(c.index, 1)) continue
      const parts = splitVs(c[0]).map((p) => clean(p)).filter((p) => p.length >= 2)
      if (parts.length >= 2) {
        // an idea can hold a comma ("Your inbox, finally quiet"): take the next short free piece too
        let end = c.index + c[0].length
        const more = /^,\s*([^,;.\n!?]{1,60})/.exec(prepared.slice(end))
        if (more && free(end, more[0].length) && more[1].trim().split(/\s+/).length <= 6
            && !/^(?:for|in|on|with|and|link|budget|audience|who|where|targeting|ads?|use|test|please|it|we)\b/i.test(more[1].trim())) {
          parts[parts.length - 1] = `${parts[parts.length - 1]}, ${clean(more[1])}`
          end += more[0].length
        }
        variants = [...variants, ...parts]
        use(c.index, end - c.index)
        break
      }
    }
  }
  if (variants.length) out.variants = variants.slice(0, 12)

  // 9. places: a city fills the country too; the first country named wins
  for (const p of findPlaces(text)) {
    if (!free(p.index, p.length)) continue
    if (!out.country) { out.country = p.country; if (p.city) out.region = p.city }
    else if (p.city && p.country === out.country && !out.region) out.region = p.city
    use(p.index, p.length)
    const lead = /(?:\b(?:in|across|from|around|for|market|targeting)\s+)$/i.exec(text.slice(Math.max(0, p.index - 11), p.index))
    if (lead) use(p.index - lead[0].length, lead[0].length)
  }

  // 10. name and one-line description: "X is a ...", "called X", "it's a ... for ..."
  const stops = '(?=\\s*(?:[,;.\\n!?]|$|\\s(?:link|url|at https?|test(?:ing)?|compare|budget|called|named|with \\d)\\b))'
  if (!out.name) {
    const called = /\b(?:called|named)\s+["“']?([\p{Lu}0-9][\p{L}\p{N}&'.+-]*(?:\s+[\p{Lu}0-9][\p{L}\p{N}&'.+-]*){0,3})/u.exec(text)
    // only a product's name: "a meal kit called X", "it's called X"; never "a mascot called X"
    const subject = called ? text.slice(Math.max(0, called.index - 40), called.index).toLowerCase() : ''
    const product = /\b(?:app|apps|product|brand|company|startup|service|tool|platform|shop|store|kit|course|game|business|site|website|newsletter|drink|snack|it(?:'s| is)?|we(?:'re| are)?|i(?:'m| am)? (?:building|selling|launching)|subscription|box|label|line|range|studio|agency|clinic|gym|cafe|café|restaurant)\s*$/
    if (called && free(called.index, called[0].length) && product.test(subject.replace(/\s+(?:is|was)\s*$/, ''))) { out.name = clean(called[1].replace(/["”']$/, '')); use(called.index, called[0].length) }
  }
  const pronoun = /^(?:it|this|that|we|our|my|they|he|she|there|here|i)$/i
  const isA = new RegExp(`(?:^|[.!?\\n]\\s*)([\\p{Lu}][\\p{L}\\p{N}&'+-]*(?:\\s+[\\p{Lu}][\\p{L}\\p{N}&'+-]*){0,2})\\s+(?:is|are)\\s+((?:an?|the)\\s+[^,;.\\n!?]+?)${stops}`, 'u')
  const named = isA.exec(text)
  if (named && !pronoun.test(named[1]) && free(text.indexOf(named[1], named.index), 1)) {
    if (!out.name) out.name = named[1]
    if (!out.product) out.product = named[2]
    use(named.index, named[0].length)
  }
  if (!out.product) {
    const re = new RegExp(`\\b(?:it'?s|it is|this is|we(?:'re| are)|we (?:make|sell|build|run|offer|have)|i(?:'m| am) (?:building|selling|launching)|selling|launching|building|product is)\\s+((?:an?|the|our)\\s+[^,;.\\n!?]+?)${stops}`, 'iu')
    const m = re.exec(text)
    if (m) { out.product = m[1]; use(m.index, m[0].length) }
  }
  if (out.product) {
    let p = clean(out.product.replace(/^our\s+/i, 'a '))
    const forPart = /\s+(?:for|aimed at|targeting)\s+(.+)$/i.exec(p)
    if (forPart && !out.audience) out.audience = audienceFrom(forPart[1])
    // the place belongs to the audience, not the product line
    for (const pl of findPlaces(p)) p = clean(p.replace(new RegExp(`\\s*(?:in|across|from)?\\s*${escape(pl.raw)}.*$`, 'iu'), ''))
    out.product = cap(p)
  }
  if (!out.audience) {
    const m = /\b(?:for|targeting|aimed at|audience is|selling to|aimed towards)\s+((?:[\p{Ll}\d][\p{L}\p{N}'-]*\s*){1,8}?)(?=\s*(?:[,;.\n!?]|$|\s(?:in|across|on|link|test|with|budget)\b))/u.exec(text)
    if (m && free(m.index, 1) && !/^(?:\d|a\b|an\b|the\b|my\b|our\b|me\b|us\b)/i.test(m[1])) { out.audience = audienceFrom(m[1]); use(m.index, m[0].length) }
  }
  if (!out.audience) {
    // "nurses in Lagos", "young mums in Madrid": the words in front of a place
    for (const p of findPlaces(text)) {
      const start = Math.max(text.lastIndexOf(',', p.index), text.lastIndexOf(';', p.index), text.lastIndexOf('\n', p.index), text.lastIndexOf('.', p.index - 2)) + 1
      const m = /^\s*((?:[\p{L}][\p{L}'-]*\s+){0,4}?[\p{L}][\p{L}'-]*)\s+(?:in|across|from|around|aus|en|em|in der|à)\s+$/u.exec(text.slice(start, p.index))
      if (m && free(start, 1) && !/^(?:it|we|i|this|test|ads?|budget|link|use|post|run)\b/i.test(m[1])) { out.audience = cap(clean(m[1])); use(start, p.index - start); break }
    }
  }
  if (out.audience === '') delete out.audience
  if (!out.name && out.host) out.nameFromUrl = nameFromHost(out.host)

  // 11. what kind of decision
  for (const [id, re] of RECIPES) if (re.test(text)) { out.recipe = id; break }

  // what is left over, minus filler words
  let rest = ''
  for (let k = 0; k < text.length; k++) rest += mask[k] ? ' ' : text[k]
  const words = rest.split(/[\s,;.!?:()"“”'‘’\-–—/]+/).filter((w) => w && !FILLER.has(w.toLowerCase()) && !/^\d+$/.test(w))
  const meaningful = words.filter((w) => w.length > 2)
  if (meaningful.length >= 2) out.unplaced = clean(rest.replace(/\s{2,}/g, ' … ').replace(/^(?:\s*…\s*)+|(?:\s*…\s*)+$/g, ''))
  delete out.host
  return out
}

export function isQuestion(text) {
  const t = String(text || '').trim()
  return /\?\s*$/.test(t) || /^(?:what|why|how|when|where|who|which|can|could|should|would|is|are|do|does|will|explain|help)\b/i.test(t)
}

export function hasAny(found) {
  return Object.keys(found || {}).some((k) => k !== 'unplaced')
}

// ---- applying to the experiment form -------------------------------------------------------------------------
export const MIN_IDEAS = 2, MAX_IDEAS = 4
const LETTERS = 'ABCD'
export const ideaId = (i) => `v${i + 1}`
export function blankIdea(i) { return { id: ideaId(i), label: `Version ${LETTERS[i]}`, text: '' } }

/**
 * Merge what was found into the form. Typed values replace earlier ones; a name read from a link only fills an empty
 * name. Language and currency follow the country while the person has not chosen them (form.auto.language/currency).
 * Returns { form, changed: [field keys], dropped: number of ideas over the limit }.
 */
export function applyFill(form, found, { setRecipe = true } = {}) {
  const next = JSON.parse(JSON.stringify(form))  // plain copy: the form may be a Vue proxy
  next.auto = { language: true, currency: true, ...(form.auto || {}) }
  const changed = new Set()
  const set = (key, value) => { if (value === undefined || value === null || value === '') return; if (next[key] !== value) { next[key] = value; changed.add(key) } }
  if (found.recipe && setRecipe && !next.recipe) set('recipe', found.recipe)
  set('name', found.name)
  if (!next.name && found.nameFromUrl) set('name', found.nameFromUrl)
  set('source_url', found.url)
  set('product', found.product)
  if (found.price && !String(next.facts || '').includes(found.price)) set('facts', [next.facts, `Price: ${found.price}`].filter(Boolean).join('\n'))
  set('audience', found.audience)
  if (found.country) {
    set('country', found.country)
    if (found.region !== undefined && found.region !== next.region) set('region', found.region)
    if (!found.language && next.auto.language && defaultLanguage(found.country)) set('language', defaultLanguage(found.country))
    if (!found.adBudget && next.auto.currency && defaultCurrency(found.country)) set('currency', defaultCurrency(found.country))
  } else if (found.region) set('region', found.region)
  if (found.language) { set('language', found.language); next.auto.language = false }
  set('platform', found.platform)
  const notes = []
  if (found.people != null) {
    const n = Math.round(found.people), kept = Math.min(60, Math.max(4, n))
    if (kept !== n) notes.push(n > 60 ? `${n} people is more than one comparison takes, so it is set to 60` : `${n} people is too few, so it is set to 4`)
    set('people', kept)
  }
  if (found.spendLimit != null) set('spend_limit', found.spendLimit)
  if (found.adBudget) { set('ad_budget', found.adBudget.amount); set('currency', found.adBudget.currency); next.auto.currency = false }
  let dropped = 0
  const ideas = (found.variants || []).filter(Boolean)
  if (ideas.length) {
    const current = next.variants?.length ? next.variants : [blankIdea(0), blankIdea(1)]
    let list
    if (ideas.length >= MIN_IDEAS) {
      dropped = Math.max(0, ideas.length - MAX_IDEAS)
      list = ideas.slice(0, MAX_IDEAS).map((text, i) => ({ ...(current[i] || blankIdea(i)), id: ideaId(i), text }))
    } else {
      list = current.map((v) => ({ ...v }))
      const empty = list.findIndex((v) => !String(v.text || '').trim())
      if (empty >= 0) list[empty].text = ideas[0]
      else if (list.length < MAX_IDEAS) list.push({ ...blankIdea(list.length), text: ideas[0] })
      else dropped = 1
    }
    if (JSON.stringify(list) !== JSON.stringify(next.variants)) { next.variants = list; changed.add('variants') }
    if (!next.recipe && setRecipe) set('recipe', 'ads')
  }
  return { form: next, changed: [...changed], dropped, notes }
}

export const FIELD_LABELS = {
  recipe: 'Decision', name: 'Name', source_url: 'Link', product: 'One line', facts: 'Details', audience: 'Who',
  country: 'Country', region: 'City or region', language: 'Language', platform: 'Channel', variants: 'Ideas',
  people: 'People', spend_limit: 'Spend limit', ad_budget: 'Ad budget', currency: 'Currency'
}

// ---- the agent's "a few details" card ------------------------------------------------------------------------
const FIELD_HINTS = [
  ['url', /\b(?:url|link|website|site|page|domain)\b/],
  ['adBudget', /\b(?:ad|ads|media|advertising) budget\b/],
  ['budget', /\b(?:budget|spend|cap|cost limit|max spend)\b/],
  ['people', /\b(?:people|personas|sample|size|how many|count|respondents|participants)\b/],
  ['country', /\b(?:country|market|where|location|region|geo|city)\b/],
  ['language', /\blanguage\b/],
  ['platform', /\b(?:platform|channel|network)\b/],
  ['variants', /\b(?:variants?|ideas?|versions?|messages?|headlines?|captions?|options?|copy|creatives?|subject lines?|posts?)\b/],
  ['audience', /\b(?:audience|who|buyers?|customers?|segments?|targets?)\b/],
  ['price', /\bpric(?:e|es|ing)\b/],
  ['name', /\b(?:name|brand|company)\b/],
  ['product', /\b(?:product|describe|description|what|offer|brief|service|about)\b/]
]

function valueFor(kind, found, field) {
  const list = field.type === 'list' || field.type === 'textarea'
  switch (kind) {
    case 'url': return found.url
    case 'adBudget': return found.adBudget?.amount
    case 'budget': return found.spendLimit ?? found.adBudget?.amount
    case 'people': return found.people
    case 'country': return found.region ? `${found.region}, ${found.country}` : found.country
    case 'language': return found.language
    case 'platform': return found.platform
    case 'variants': return found.variants?.length ? (list ? found.variants.join('\n') : found.variants[0]) : undefined
    case 'audience': return found.audience
    case 'price': return found.price
    case 'name': return found.name || found.nameFromUrl
    case 'product': return found.product
    default: return undefined
  }
}

function optionFor(field, value, text) {
  const options = field.options || []
  const hay = String(value ?? text).toLowerCase()
  return options.find((o) => String(o.value).toLowerCase() === hay || String(o.label).toLowerCase() === hay)
    || options.find((o) => new RegExp(`${before}${escape(String(o.label).toLowerCase())}${after}`, 'u').test(String(text).toLowerCase()))
    || options.find((o) => new RegExp(`${before}${escape(String(o.value).toLowerCase())}${after}`, 'u').test(String(text).toLowerCase()))
}

/**
 * Answer an agent form card from typed text. fields: [{name, label, type, required, options}].
 * Returns { values, changed: [field names] }. Only fields it can place change.
 */
export function fillFields(fields = [], text = '', values = {}) {
  const next = { ...values }
  const changed = []
  const put = (f, v) => {
    if (v === undefined || v === null || v === '') return
    const value = f.type === 'number' ? Number(v) : String(v)
    if (f.type === 'number' && !Number.isFinite(value)) return
    if (next[f.name] !== value) { next[f.name] = value; changed.push(f.name) }
  }
  // "Label: value" lines naming a field directly
  const direct = new Set()
  for (const m of String(text).matchAll(/(^|\n|;\s*)\s*([^:\n;=]{1,40}?)\s*[:=]\s*([^\n;]+)/g)) {
    const label = m[2].trim().toLowerCase()
    const f = fields.find((x) => String(x.name).toLowerCase() === label || String(x.label || '').toLowerCase() === label
      || String(x.label || '').toLowerCase().startsWith(label))
    if (!f) continue
    const value = clean(m[3])
    if (f.type === 'select') { const o = optionFor(f, value, value); if (o) put(f, o.value) } else put(f, value)
    direct.add(f.name)
  }
  const found = extractFields(text)
  const taken = new Set()
  for (const f of fields) {
    if (direct.has(f.name)) continue
    if (f.type === 'select') {
      const o = optionFor(f, null, text)
      if (o) put(f, o.value)
      continue
    }
    const hay = `${f.name} ${f.label || ''}`.replace(/_/g, ' ').toLowerCase()
    const kind = FIELD_HINTS.find(([k, re]) => re.test(hay) && !taken.has(k) && valueFor(k, found, f) !== undefined)?.[0]
    if (!kind) continue
    taken.add(kind)
    put(f, valueFor(kind, found, f))
  }
  // one empty text field and nothing placed: the message is the answer
  if (!changed.length) {
    const open = fields.filter((f) => f.type !== 'select' && f.type !== 'number' && !String(next[f.name] ?? '').trim())
    if (open.length === 1 && String(text).trim()) put(open[0], String(text).trim())
  }
  return { values: next, changed }
}
