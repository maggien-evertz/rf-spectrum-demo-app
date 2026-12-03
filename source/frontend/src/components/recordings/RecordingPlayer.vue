<script setup>
// Plays back one band recording on the Recordings page as a moving trace +
// waterfall (the Waterfall page's WaterfallView) with a seekable timeline.
// Rows are fetched in chunks around the playhead, so a long recording is never
// downloaded whole; a running recording can be followed live.
// Props: recording, startAt (seconds, from ?t=). Emits 'position' (seconds or
// null) while paused. Uses recordingsStore (fetchTimes, fetchRows,
// fetchOverview) and prefsStore. Playback speed is saved in localStorage.
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { storeToRefs } from 'pinia'
import WaterfallView from '@/components/spectrum/WaterfallView.vue'
import { useRecordingsStore } from '@/stores/recordingsStore'
import { usePrefsStore } from '@/stores/prefsStore'
import { DEFAULT_QUANT, autoRange, buildLut, colAt, decodeRow, findPeak, formatMhz, maxHold, toDbm, PALETTES } from '@/utils/waterfall'
import { CHUNK_ROWS, chunkOf, chunksFor, formatDuration, gatherTail, indexAtTime } from '@/utils/recording'
import { loadReference, overlaps, resampleTo, saveReference } from '@/utils/compare'

const props = defineProps({
	recording: { type: Object, required: true },
	startAt: { type: Number, default: null },     // seconds from the start (link ?t=)
})
const emit = defineEmits(['position'])

const store = useRecordingsStore()
const prefsStore = usePrefsStore()
const { waterfall: wfp } = storeToRefs(prefsStore)

const WINDOW_ROWS = 240         // waterfall history shown behind the playhead
const SPEEDS = [0.25, 0.5, 1, 2, 5, 10, 30, 60]
const OVERVIEW_BINS = 480
const MAX_CHUNKS = 40           // ~8 MB of decoded rows at 1001 points
const MARKER_COLORS = ['#f472b6', '#a3e635', '#38bdf8', '#fbbf24', '#c084fc', '#fb7185']

const times = shallowRef([])
const rows = shallowRef([])
const quant = ref(DEFAULT_QUANT)
const playhead = ref(0)
const playing = ref(false)
const speed = ref((() => { try { const v = Number(localStorage.getItem('rfdemo.recordings.speed')); return SPEEDS.includes(v) ? v : 1 } catch { return 1 } })())
watch(speed, (v) => { try { localStorage.setItem('rfdemo.recordings.speed', String(v)) } catch { /* not remembered */ } })
const follow = ref(false)
const view = ref(null)
const dbMin = ref(-110)
const dbMax = ref(-20)
const ranged = ref(false)
const markers = ref([])
const overview = shallowRef(null)
const loadError = ref('')
const loading = ref(true)
const stripEl = ref(null)

const chunks = new Map()        // chunk number -> decoded rows (insertion order = LRU)
const inflight = new Map()
let shownIndex = -1
let raf = 0
let lastFrame = 0
let lastRefresh = 0
let liveTimer = null
let ovTimer = null
let gen = 0
let markerSeq = 0

const id = computed(() => props.recording.id)
const isLive = computed(() => !!props.recording.active)
const t0 = computed(() => times.value[0] ?? props.recording.started_epoch)
const t1 = computed(() => times.value[times.value.length - 1] ?? t0.value)
const index = computed(() => indexAtTime(times.value, playhead.value))
const latest = computed(() => rows.value[rows.value.length - 1] || null)
const held = computed(() => (wfp.value.showMaxHold ? maxHold(rows.value) : null))
const pct = computed(() => (t1.value > t0.value ? ((playhead.value - t0.value) / (t1.value - t0.value)) * 100 : 0))
// Seconds since the shown row when the recording paused (equipment test, analyzer error).
const gapS = computed(() => {
	const i = index.value
	return i >= 0 && playhead.value - times.value[i] > 3 ? playhead.value - times.value[i] : 0
})

// ------------------------------------------------------------------- data

function chunkStale(c) {
	const got = chunks.get(c)
	// A chunk fetched mid-write is short; refetch once later rows exist.
	return !got || (got.length < CHUNK_ROWS && c * CHUNK_ROWS + got.length < times.value.length)
}

function loadChunk(c) {
	if (inflight.has(c)) return inflight.get(c)
	const myGen = gen
	const p = store.fetchRows(id.value, c * CHUNK_ROWS, CHUNK_ROWS)
		.then((data) => {
			if (myGen !== gen) return
			quant.value = data.quant || DEFAULT_QUANT
			chunks.delete(c)
			chunks.set(c, data.rows.map(decodeRow))
			while (chunks.size > MAX_CHUNKS) chunks.delete(chunks.keys().next().value)
			loadError.value = ''
			refreshWindow(true)
		})
		.catch((e) => { if (myGen === gen) loadError.value = `Could not load sweeps: ${e.message}` })
		.finally(() => inflight.delete(c))
	inflight.set(c, p)
	return p
}

function refreshWindow(force = false) {
	const idx = index.value
	if (idx < 0) {
		rows.value = []
		shownIndex = -1
		return
	}
	if (idx === shownIndex && !force) return
	const first = Math.max(0, idx - WINDOW_ROWS + 1)
	const need = chunksFor(first, idx).filter(chunkStale)
	const next = chunkOf(idx) + 1
	if (playing.value && next * CHUNK_ROWS < times.value.length && chunkStale(next)) need.push(next)
	need.forEach(loadChunk)
	const got = gatherTail(chunks, first, idx)
	if (got.length) {
		rows.value = got
		shownIndex = got.length === idx - first + 1 ? idx : -1
		if (!ranged.value) fitColours()
	}
}

async function loadTimes() {
	const myGen = gen
	const data = await store.fetchTimes(id.value, times.value.length)
	if (myGen !== gen) return
	if (data.times.length) times.value = times.value.concat(data.times)
}

async function loadOverview() {
	const myGen = gen
	try {
		const data = await store.fetchOverview(id.value, OVERVIEW_BINS)
		if (myGen === gen) overview.value = data
	} catch {
		// The timeline stays blank; playback does not need it.
	}
}

async function init() {
	gen++
	stopLoop()
	chunks.clear()
	inflight.clear()
	times.value = []
	rows.value = []
	shownIndex = -1
	overview.value = null
	markers.value = []
	view.value = null
	ranged.value = false
	loadError.value = ''
	loading.value = true
	playing.value = false
	try {
		await loadTimes()
	} catch (e) {
		loadError.value = `Could not load the recording: ${e.message}`
	}
	loading.value = false
	const at = props.startAt
	follow.value = isLive.value && at == null
	playhead.value = follow.value ? t1.value : at != null ? Math.min(t1.value, t0.value + at) : t0.value
	refreshWindow(true)
	loadOverview()
	clearInterval(liveTimer)
	clearInterval(ovTimer)
	if (isLive.value) {
		liveTimer = setInterval(pollLive, 1000)
		ovTimer = setInterval(loadOverview, 15000)
	}
}

async function pollLive() {
	try {
		await loadTimes()
	} catch {
		return
	}
	if (follow.value) {
		playhead.value = t1.value
		refreshWindow(true)
	}
	if (!isLive.value) {
		clearInterval(liveTimer)
		clearInterval(ovTimer)
		loadOverview()
	}
}

watch(id, init)
watch(isLive, (live) => { if (!live) pollLive() })
onMounted(init)
onBeforeUnmount(() => {
	gen++
	stopLoop()
	clearInterval(liveTimer)
	clearInterval(ovTimer)
	window.removeEventListener('keydown', onKey)
})

// --------------------------------------------------------------- playback

function frame(ts) {
	raf = 0
	if (!playing.value) return
	const dt = lastFrame ? Math.min(0.25, (ts - lastFrame) / 1000) : 0
	lastFrame = ts
	let next = playhead.value + dt * speed.value
	if (next >= t1.value) {
		next = t1.value
		if (isLive.value) {
			follow.value = true
		}
		playing.value = false
	}
	playhead.value = next
	// The waterfall image is rebuilt per row; limit to ~30 per second.
	if (ts - lastRefresh > 33 || !playing.value) {
		lastRefresh = ts
		refreshWindow()
	}
	if (playing.value) raf = requestAnimationFrame(frame)
}

function stopLoop() {
	if (raf) cancelAnimationFrame(raf)
	raf = 0
}

function play() {
	if (!times.value.length) return
	if (playhead.value >= t1.value) playhead.value = t0.value
	follow.value = false
	playing.value = true
	lastFrame = 0
	stopLoop()
	raf = requestAnimationFrame(frame)
}

function pause() {
	playing.value = false
	stopLoop()
}

function togglePlay() {
	if (playing.value) pause()
	else play()
}

function seek(t) {
	follow.value = false
	playhead.value = Math.max(t0.value, Math.min(t1.value, t))
	refreshWindow()
}

function stepRow(delta) {
	pause()
	const i = Math.max(0, Math.min(times.value.length - 1, index.value + delta))
	if (times.value.length) seek(times.value[i])
}

function goLive() {
	pause()
	follow.value = true
	playhead.value = t1.value
	refreshWindow(true)
}

function onKey(e) {
	if (['INPUT', 'SELECT', 'TEXTAREA'].includes(e.target?.tagName)) return
	if (e.key === ' ') { e.preventDefault(); togglePlay() }
	else if (e.key === 'ArrowLeft') { e.preventDefault(); e.shiftKey ? seek(playhead.value - 10) : stepRow(-1) }
	else if (e.key === 'ArrowRight') { e.preventDefault(); e.shiftKey ? seek(playhead.value + 10) : stepRow(1) }
	else if (e.key === 'Home') seek(t0.value)
	else if (e.key === 'End') (isLive.value ? goLive() : seek(t1.value))
}
onMounted(() => window.addEventListener('keydown', onKey))

// --------------------------------------------------------------- timeline

let seeking = false
function stripTime(e) {
	const r = stripEl.value.getBoundingClientRect()
	return t0.value + Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)) * (t1.value - t0.value)
}
function stripDown(e) {
	if (!times.value.length) return
	seeking = true
	stripEl.value.setPointerCapture(e.pointerId)
	seek(stripTime(e))
}
function stripMove(e) {
	if (seeking) seek(stripTime(e))
}
function stripUp() {
	seeking = false
}

// The page keeps ?t= in the address while paused so the link reopens here.
watch([playing, playhead], () => {
	if (!playing.value && times.value.length) emit('position', follow.value ? null : Math.round(playhead.value - t0.value))
})

const overviewCanvas = ref(null)
// The overview covers [ov.t0, ov.t1]. While recording the timeline outgrows it,
// so it is drawn over its share of the width only.
const overviewWidthPct = computed(() => {
	const ov = overview.value
	if (!ov || !(t1.value > t0.value)) return 100
	return Math.min(100, ((ov.t1 - t0.value) / (t1.value - t0.value)) * 100)
})

function drawOverview() {
	const el = overviewCanvas.value
	const ov = overview.value
	if (!el || !ov || !ov.cols) return
	const lut = buildLut(wfp.value.palette, dbMin.value, dbMax.value, ov.quant || DEFAULT_QUANT)
	el.width = ov.bins
	el.height = ov.cols
	const ctx = el.getContext('2d')
	const img = ctx.createImageData(ov.bins, ov.cols)
	const px = img.data
	ov.rows.forEach((b64, x) => {
		const bin = b64 ? atob(b64) : null
		for (let c = 0; c < ov.cols; c++) {
			const o = ((ov.cols - 1 - c) * ov.bins + x) * 4    // high frequencies at the top
			if (!bin) { px[o] = 26; px[o + 1] = 26; px[o + 2] = 26; px[o + 3] = 255; continue }
			const k = bin.charCodeAt(c) * 4
			px[o] = lut[k]; px[o + 1] = lut[k + 1]; px[o + 2] = lut[k + 2]; px[o + 3] = 255
		}
	})
	ctx.putImageData(img, 0, 0)
}
watch([overview, () => wfp.value.palette, dbMin, dbMax], drawOverview, { flush: 'post' })

// ----------------------------------------------------------------- display

function fitColours() {
	const r = autoRange(rows.value, quant.value, WINDOW_ROWS)
	if (r) {
		dbMin.value = r.dbMin
		dbMax.value = r.dbMax
		ranged.value = true
	}
}

function onSelect(sel) {
	view.value = { lo: sel.lo, hi: sel.hi }
}

function addMarker(mhz) {
	if (!latest.value) return
	if (markers.value.length >= MARKER_COLORS.length) markers.value.shift()
	const used = new Set(markers.value.map((m) => m.color))
	const color = MARKER_COLORS.find((c) => !used.has(c)) || MARKER_COLORS[0]
	markerSeq++
	markers.value = [...markers.value, { id: markerSeq, mhz, color, label: `M${markerSeq}` }]
}

function peakMarker() {
	const r = latest.value
	if (!r) return
	const lo = view.value?.lo ?? r.startMhz
	const hi = view.value?.hi ?? r.startMhz + r.stepMhz * (r.n - 1)
	const p = findPeak(r, held.value || r.q, lo, hi)
	if (p) addMarker(p.mhz)
}

function markerLevel(m) {
	const r = latest.value
	return r ? toDbm(r.q[colAt(r, m.mhz)], quant.value) : null
}
function markerMax(m) {
	const h = held.value
	const r = latest.value
	return h && r ? toDbm(h[colAt(r, m.mhz)], quant.value) : null
}

// Trace compare, shared with the Waterfall page: freeze this moment as the
// reference, or show the Waterfall's reference here.
const reference = ref(loadReference())
const refQ = computed(() => (reference.value && latest.value && overlaps(reference.value, latest.value) ? resampleTo(reference.value, latest.value) : null))
function setReference() {
	const r = latest.value
	if (!r) return
	const q = wfp.value.showMaxHold && held.value ? held.value : r.q
	const refTrace = { startMhz: r.startMhz, stepMhz: r.stepMhz, n: r.n, q: new Uint8Array(q),
		label: `${props.recording.name} @ ${formatDuration(playhead.value - t0.value)}` }
	reference.value = refTrace
	saveReference(refTrace)
}
function clearReference() {
	reference.value = null
	saveReference(null)
}

const span = computed(() => props.recording.high_mhz - props.recording.low_mhz)
const clock = computed(() => (times.value.length ? prefsStore.formatTime(new Date(playhead.value * 1000)) : '—'))
</script>

<template>
	<div class="player">
		<div class="controls">
			<div class="group">
				<button class="isr-btn sm" title="Start (Home)" :disabled="!times.length" @click="seek(t0)"><icon list="fas" name="backward-fast" /></button>
				<button class="isr-btn sm" title="Previous sweep (←)" :disabled="!times.length" @click="stepRow(-1)"><icon list="fas" name="backward-step" /></button>
				<button class="isr-btn sm play" :title="playing ? 'Pause (Space)' : 'Play (Space)'" :disabled="!times.length" @click="togglePlay">
					<icon list="fas" :name="playing ? 'pause' : 'play'" /> {{ playing ? 'Pause' : 'Play' }}
				</button>
				<button class="isr-btn sm" title="Next sweep (→)" :disabled="!times.length" @click="stepRow(1)"><icon list="fas" name="forward-step" /></button>
				<button v-if="!isLive" class="isr-btn sm" title="End (End)" :disabled="!times.length" @click="seek(t1)"><icon list="fas" name="forward-fast" /></button>
				<button v-else class="isr-btn sm live-btn" :class="{ on: follow }" title="Follow the recording as it is made" @click="goLive">
					<span class="dot" /> Live
				</button>
				<select v-model.number="speed" title="Playback speed">
					<option v-for="s in SPEEDS" :key="s" :value="s">{{ s }}×</option>
				</select>
			</div>
			<div class="readout">
				<strong>{{ clock }}</strong>
				<span>{{ formatDuration(playhead - t0) }} / {{ formatDuration(t1 - t0) }}</span>
				<span v-if="times.length">Sweep {{ Math.max(0, index) + 1 }} of {{ times.length }}</span>
				<span v-if="gapS" class="warn">No sweeps for {{ formatDuration(gapS) }} here (recording paused)</span>
			</div>
			<div class="group right">
				<span class="lbl">Colours</span>
				<select v-model="wfp.palette">
					<option v-for="(p, k) in PALETTES" :key="k" :value="k">{{ p.label }}</option>
				</select>
				<input v-model.number="dbMin" type="number" class="db" title="Bottom of the colour scale (dBm)" />
				<input v-model.number="dbMax" type="number" class="db" title="Top of the colour scale (dBm)" />
				<button class="isr-btn sm" title="Fit the colours to what is on screen" @click="fitColours">Auto</button>
				<label class="check" title="Highest level per frequency over the shown history"><input v-model="wfp.showMaxHold" type="checkbox" /> Max hold</label>
				<button class="isr-btn sm" :disabled="!latest" title="Mark the strongest signal in view" @click="peakMarker"><icon list="fas" name="location-dot" /> Peak</button>
				<button class="isr-btn sm" :disabled="!view" @click="view = null"><icon list="fas" name="magnifying-glass-minus" /> Reset zoom</button>
				<button class="isr-btn sm" :disabled="!latest" title="Use this moment as the reference trace (also shown on the Waterfall page)" @click="setReference"><icon list="fas" name="thumbtack" /> Reference</button>
				<button v-if="reference" class="isr-btn sm" :title="`Clear reference (${reference.label})`" @click="clearReference"><icon list="fas" name="xmark" /></button>
			</div>
		</div>

		<div
			ref="stripEl"
			class="timeline"
			title="Click or drag to jump. The strip is the whole recording: time left to right, frequency bottom to top."
			@pointerdown="stripDown"
			@pointermove="stripMove"
			@pointerup="stripUp"
			@pointercancel="stripUp"
		>
			<canvas ref="overviewCanvas" class="ov" :style="{ width: overviewWidthPct + '%' }" />
			<div class="playhead" :style="{ left: pct + '%' }" />
		</div>

		<div v-if="loadError" class="banner bad"><icon list="fas" name="circle-exclamation" /> <span>{{ loadError }}</span></div>

		<div class="viewer-wrap">
			<WaterfallView
				v-if="rows.length"
				:rows="rows"
				:quant="quant"
				:view="view"
				:db-min="dbMin"
				:db-max="dbMax"
				:palette="wfp.palette"
				:max-hold="held"
				:show-max-hold="wfp.showMaxHold"
				:show-band-plan="wfp.showBandPlan"
				:markers="markers"
				:reference="refQ"
				trace-label="Now"
				@update:view="view = $event"
				@select="onSelect"
				@add-marker="addMarker"
			/>
			<div v-else class="empty">
				{{ loading ? 'Loading…' : isLive ? 'Waiting for the first sweep…' : 'This recording has no sweeps.' }}
			</div>
		</div>

		<div class="foot">
			<span>{{ formatMhz(recording.low_mhz, span) }}–{{ formatMhz(recording.high_mhz, span) }} MHz · {{ recording.points }} points
				({{ formatMhz((span / Math.max(1, (recording.n || recording.points) - 1)) * 1000, 1) }} kHz apart) · {{ recording.averages }} avg</span>
			<span class="hint">Drag across the picture to zoom, scroll to zoom, double-click to add a marker. Space plays/pauses, ←/→ step one sweep, Shift+←/→ jump 10 s.</span>
		</div>

		<div v-if="markers.length" class="markers">
			<span v-for="m in markers" :key="m.id" class="marker" :style="{ borderColor: m.color }">
				<b :style="{ color: m.color }">{{ m.label }}</b>
				{{ formatMhz(m.mhz, span / 20) }} MHz ·
				Now {{ markerLevel(m)?.toFixed(1) ?? '—' }} dBm
				<template v-if="wfp.showMaxHold"> · Max {{ markerMax(m)?.toFixed(1) ?? '—' }} dBm</template>
				<button class="x" aria-label="Remove marker" @click="markers = markers.filter((x) => x.id !== m.id)"><icon list="far" name="times" /></button>
			</span>
		</div>
	</div>
</template>

<style scoped>
.player { display: flex; flex-direction: column; gap: 0.5rem; min-height: 0; flex: 1; }
.controls { display: flex; flex-wrap: wrap; gap: 0.5rem 1.25rem; align-items: center; }
.group { display: flex; align-items: center; gap: 0.4rem; flex-wrap: wrap; }
.group.right { margin-left: auto; }
.lbl { font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.5px; color: var(--color-text-muted); }
.readout { display: flex; gap: 0.75rem; align-items: baseline; font-variant-numeric: tabular-nums; color: var(--color-text-secondary); font-size: 0.9rem; flex-wrap: wrap; }
.readout strong { color: var(--color-text-primary); font-size: 1.05rem; }
.warn { color: var(--color-warning); }
.isr-btn.play { min-width: 5.5rem; }
.live-btn { display: inline-flex; align-items: center; gap: 0.4rem; }
.live-btn .dot { width: 8px; height: 8px; border-radius: 50%; background: #888; }
.live-btn.on { border-color: #ff2f20; }
.live-btn.on .dot { background: #ff2f20; animation: blink 1.2s infinite; }
@keyframes blink { 50% { opacity: 0.3; } }
select, input:not([type='checkbox']) {
	background: var(--color-bg-sunken);
	color: var(--color-text-primary);
	border: 1px solid var(--color-border);
	border-radius: 6px;
	padding: 0.25rem 0.45rem;
	font-size: 0.9rem;
}
input.db { width: 4.8rem; }
/* The shared form styles make fields full width; keep the toolbar controls
   compact. These selectors outrank '.tools input:not(...):not(...)'. */
.player .controls select:not([multiple]):not([size]) { width: auto; }
.player .controls input.db:not([type='checkbox']):not([type='range']) { width: 4.8rem; }
label.check { display: inline-flex; align-items: center; gap: 0.3rem; font-size: 0.85rem; color: var(--color-text-secondary); }

.timeline {
	position: relative;
	height: 56px;
	background: #1a1a1a;
	border: 2px solid #383838;
	cursor: pointer;
	touch-action: none;
	user-select: none;
}
.timeline .ov { position: absolute; left: 0; top: 0; height: 100%; image-rendering: auto; }
.playhead {
	position: absolute;
	top: -2px;
	bottom: -2px;
	width: 2px;
	margin-left: -1px;
	background: #fff;
	box-shadow: 0 0 0 1px rgba(0, 0, 0, 0.6);
	pointer-events: none;
}

.viewer-wrap { position: relative; flex: 1; min-height: 360px; border: 2px solid #383838; }
.empty { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; color: var(--color-text-muted); }
.banner { display: flex; align-items: center; gap: 0.6rem; padding: 0.5rem 0.9rem; border-radius: 6px; }
.banner.bad { background: rgba(255, 47, 32, 0.12); border: 1px solid rgba(255, 47, 32, 0.4); color: #ffb3ad; }
.foot { display: flex; flex-wrap: wrap; gap: 0.3rem 1rem; font-size: 0.83rem; color: var(--color-text-secondary); }
.foot .hint { color: var(--color-text-muted); }
.markers { display: flex; flex-wrap: wrap; gap: 0.5rem; }
.marker {
	display: inline-flex;
	align-items: center;
	gap: 0.35rem;
	padding: 0.2rem 0.3rem 0.2rem 0.6rem;
	border: 1px solid;
	border-radius: 6px;
	font-size: 0.85rem;
	color: var(--color-text-secondary);
	font-variant-numeric: tabular-nums;
}
.marker .x { background: none; border: none; color: var(--color-text-muted); cursor: pointer; padding: 0 0.3rem; }
</style>
