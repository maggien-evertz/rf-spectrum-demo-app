<script setup>
// Wall display: full-screen, hands-off view for a control-room screen. Shows
// live spectrum and/or waterfall, occupancy, incidents, carrier and mask status
// and analyzer health; each panel toggles from the "Show" menu. Uses the
// waterfall, spectrum, incidents, recordings and analysis stores (slow data
// refreshes every 10 s). No side menu; Esc or the "exit" link goes back.
// localStorage: rfdemo.wall.prefs (panels), rfdemo.wall.layout (bar sizes).
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { storeToRefs } from 'pinia'
import WaterfallView from '@/components/spectrum/WaterfallView.vue'
import OccupancyPanel from '@/components/analysis/OccupancyPanel.vue'
import { useWaterfallStore } from '@/stores/waterfallStore'
import { useSpectrumStore } from '@/stores/spectrumStore'
import { useIncidentsStore } from '@/stores/incidentsStore'
import { useRecordingsStore } from '@/stores/recordingsStore'
import { useAnalysisStore } from '@/stores/analysisStore'
import { usePrefsStore } from '@/stores/prefsStore'
import { autoRange, toQ } from '@/utils/waterfall'
import { formatDuration } from '@/utils/recording'
import '@/assets/styles/tools.css'

const router = useRouter()
const wf = useWaterfallStore()
const spec = useSpectrumStore()
const inc = useIncidentsStore()
const recs = useRecordingsStore()
const api = useAnalysisStore()
const prefsStore = usePrefsStore()
const { waterfall: wfp } = storeToRefs(prefsStore)

const now = ref(new Date())
const carriers = ref([])
const carrierState = ref({})
const masks = ref([])
const maskState = ref({})
const health = ref(null)
// View options (checkboxes), saved per browser so the screen restores as left.
const PREFS_KEY = 'rfdemo.wall.prefs'
const saved = (() => {
	try { return JSON.parse(localStorage.getItem(PREFS_KEY) || '{}') || {} } catch { return {} }
})()
const pick = (k, dflt) => (typeof saved[k] === 'boolean' ? saved[k] : dflt)
// Which panels are on. At least one stays on.
const PANELS = [
	{ key: 'spectrum', label: 'Spectrum', dflt: true },
	{ key: 'waterfall', label: 'Waterfall', dflt: true },
	{ key: 'occupancy', label: 'Occupancy', dflt: false },
	{ key: 'incidents', label: 'Active Incidents', dflt: true },
	{ key: 'status', label: 'Carriers, Masks & Analyzer', dflt: true },
]
const show = ref(Object.fromEntries(PANELS.map((p) => [p.key, typeof saved.show?.[p.key] === 'boolean' ? saved.show[p.key] : p.dflt])))
if (!Object.values(show.value).some(Boolean)) PANELS.forEach((p) => { show.value[p.key] = p.dflt })
const onCount = computed(() => Object.values(show.value).filter(Boolean).length)
function togglePanel(key) {
	if (show.value[key] && onCount.value === 1) return
	show.value = { ...show.value, [key]: !show.value[key] }
	nudgeResize()
}
const showMenu = ref(false)
const menuEl = ref(null)
function onDocClick(e) { if (showMenu.value && menuEl.value && !menuEl.value.contains(e.target)) showMenu.value = false }
const showLive = computed(() => show.value.spectrum || show.value.waterfall)
const showLeft = computed(() => showLive.value || show.value.occupancy)
const showRight = computed(() => show.value.incidents || show.value.status)
const liveTitle = computed(() => (show.value.spectrum && show.value.waterfall ? 'Spectrum & Waterfall — Live' : show.value.spectrum ? 'Spectrum — Live' : 'Waterfall — Live'))
const dbMin = ref(-110)
const dbMax = ref(-40)
let clock = null
let slow = null

async function loadSlow() {
	try {
		const [c, m, h] = await Promise.all([api.getCarriers(), api.getMasks(), api.getHealth()])
		carriers.value = c.carriers; carrierState.value = c.state
		masks.value = m.masks; maskState.value = m.state
		health.value = h.health
	} catch { /* keep the last values on screen */ }
}
// Fullscreen API. Esc in fullscreen only leaves fullscreen (browser-handled);
// otherwise Esc goes back to the app.
const isFullscreen = ref(!!document.fullscreenElement)
function onFsChange() { isFullscreen.value = !!document.fullscreenElement }
async function toggleFullscreen() {
	try {
		if (document.fullscreenElement) await document.exitFullscreen()
		else await document.documentElement.requestFullscreen()
	} catch { /* Refused (not started by a click) */ }
}
function onKey(e) {
	if (['INPUT', 'SELECT', 'TEXTAREA'].includes(e.target?.tagName)) return
	if (e.key === 'f' || e.key === 'F') toggleFullscreen()
	else if (e.key === 'Escape' && !document.fullscreenElement) router.push('/spectrum')
}
onMounted(async () => {
	clock = setInterval(() => { now.value = new Date() }, 1000)
	spec.startPolling(2000)
	recs.startPolling(3000)
	if (wf.stream !== 'full') await wf.setStream('full')
	wf.startPolling()
	loadSlow()
	slow = setInterval(loadSlow, 10000)
	window.addEventListener('keydown', onKey)
	document.addEventListener('fullscreenchange', onFsChange)
	document.addEventListener('pointerdown', onDocClick)
})
onBeforeUnmount(() => {
	clearInterval(clock); clearInterval(slow)
	wf.stopPolling(); spec.stopPolling(); recs.stopPolling()
	window.removeEventListener('keydown', onKey)
	document.removeEventListener('fullscreenchange', onFsChange)
	document.removeEventListener('pointerdown', onDocClick)
	if (document.fullscreenElement) document.exitFullscreen().catch(() => {})
})
let fitted = false
watch(() => wf.rows.length, (n) => {
	if (!fitted && n > 10) {
		const r = autoRange(wf.rows, wf.quant)
		if (r) { dbMin.value = r.dbMin; dbMax.value = r.dbMax; fitted = true }
	}
})

const active = computed(() => inc.incidents.filter((i) => i.status === 'active').sort((a, b) => (b.timestamp || '').localeCompare(a.timestamp || '')))
const acked = computed(() => inc.incidents.filter((i) => i.status === 'acknowledged').length)
const status = computed(() => (spec.monitorOnline ? spec.state?.status || 'online' : 'offline'))
const STATUS_PILL = {
	monitoring: ['ok', 'Monitoring'], learning: ['warn', 'Learning Baseline'], connecting: ['warn', 'Connecting'],
	error: ['bad', 'Analyzer Unreachable'], disabled: ['idle', 'Disabled'], offline: ['bad', 'Monitor Offline'],
}
const statusPill = computed(() => STATUS_PILL[status.value] || ['idle', cap(status.value)])
const anomalies = computed(() => spec.state?.active || [])
const timeText = computed(() => prefsStore.app.clock === '12h'
	? now.value.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit', second: '2-digit' })
	: now.value.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }))
// Learned baseline and alarm threshold from the monitor state, mapped onto the
// waterfall columns; each column takes its highest baseline point (same
// max-pooling as the live columns).
const showBaseline = ref(pick('showBaseline', true))
const showThreshold = ref(pick('showThreshold', false))
const showCfar = ref(pick('showCfar', false))
function onRowGrid(values) {
	const t = spec.state?.trace
	const row = wf.rows[wf.rows.length - 1]
	if (!t || !values?.length || !row) return null
	const q = new Uint8Array(row.n)
	for (let c = 0; c < row.n; c++) {
		const lo = row.startMhz + (c - 0.5) * row.stepMhz
		const hi = row.startMhz + (c + 0.5) * row.stepMhz
		let i0 = Math.ceil((lo - t.start_mhz) / t.step_mhz)
		let i1 = Math.floor((hi - t.start_mhz) / t.step_mhz)
		if (i1 < i0) i0 = i1 = Math.round((row.startMhz + c * row.stepMhz - t.start_mhz) / t.step_mhz)
		let best = null
		for (let i = Math.max(0, i0); i <= Math.min(values.length - 1, i1); i++) if (best === null || values[i] > best) best = values[i]
		q[c] = best === null ? 0 : Math.max(1, toQ(best, wf.quant))
	}
	return q
}
const gridKey = computed(() => { const r = wf.rows[wf.rows.length - 1]; return r ? `${r.startMhz}|${r.stepMhz}|${r.n}` : '' })
const baselineQ = computed(() => (gridKey.value && showBaseline.value ? onRowGrid(spec.state?.trace?.baseline) : null))
const thresholdQ = computed(() => (gridKey.value && showThreshold.value ? onRowGrid(spec.state?.trace?.threshold) : null))
const cfarQ = computed(() => (gridKey.value && showCfar.value ? onRowGrid(spec.state?.trace?.cfar) : null))
const lines = computed(() => {
	const out = []
	if (baselineQ.value) out.push({ q: baselineQ.value, color: 'rgba(203,213,225,0.85)', label: 'Baseline', dash: true })
	if (thresholdQ.value) out.push({ q: thresholdQ.value, color: 'rgba(245,158,11,0.85)', label: 'Alarm Threshold', dash: true })
	if (cfarQ.value) out.push({ q: cfarQ.value, color: 'rgba(192,132,252,0.9)', label: 'CFAR Threshold', dash: true })
	return out
})
// Anomalies: a red dot and "frequency +dB" tag on each peak, strongest first so
// they win label collisions.
const showAnomalies = ref(pick('showAnomalies', true))
watch([show, showBaseline, showThreshold, showCfar, showAnomalies], ([sh, b, t, c, a]) => {
	try {
		localStorage.setItem(PREFS_KEY, JSON.stringify({ show: sh, showBaseline: b, showThreshold: t, showCfar: c, showAnomalies: a }))
	} catch { /* private window / storage blocked: not remembered */ }
})
// Resizable layout: drag the bar between the spectrum and right column (width)
// or between Incidents and status (height). Stored as fractions so it scales to
// any screen; double-click a bar to reset.
const LAYOUT_KEY = 'rfdemo.wall.layout'
const LAYOUT_DEFAULT = { side: 0.22, inc: 0.5, spec: 0.38, occ: 0.38 }
const savedLayout = (() => {
	try { return JSON.parse(localStorage.getItem(LAYOUT_KEY) || '{}') || {} } catch { return {} }
})()
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v))
const sideFrac = ref(typeof savedLayout.side === 'number' ? clamp(savedLayout.side, 0.12, 0.6) : LAYOUT_DEFAULT.side)
const incFrac = ref(typeof savedLayout.inc === 'number' ? clamp(savedLayout.inc, 0.1, 0.9) : LAYOUT_DEFAULT.inc)
// Spectrum share of the live panel (with waterfall) and occupancy share of the
// left column (with the live panel).
const specFrac = ref(typeof savedLayout.spec === 'number' ? clamp(savedLayout.spec, 0.15, 0.85) : LAYOUT_DEFAULT.spec)
const occFrac = ref(typeof savedLayout.occ === 'number' ? clamp(savedLayout.occ, 0.15, 0.85) : LAYOUT_DEFAULT.occ)
watch([sideFrac, incFrac, specFrac, occFrac], ([s, i, sp, o]) => {
	try { localStorage.setItem(LAYOUT_KEY, JSON.stringify({ side: s, inc: i, spec: sp, occ: o })) } catch { /* not remembered */ }
})
const leftEl = ref(null)
const liveBodyEl = ref(null)
const gridEl = ref(null)
const colEl = ref(null)
const dragging = ref(null)
let resizeRaf = 0
function nudgeResize() {
	// OccupancyPanel redraws on window resize; the waterfall has its own observer.
	if (resizeRaf) return
	resizeRaf = requestAnimationFrame(() => { resizeRaf = 0; window.dispatchEvent(new Event('resize')) })
}
function startDrag(kind, e) {
	e.preventDefault()
	dragging.value = kind
	e.target.setPointerCapture?.(e.pointerId)
}
function onDrag(e) {
	if (dragging.value === 'side' && gridEl.value) {
		const r = gridEl.value.getBoundingClientRect()
		sideFrac.value = clamp((r.right - e.clientX) / r.width, 0.12, 0.6)
		nudgeResize()
	} else if (dragging.value === 'inc' && colEl.value) {
		const r = colEl.value.getBoundingClientRect()
		incFrac.value = clamp((e.clientY - r.top) / r.height, 0.1, 0.9)
	} else if (dragging.value === 'spec' && liveBodyEl.value) {
		const r = liveBodyEl.value.getBoundingClientRect()
		specFrac.value = clamp((e.clientY - r.top) / r.height, 0.15, 0.85)
	} else if (dragging.value === 'occ' && leftEl.value) {
		const r = leftEl.value.getBoundingClientRect()
		occFrac.value = clamp((r.bottom - e.clientY) / r.height, 0.15, 0.85)
		nudgeResize()
	}
}
function endDrag(e) {
	if (!dragging.value) return
	e.target.releasePointerCapture?.(e.pointerId)
	dragging.value = null
	nudgeResize()
}
function resetLayout(kind) {
	if (kind === 'side') sideFrac.value = LAYOUT_DEFAULT.side
	else if (kind === 'inc') incFrac.value = LAYOUT_DEFAULT.inc
	else if (kind === 'spec') specFrac.value = LAYOUT_DEFAULT.spec
	else occFrac.value = LAYOUT_DEFAULT.occ
	nudgeResize()
}
// 'RF section temperature monitor' -> 'RF Section Temp.'
const tempLabel = (n) => `${String(n || '').replace(/ temperature monitor| temperature/i, '').replace(/\b\w/g, (ch) => ch.toUpperCase())} Temp.`
const cap = (x) => (x ? String(x).charAt(0).toUpperCase() + String(x).slice(1) : x)
const callouts = computed(() => (showAnomalies.value ? [...anomalies.value]
	.sort((a, b) => (b.excess_db ?? 0) - (a.excess_db ?? 0))
	.map((t) => ({
		mhz: t.peak_mhz ?? t.center_mhz,
		dbm: t.peak_dbm,
		color: '#ef4444',
		text: `${prefsStore.formatFreq(t.center_mhz, 1)}${t.excess_db != null ? `  +${Math.round(t.excess_db)} dB` : ''}${t.hopping ? '  Hopping' : ''}`,
	})) : []))
function carrierPill(c) {
	const s = carrierState.value[c.id] || {}
	if (!c.enabled) return ['idle', 'off']
	if (!s.status) return ['idle', '…']
	return { ok: ['ok', `${s.last?.snr_db?.toFixed(1)} dB`], low_snr: ['bad', `${s.last?.snr_db?.toFixed(1)} dB`], no_lock: ['bad', 'no lock'] }[s.status] || ['idle', s.status]
}
function maskPill(m) {
	const s = maskState.value[m.id]
	if (!m.enabled) return ['idle', 'off']
	if (!s || s.status === 'pending') return ['idle', '…']
	return { ok: ['ok', 'ok'], over: ['warn', 'over'], breach: ['bad', 'BREACH'] }[s.status] || ['idle', s.status]
}
</script>

<template>
	<div class="tools wall">
		<header>
			<div class="site">
				<b>RF Spectrum Monitor</b>
				<span class="pill" :class="statusPill[0]">{{ statusPill[1] }}</span>
				<span v-if="recs.active" class="pill bad rec"><span class="dot" /> REC {{ recs.active.name }} · {{ formatDuration(recs.active.elapsed_s) }}</span>
				<span v-if="health?.problems?.length" class="pill warn" :title="health.problems.join('; ')">Analyzer: {{ health.problems.length }} Warning{{ health.problems.length > 1 ? 's' : '' }}</span>
			</div>
			<div class="clock">{{ timeText }}</div>
			<div class="right">
				<div ref="menuEl" class="show-menu">
					<button class="isr-btn sm" :class="{ on: showMenu }" title="Choose which panels appear on the Wall display" @click="showMenu = !showMenu">
						<icon list="fas" name="sliders" /> Display Options <icon list="fas" :name="showMenu ? 'caret-up' : 'caret-down'" />
					</button>
					<div v-if="showMenu" class="drop">
						<div class="drop-title">Panels On Screen</div>
						<label v-for="p in PANELS" :key="p.key" class="check" :class="{ locked: show[p.key] && onCount === 1 }">
							<input type="checkbox" :checked="show[p.key]" :disabled="show[p.key] && onCount === 1" @change="togglePanel(p.key)" /> {{ p.label }}
						</label>
						<div class="drop-hint">At least one panel stays on. Spectrum lines (Baseline, Thresholds, Anomalies) are ticked in the live panel's title bar.</div>
					</div>
				</div>
				<button class="isr-btn sm" :title="isFullscreen ? 'Exit fullscreen (F or Esc)' : 'Fullscreen (F)'" @click="toggleFullscreen">
					<icon list="fas" :name="isFullscreen ? 'compress' : 'expand'" /> {{ isFullscreen ? 'Exit Fullscreen' : 'Fullscreen' }}
				</button>
				<RouterLink to="/spectrum" class="exit" title="Back (Esc)"><icon list="far" name="times" /></RouterLink>
			</div>
		</header>

		<div ref="gridEl" class="grid-wall" :class="{ dragging }" :style="{ '--side-w': (sideFrac * 100) + '%' }">
			<div v-if="showLeft" ref="leftEl" class="left">
			<section v-if="showLive" class="big">
				<div class="tile-title">{{ liveTitle }}
					<small>{{ anomalies.length ? `${anomalies.length} Active Anomal${anomalies.length === 1 ? 'y' : 'ies'}` : 'No Anomalies' }}</small>
					<span v-if="show.spectrum" class="legend">
						<span class="key live" /> Live
						<label class="check"><input v-model="showAnomalies" type="checkbox" /><span class="key dot" /> Anomalies</label>
						<label class="check"><input v-model="showBaseline" type="checkbox" /><span class="key base" /> Baseline</label>
						<label class="check"><input v-model="showThreshold" type="checkbox" /><span class="key thr" /> Alarm Threshold</label>
						<label class="check"><input v-model="showCfar" type="checkbox" /><span class="key cfar" /> CFAR Threshold</label>
						<small v-if="(showBaseline || showThreshold) && !spec.state?.trace?.baseline">(Still Learning)</small>
						<small v-else-if="showCfar && !spec.state?.trace?.cfar">(CFAR Off)</small>
					</span></div>
				<div ref="liveBodyEl" class="tile-body">
					<WaterfallView :rows="wf.rows" :quant="wf.quant" :db-min="dbMin" :db-max="dbMax"
						:palette="wfp.palette" :show-band-plan="true" :callouts="callouts" :lines="lines" :show-max-hold="false" trace-label="Live"
						:show-spectrum="show.spectrum" :show-waterfall="show.waterfall" :spec-frac="specFrac" />
					<div v-if="show.spectrum && show.waterfall" class="splitter h inner" :class="{ on: dragging === 'spec' }" :style="{ top: (specFrac * 100) + '%' }"
						title="Drag to resize · Double-click to reset"
						@pointerdown="startDrag('spec', $event)" @pointermove="onDrag" @pointerup="endDrag" @pointercancel="endDrag" @dblclick="resetLayout('spec')" />
				</div>
			</section>
			<div v-if="showLive && show.occupancy" class="splitter h" :class="{ on: dragging === 'occ' }" title="Drag to resize · Double-click to reset"
				@pointerdown="startDrag('occ', $event)" @pointermove="onDrag" @pointerup="endDrag" @pointercancel="endDrag" @dblclick="resetLayout('occ')" />
			<section v-if="show.occupancy" class="occ-tile" :class="{ alone: !showLive }" :style="showLive ? { flexBasis: (occFrac * 100) + '%' } : null">
				<div class="tile-title">Occupancy</div>
				<div class="tile-body"><div class="occ"><OccupancyPanel /></div></div>
			</section>
			</div>

			<div v-if="showLeft && showRight" class="splitter v" :class="{ on: dragging === 'side' }" title="Drag to resize · Double-click to reset"
				@pointerdown="startDrag('side', $event)" @pointermove="onDrag" @pointerup="endDrag" @pointercancel="endDrag" @dblclick="resetLayout('side')" />

			<div v-if="showRight" ref="colEl" class="col" :class="{ full: !showLeft }">
			<section v-if="show.incidents" class="incidents" :class="{ alone: !show.status }" :style="show.status ? { flexBasis: (incFrac * 100) + '%' } : null">
				<div class="tile-title">Active Incidents <span class="count" :class="{ hot: active.length }">{{ active.length }}</span>
					<small v-if="acked">{{ acked }} Acknowledged</small></div>
				<div class="list">
					<div v-for="i in active.slice(0, 8)" :key="i.id" class="inc" :class="'sev-' + i.severity">
						<div class="t">{{ i.title }}</div>
						<div class="m">#{{ i.id }} · {{ cap(i.severity) }} · {{ prefsStore.formatTime(i.timestamp) }}</div>
					</div>
					<div v-if="!active.length" class="calm"><icon list="fas" name="circle-check" /> No Active Incidents</div>
				</div>
			</section>

			<div v-if="show.incidents && show.status" class="splitter h" :class="{ on: dragging === 'inc' }" title="Drag to resize · Double-click to reset"
				@pointerdown="startDrag('inc', $event)" @pointermove="onDrag" @pointerup="endDrag" @pointercancel="endDrag" @dblclick="resetLayout('inc')" />

			<section v-if="show.status" class="side">
				<div class="tile-title">Carriers</div>
				<div v-for="c in carriers" :key="c.id" class="kv"><span>{{ c.name }}</span><span class="pill" :class="carrierPill(c)[0]">{{ carrierPill(c)[1] }}</span></div>
				<div v-if="!carriers.length" class="none">None Watched</div>
				<div class="tile-title sp">Limit Masks</div>
				<div v-for="m in masks" :key="m.id" class="kv"><span>{{ m.name }}</span><span class="pill" :class="maskPill(m)[0]">{{ maskPill(m)[1] }}</span></div>
				<div v-if="!masks.length" class="none">None Set</div>
				<div class="tile-title sp">Analyzer</div>
				<div class="kv"><span>Sweep</span><span>{{ spec.state?.analyzer?.sweep_ms ?? '—' }} ms</span></div>
				<div v-if="spec.state?.baseline" class="kv"><span>Noise Floor</span><span>{{ spec.state.baseline.noise_floor_dbm }} dBm</span></div>
				<div v-for="t in (health?.temperatures || []).slice(0, 3)" :key="t.name" class="kv"><span>{{ tempLabel(t.name) }}</span><span>{{ t.value }} °C</span></div>
			</section>
			</div>
		</div>
	</div>
</template>

<style scoped>
.wall { position: fixed; inset: 0; z-index: 50; background: #0d0d0d; display: flex; flex-direction: column; padding: 0.8rem 1rem; gap: 0.8rem; }
header { display: flex; align-items: center; gap: 1rem; }
.site { display: flex; align-items: center; gap: 0.6rem; flex: 1; flex-wrap: wrap; }
.site b { font-size: 1.4rem; color: #fff; letter-spacing: 0.5px; }
.clock { font-size: 2.4rem; font-weight: 600; color: #fff; font-variant-numeric: tabular-nums; }
.right { flex: 1; display: flex; justify-content: flex-end; align-items: center; gap: 1rem; }
.exit { color: var(--color-text-muted); font-size: 1.2rem; }
.pill { font-size: 0.85rem !important; padding: 2px 10px !important; }
.rec { display: inline-flex; align-items: center; gap: 0.4rem; }
.rec .dot { width: 9px; height: 9px; border-radius: 50%; background: #ff2f20; animation: blink 1.2s infinite; }
@keyframes blink { 50% { opacity: 0.3; } }
.grid-wall { flex: 1; min-height: 0; display: flex; }
.grid-wall.dragging { user-select: none; }
section { background: #161616; border: 1px solid #2c2c2c; border-radius: 10px; padding: 0.7rem 0.9rem; display: flex; flex-direction: column; min-height: 0; }
.left { flex: 1; min-width: 0; display: flex; flex-direction: column; }
.big { flex: 1; min-height: 0; }
.occ-tile { flex: 0 0 38%; }
.occ-tile.alone { flex: 1; }
.col { flex: 0 0 var(--side-w); min-width: 0; display: flex; flex-direction: column; }
.col.full { flex: 1; }
.incidents { flex: 0 0 50%; overflow: hidden; }
.incidents.alone { flex: 1; }
.show-menu { position: relative; }
.show-menu .isr-btn.on { border-color: var(--color-action, #22c55e); }
.drop { position: absolute; right: 0; top: calc(100% + 6px); z-index: 10; min-width: 250px; background: #1b1b1b; border: 2px solid #383838; padding: 0.6rem 0.8rem; display: flex; flex-direction: column; gap: 0.5rem; box-shadow: 0 8px 24px rgba(0,0,0,0.6); }
.drop .check { flex-direction: row; align-items: center; gap: 0.5rem; font-size: 0.95rem; color: #e5e7eb; cursor: pointer; }
.drop .check.locked { opacity: 0.6; cursor: not-allowed; }
.drop-title { font-size: 0.8rem; font-weight: 700; text-transform: uppercase; letter-spacing: 0.6px; color: #9ca3af; border-bottom: 1px solid #2c2c2c; padding-bottom: 0.4rem; }
.drop-hint { font-size: 0.8rem; color: var(--color-text-muted); border-top: 1px solid #2c2c2c; padding-top: 0.5rem; max-width: 260px; line-height: 1.35; }
.side { flex: 1; overflow: auto; }
.splitter { flex: 0 0 0.8rem; position: relative; touch-action: none; }
.splitter.v { cursor: col-resize; }
.splitter.h { cursor: row-resize; }
.splitter::after { content: ''; position: absolute; border-radius: 2px; background: #3a3a3a; transition: background 0.15s; }
.splitter.v::after { top: 50%; left: 50%; width: 4px; height: 48px; transform: translate(-50%, -50%); }
.splitter.h::after { top: 50%; left: 50%; width: 48px; height: 4px; transform: translate(-50%, -50%); }
.splitter:hover::after, .splitter.on::after { background: var(--color-action, #22c55e); }
.splitter.v:hover::after, .splitter.v.on::after { height: 100%; }
.splitter.h:hover::after, .splitter.h.on::after { width: 100%; }
/* Over the spectrum/waterfall boundary in the live panel. */
.splitter.inner { position: absolute; left: 0; right: 0; height: 12px; transform: translateY(-50%); z-index: 3; }
.splitter.inner::after { background: rgba(156, 163, 175, 0.55); }
.tile-title { font-size: 1rem; font-weight: 700; color: #cbd5e1; text-transform: uppercase; letter-spacing: 0.6px; display: flex; align-items: center; gap: 0.6rem; margin-bottom: 0.5rem; }
.tile-title small { text-transform: none; font-weight: 400; color: var(--color-text-muted); letter-spacing: 0; }
.tile-title.sp { margin-top: 0.8rem; }
.tile-body { flex: 1; min-height: 0; position: relative; }
.occ { position: absolute; inset: 0; overflow: auto; }
.legend { margin-left: auto; display: inline-flex; align-items: center; gap: 0.8rem; text-transform: none; font-weight: 500; letter-spacing: 0; font-size: 0.85rem; color: var(--color-text-secondary); }
.legend .check { flex-direction: row; align-items: center; gap: 0.3rem; font-size: 0.85rem; }
.key { display: inline-block; width: 18px; height: 0; border-top: 2px solid #21b1f3; vertical-align: middle; }
.key.base { border-top: 2px dashed rgba(203,213,225,0.85); }
.key.dot { width: 8px; height: 8px; border: none; border-radius: 50%; background: #ef4444; }
.key.thr { border-top: 2px dashed rgba(245,158,11,0.85); }
.key.cfar { border-top: 2px dashed rgba(192,132,252,0.9); }
.count { background: #2c2c2c; border-radius: 12px; padding: 0 10px; font-size: 1rem; }
.count.hot { background: #dc2626; color: #fff; }
.list { flex: 1; min-height: 0; display: flex; flex-direction: column; gap: 0.5rem; overflow: auto; }
.inc { border-left: 5px solid #6b7280; background: #1d1d1d; padding: 0.5rem 0.7rem; border-radius: 4px; }
.inc .t { color: #fff; font-size: 1.05rem; font-weight: 600; }
.inc .m { color: var(--color-text-muted); font-size: 0.85rem; }
.sev-critical { border-color: #dc2626; } .sev-high { border-color: #f97316; } .sev-medium { border-color: #f59e0b; } .sev-low { border-color: #3b82f6; }
.calm { color: #34d399; font-size: 1.15rem; padding: 1rem 0; display: flex; gap: 0.5rem; align-items: center; }
.kv { display: flex; justify-content: space-between; align-items: center; padding: 0.25rem 0; color: var(--color-text-secondary); font-size: 1rem; border-bottom: 1px solid #222; }
.none { color: var(--color-text-muted); font-size: 0.9rem; }
</style>
