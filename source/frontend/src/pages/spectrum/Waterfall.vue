<script setup>
// Waterfall page: live waterfall and spectrum with focus sweeps, markers, trace
// compare, selection analysis and a signal analyzer panel. Uses waterfallStore
// (polling and focus), spectrumStore, demodStore and prefsStore (view prefs,
// saved per browser); no page-specific localStorage keys.
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import DashboardContent from '@/components/dashboard/DashboardContent.vue'
import WaterfallView from '@/components/spectrum/WaterfallView.vue'
import SignalAnalyzer from '@/components/spectrum/SignalAnalyzer.vue'
import { useDemodStore } from '@/stores/demodStore'
import { useSpectrumStore } from '@/stores/spectrumStore'
import { useWaterfallStore } from '@/stores/waterfallStore'
import { usePrefsStore } from '@/stores/prefsStore'
import { storeToRefs } from 'pinia'
import { estimateSymbolRateMsps } from '@/utils/constellation'
import {
	PALETTES, autoRange, bandAt, clampView, colAt, findPeak, formatMhz, gridExtent, maxHold,
	occupancy, paletteGradient, percentilesDbm, sameGrid, toDbm, clockOf,
} from '@/utils/waterfall'
import { downloadText } from '@/utils/download'
import { identifySignal, signalWidth, formatBw } from '@/utils/identify'
import { biggestChanges, loadReference, overlaps, resampleTo, saveReference } from '@/utils/compare'

const wf = useWaterfallStore()
const spec = useSpectrumStore()
const demod = useDemodStore()
const router = useRouter()
const route = useRoute()
const viewer = ref(null)

// ------------------------------------------------------------ preferences

// Shared with Settings (Waterfall section); saved per browser.
const prefsStore = usePrefsStore()
const { waterfall: prefs } = storeToRefs(prefsStore)

// Deep link from an anomaly: /waterfall?lo=<MHz>&hi=<MHz>. A span the analyzer
// can sweep in one go is focused; a wider one is only zoomed to.
let pendingZoom = null
onMounted(async () => {
	// Anomaly/ignored overlays; cheap because unchanged polls skip the state.
	spec.startPolling(1000)
	const lo = Number(route.query.lo)
	const hi = Number(route.query.hi)
	if (Number.isFinite(lo) && Number.isFinite(hi) && hi > lo) {
		if (hi - lo <= 200) {
			await wf.startPolling()
			await focusRange(lo, hi)
			return
		}
		pendingZoom = { lo, hi }
	}
	wf.startPolling()
})
onBeforeUnmount(() => {
	wf.stopPolling()
	spec.stopPolling()
})

// ------------------------------------------------------------------ rows

const paused = ref(false)
const frozen = shallowRef([])
const rows = computed(() => (paused.value ? frozen.value : wf.rows))
const latest = computed(() => rows.value[rows.value.length - 1] || null)

function togglePause() {
	if (!paused.value) frozen.value = wf.rows
	paused.value = !paused.value
}

// Max hold accumulates from `holdFrom` (a row seq) onward.
const holdFrom = ref(0)
const held = computed(() => maxHold(rows.value.filter((r) => r.seq > holdFrom.value)) || maxHold(rows.value.slice(-1)))
function resetHold() {
	holdFrom.value = latest.value?.seq ?? 0
}

// ----------------------------------------------------------- trace compare
// Frozen reference trace (saved per browser, shared with the recording player)
// drawn under the live one; differences over 8 dB are highlighted.
const reference = shallowRef(loadReference())
const showChanges = ref(true)
const refQ = computed(() => (reference.value && latest.value && overlaps(reference.value, latest.value) ? resampleTo(reference.value, latest.value) : null))
const changes = computed(() => (refQ.value && showChanges.value ? biggestChanges(latest.value, refQ.value, { thresholdDb: 8, stepDb: wf.quant.step_db }) : []))
function setReference() {
	const r = latest.value
	if (!r) return
	const useHold = prefs.value.showMaxHold && prefs.value.showSpectrum && held.value
	const refTrace = { startMhz: r.startMhz, stepMhz: r.stepMhz, n: r.n, q: new Uint8Array(useHold ? held.value : r.q),
		label: `${useHold ? 'Max hold' : 'Trace'} ${wf.stream === 'focus' ? 'focus' : 'full span'} ${clockOf(r.t)}` }
	reference.value = refTrace
	saveReference(refTrace)
}
function clearReference() {
	reference.value = null
	saveReference(null)
}

// A new grid (stream switch, new focus span, first data) resets the zoom and
// fits the colour range to the data.
const view = ref(null)
const gridKey = computed(() => (latest.value ? `${latest.value.startMhz}|${latest.value.stepMhz}|${latest.value.n}` : ''))
watch(gridKey, (k, old) => {
	if (!k) return
	view.value = null
	holdFrom.value = 0
	if (k !== old) fitColours()
	if (pendingZoom && wf.stream === 'full') {
		setView(pendingZoom)
		pendingZoom = null
	}
})

const extent = computed(() => (latest.value ? gridExtent(latest.value) : null))
const shownView = computed(() => view.value || extent.value)
function setView(v) {
	if (!extent.value) return
	const minWidth = latest.value.stepMhz * 12
	view.value = clampView(v, extent.value, minWidth)
}
function resetZoom() {
	view.value = null
}

function fitColours() {
	const r = autoRange(rows.value, wf.quant)
	if (r) prefs.value = { ...prefs.value, dbMin: r.dbMin, dbMax: r.dbMax }
}

const noiseFloor = computed(() => percentilesDbm(rows.value, [0.2], wf.quant)?.[0] ?? null)

// ---------------------------------------------------------------- overlays

const overlays = computed(() => {
	const out = []
	const st = spec.state
	if (prefs.value.showAnomalies && st) {
		for (const t of st.active || []) out.push({ lo: t.low_mhz, hi: t.high_mhz, color: '#ef4444', label: t.hopping ? 'Hopping' : 'Anomaly' })
		for (const t of st.pending || []) out.push({ lo: t.low_mhz, hi: t.high_mhz, color: '#f59e0b', label: '?', alpha: 0.12 })
	}
	if (prefs.value.showIgnored) {
		for (const [lo, hi] of spec.config?.ignore_ranges_mhz || []) out.push({ lo, hi, color: '#9ca3af', label: 'Ignored', alpha: 0.1 })
	}
	const test = wf.equipmentTest
	if (test?.ignore_ranges_mhz?.length) {
		for (const [lo, hi] of test.ignore_ranges_mhz) out.push({ lo, hi, color: '#21b1f3', label: 'Test', alpha: 0.15 })
	}
	for (const c of changes.value) {
		out.push({ lo: c.lo, hi: c.hi, color: c.kind === 'new' ? '#c084fc' : '#64748b', label: `${c.deltaDb > 0 ? '+' : ''}${c.deltaDb.toFixed(0)} dB`, alpha: 0.2 })
	}
	return out
})

// ----------------------------------------------------------------- markers

const MARKER_COLORS = ['#f472b6', '#a3e635', '#38bdf8', '#fbbf24', '#c084fc', '#fb7185']
const markers = ref([])
let markerSeq = 0
function addMarker(mhz) {
	if (!latest.value) return
	if (markers.value.length >= MARKER_COLORS.length) markers.value.shift()
	const used = new Set(markers.value.map((m) => m.color))
	const color = MARKER_COLORS.find((c) => !used.has(c)) || MARKER_COLORS[0]
	markerSeq++
	markers.value = [...markers.value, { id: markerSeq, mhz, color, label: `M${markerSeq}` }]
}
function removeMarker(id) {
	markers.value = markers.value.filter((m) => m.id !== id)
}
function peakMarker(lo, hi) {
	const v = shownView.value
	const peak = findPeak(latest.value, prefs.value.showMaxHold ? held.value : latest.value?.q, lo ?? v.lo, hi ?? v.hi)
	if (peak) addMarker(peak.mhz)
}

const markerRows = computed(() => {
	const last = latest.value
	if (!last) return []
	const ref0 = markers.value[0]
	const thr = noiseFloor.value != null ? noiseFloor.value + 10 : null
	const sameRows = rows.value.filter((r) => sameGrid(r, last))
	return markers.value.map((m) => {
		const col = colAt(last, m.mhz)
		const live = toDbm(last.q[col], wf.quant)
		const max = held.value ? toDbm(held.value[col], wf.quant) : null
		const r0 = ref0 && ref0.id !== m.id ? toDbm(last.q[colAt(last, ref0.mhz)], wf.quant) : null
		return {
			...m,
			live,
			max,
			band: bandAt(m.mhz)?.name || '',
			occ: thr != null ? occupancy(sameRows, col, thr, wf.quant) : null,
			dF: ref0 && ref0.id !== m.id ? m.mhz - ref0.mhz : null,
			dDb: r0 != null ? live - r0 : null,
		}
	})
})

// --------------------------------------------------------------- selection

const selection = ref(null)
const actionMsg = ref('')
const actionTone = ref('ok')
function onSelect(sel) {
	selection.value = sel
	actionMsg.value = ''
}
const selWidth = computed(() => (selection.value ? selection.value.hi - selection.value.lo : 0))
// "Looks like" for the strongest signal in the selection: -10 dB width,
// presence in the rows held, and position.
const selGuess = computed(() => {
	const r = latest.value
	if (!selection.value || !r) return null
	const q = held.value || r.q
	const pk = findPeak(r, q, selection.value.lo, selection.value.hi)
	if (!pk || noiseFloor.value == null || toDbm(q[pk.col], wf.quant) < noiseFloor.value + 8) return null
	const w = signalWidth(r, q, pk.col, 10, wf.quant.step_db)
	const duty = occupancy(rows.value, pk.col, noiseFloor.value + 8, wf.quant)
	const g = identifySignal({ centerMhz: (w.lo + w.hi) / 2, bwMhz: w.bwMhz, duty })
	return { width: w.bwMhz, duty, guesses: g }
})
function measureSelection() {
	const { lo, hi } = selection.value
	router.push({ path: '/analysis', query: { tab: 'measure', lo: lo.toFixed(4), hi: hi.toFixed(4) } })
}

function say(msg, tone = 'ok') {
	actionMsg.value = msg
	actionTone.value = tone
}

function zoomToSelection() {
	setView(selection.value)
	selection.value = null
}

async function focusSelection() {
	const { lo, hi } = selection.value
	selection.value = null
	await focusRange(lo, hi)
}

async function ignoreSelection() {
	const { lo, hi } = selection.value
	const a = Number(lo.toFixed(3))
	const b = Number(hi.toFixed(3))
	if (!window.confirm(`Stop raising anomaly incidents for ${a}–${b} MHz?\n\nAdds an ignored range to the RF Spectrum Monitor's detection settings.`)) return
	selection.value = null
	try {
		await spec.saveConfig({ ignore_ranges_mhz: [...(spec.config?.ignore_ranges_mhz || []), [a, b]] })
		say(`Ignoring ${a}–${b} MHz in anomaly detection.`)
	} catch (e) {
		say(e.message, 'bad')
	}
}

function testSelection() {
	const { lo, hi } = selection.value
	const peak = findPeak(latest.value, held.value || latest.value.q, lo, hi)
	const mhz = peak ? peak.mhz : (lo + hi) / 2
	router.push({ path: '/rf-test', query: { freq: mhz.toFixed(6) } })
}

function recordSelection() {
	const { lo, hi } = selection.value
	router.push({ path: '/recordings', query: { lo: lo.toFixed(3), hi: hi.toFixed(3) } })
}

function peakInSelection() {
	const { lo, hi } = selection.value
	selection.value = null
	peakMarker(lo, hi)
}

// ------------------------------------------------------------ signal analyzer

const analyzer = computed(() => prefs.value.panel === 'analyzer')
function showPanel(panel, showSpectrum) {
	prefs.value = { ...prefs.value, panel, ...(showSpectrum === undefined ? {} : { showSpectrum }) }
}

// A carrier dragged across on the waterfall: centre is the frequency; width
// implies the symbol rate (DVB carrier width = symbol rate x (1 + roll-off)).
function analyzeSelection() {
	const { lo, hi } = selection.value
	selection.value = null
	const rollOff = Number(demod.draft?.roll_off ?? 35)
	const sr = estimateSymbolRateMsps(hi - lo, rollOff, demod.capabilities?.max_symbol_rate_msps ?? 45)
	demod.prefill({ frequency_mhz: Number(((lo + hi) / 2).toFixed(4)), ...(sr ? { symbol_rate_msps: sr } : {}) })
	showPanel('analyzer')
	say('Carrier copied into the signal analyzer — check the standard and coding, then press Start.')
}

// ------------------------------------------------------------------- focus

const focusLo = ref('')
const focusHi = ref('')
const focusBusy = ref(false)
watch(() => wf.focus, (f) => {
	if (f && focusLo.value === '' && focusHi.value === '') {
		focusLo.value = f.low_mhz
		focusHi.value = f.high_mhz
	}
}, { immediate: true })

async function focusRange(lo, hi) {
	focusBusy.value = true
	try {
		const f = await wf.requestFocus(lo, hi)
		focusLo.value = Number(f.low_mhz.toFixed(4))
		focusHi.value = Number(f.high_mhz.toFixed(4))
		say(`Analyzer focused on ${focusLo.value}–${focusHi.value} MHz.`)
	} catch (e) {
		say(e.message, 'bad')
	} finally {
		focusBusy.value = false
	}
}

async function applyFocus() {
	await focusRange(Number(focusLo.value), Number(focusHi.value))
}

async function stopFocus() {
	try {
		await wf.stopFocus()
		await wf.setStream('full')
		say('Focus sweeps stopped.')
	} catch (e) {
		say(e.message, 'bad')
	}
}

function focusView() {
	const v = shownView.value
	if (v) focusRange(v.lo, v.hi)
}

// ------------------------------------------------------------------ status

const now = ref(Date.now())
let clock = null
onMounted(() => { clock = setInterval(() => { now.value = Date.now() }, 1000) })
onBeforeUnmount(() => clearInterval(clock))

const status = computed(() => {
	const last = latest.value
	if (!last) return null
	const first = rows.value[0]
	const secs = last.t - first.t
	return {
		resolution: last.stepMhz >= 1 ? `${last.stepMhz.toFixed(2)} MHz` : `${(last.stepMhz * 1000).toFixed(last.stepMhz < 0.01 ? 2 : 1)} kHz`,
		history: secs >= 120 ? `${Math.round(secs / 60)} min` : `${Math.round(secs)} s`,
		rows: rows.value.length,
		// Measured, not nominal: focus sweeps share the analyzer with monitoring.
		// Median gap between rows, so a pause in the history (e.g. a previous focus
		// session on the same span) doesn't skew it.
		rate: (() => {
			const recent = rows.value.slice(-21)
			const gaps = recent.slice(1).map((r, i) => r.t - recent[i].t).filter((g) => g > 0).sort((a, b) => a - b)
			if (!gaps.length) return ''
			const perS = 1 / gaps[Math.floor(gaps.length / 2)]
			return perS >= 0.95 ? `${perS.toFixed(1)} rows/s` : `1 row / ${(1 / perS).toFixed(1)} s`
		})(),
		age: wf.lastRowAt ? Math.round((now.value - wf.lastRowAt) / 1000) : null,
	}
})

const focusNote = computed(() => {
	const f = wf.focus
	if (!f) return ''
	const by = f.requested_by ? ` · set by ${f.requested_by}` : ''
	if (wf.focusState?.suspended_by_test) return `Paused: an equipment test is using the analyzer${by}`
	if (wf.focusState?.suspended_by_demod) return `Paused: the signal analyzer is using the analyzer${by}`
	if (wf.focusState?.suspended_by_recording) return `Paused: a band recording is using the analyzer (see Recordings)${by}`
	if (wf.focusState?.error) return `Focus sweep failing: ${wf.focusState.error}`
	return `${formatMhz(f.low_mhz, f.span_mhz)}–${formatMhz(f.high_mhz, f.span_mhz)} MHz${by}`
})

const legend = computed(() => paletteGradient(prefs.value.palette))

function saveImage() {
	const last = latest.value
	if (!viewer.value || !last) return
	const v = shownView.value
	const caption = `RF waterfall · ${wf.stream === 'focus' ? 'focus' : 'full span'} · ${formatMhz(v.lo, v.hi - v.lo)}–${formatMhz(v.hi, v.hi - v.lo)} MHz · ${prefsStore.formatTime(new Date())}`
	viewer.value.snapshot(caption).toBlob((blob) => {
		if (!blob) return
		const url = URL.createObjectURL(blob)
		const a = document.createElement('a')
		a.href = url
		a.download = `waterfall-${new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19)}.png`
		document.body.appendChild(a)
		a.click()
		document.body.removeChild(a)
		setTimeout(() => URL.revokeObjectURL(url), 0)
	})
}

function exportMarkers() {
	const lines = ['marker,frequency_mhz,live_dbm,max_dbm,occupancy_pct,band']
	for (const m of markerRows.value) {
		lines.push([m.label, m.mhz.toFixed(6), m.live.toFixed(1), m.max?.toFixed(1) ?? '', m.occ != null ? (m.occ * 100).toFixed(0) : '', `"${m.band}"`].join(','))
	}
	downloadText(`waterfall-markers-${Date.now()}.csv`, 'text/csv;charset=utf-8', lines.join('\r\n'))
}

// ------------------------------------------------------------- fullscreen

// The whole page goes fullscreen, not just the canvas, so focus, colours,
// markers and selection actions stay usable.
const page = ref(null)
const isFullscreen = ref(false)
function onFullscreenChange() {
	isFullscreen.value = document.fullscreenElement === page.value
}
async function toggleFullscreen() {
	try {
		if (document.fullscreenElement) await document.exitFullscreen()
		else await page.value?.requestFullscreen()
	} catch (e) {
		say(`Fullscreen unavailable: ${e.message}`, 'bad')
	}
}
function onKey(e) {
	const k = e.key.toLowerCase()
	if (k !== 'f' && k !== 'w') return
	if (e.ctrlKey || e.metaKey || e.altKey) return
	const t = e.target
	if (t && (t.isContentEditable || ['INPUT', 'SELECT', 'TEXTAREA'].includes(t.tagName))) return
	e.preventDefault()
	if (k === 'f') toggleFullscreen()
	else showPanel('waterfall', analyzer.value ? prefs.value.showSpectrum : !prefs.value.showSpectrum)
}
onMounted(() => {
	document.addEventListener('fullscreenchange', onFullscreenChange)
	window.addEventListener('keydown', onKey)
})
onBeforeUnmount(() => {
	document.removeEventListener('fullscreenchange', onFullscreenChange)
	window.removeEventListener('keydown', onKey)
	if (document.fullscreenElement === page.value) document.exitFullscreen().catch(() => {})
})

function fmtHz(mhz) {
	const a = Math.abs(mhz)
	const s = mhz < 0 ? '−' : '+'
	return a >= 1 ? `${s}${a.toFixed(3)} MHz` : `${s}${(a * 1000).toFixed(1)} kHz`
}
</script>

<template>
	<DashboardContent title="RF Waterfall & Signal Analyzer">
		<template #toolbar>
			<div class="seg">
				<button :class="{ on: wf.stream === 'full' }" @click="wf.setStream('full')">Full span</button>
				<button :class="{ on: wf.stream === 'focus' }" :disabled="!wf.focus && wf.stream !== 'focus'" @click="wf.setStream('focus')">Focus</button>
			</div>
		</template>

		<div ref="page" class="wf-page" :class="{ fs: isFullscreen }">
			<div v-if="!spec.monitorOnline && !spec.loading" class="banner bad">
				<icon list="fas" name="circle-exclamation" />
				<span>The spectrum monitor service isn't running, so no new rows are coming in. Close this app and start it again with <code>START.bat</code>.</span>
			</div>

			<div v-if="!analyzer" class="bar">
				<div v-if="isFullscreen" class="seg">
					<button :class="{ on: wf.stream === 'full' }" @click="wf.setStream('full')">Full span</button>
					<button :class="{ on: wf.stream === 'focus' }" :disabled="!wf.focus && wf.stream !== 'focus'" @click="wf.setStream('focus')">Focus</button>
				</div>
				<div class="group">
					<span class="lbl">Focus</span>
					<input v-model="focusLo" type="number" step="any" placeholder="From MHz" />
					<span class="dash">–</span>
					<input v-model="focusHi" type="number" step="any" placeholder="To MHz" />
					<button class="isr-btn sm" :disabled="focusBusy || focusLo === '' || focusHi === ''" @click="applyFocus">
						<icon list="fas" name="crosshairs" /> Focus
					</button>
					<button class="isr-btn sm" :disabled="focusBusy || !shownView || shownView.hi - shownView.lo > 200" title="Focus the analyzer on the zoomed view (≤ 200 MHz)" @click="focusView">
						<icon list="fas" name="magnifying-glass-plus" /> Focus on view
					</button>
					<button v-if="wf.focus" class="isr-btn sm" @click="stopFocus"><icon list="fas" name="stop" /> Stop</button>
					<span v-if="focusNote" class="note" :class="{ warn: wf.focusState?.suspended_by_test || wf.focusState?.suspended_by_recording || wf.focusState?.error }">{{ focusNote }}</span>
				</div>
			</div>

			<div class="bar">
				<div v-if="!analyzer" class="group">
					<span class="lbl">Colours</span>
					<select v-model="prefs.palette">
						<option v-for="(p, k) in PALETTES" :key="k" :value="k">{{ p.label }}</option>
					</select>
					<input v-model.number="prefs.dbMin" type="number" class="db" title="Bottom of the colour scale (dBm)" />
					<div class="legend" :style="{ background: legend }"></div>
					<input v-model.number="prefs.dbMax" type="number" class="db" title="Top of the colour scale (dBm)" />
					<button class="isr-btn sm" title="Fit the colours to the noise floor and the strongest signals" @click="fitColours">Auto</button>
				</div>
				<div class="group">
					<span class="lbl">View</span>
					<div class="seg">
						<button :class="{ on: !analyzer && prefs.showSpectrum }" title="Spectrum trace above the waterfall" @click="showPanel('waterfall', true)">Spectrum + waterfall</button>
						<button :class="{ on: !analyzer && !prefs.showSpectrum }" title="Hide the spectrum trace and give the waterfall the whole panel (W)" @click="showPanel('waterfall', false)">Waterfall only</button>
						<button :class="{ on: analyzer }" title="Constellation and SNR of a DVB-S/S2 carrier, from the analyzer's demodulator" @click="showPanel('analyzer')">Signal analyzer</button>
					</div>
				</div>
				<div v-if="!analyzer" class="group">
					<button v-if="prefs.showMaxHold && prefs.showSpectrum" class="isr-btn sm" title="Restart max hold from now" @click="resetHold"><icon list="fas" name="rotate-left" /> Reset max hold</button>
					<button class="isr-btn sm" :disabled="!latest" title="Freeze the current trace (or max hold) as a reference; differences are highlighted" @click="setReference"><icon list="fas" name="thumbtack" /> {{ reference ? 'New reference' : 'Set reference' }}</button>
					<template v-if="reference">
						<label class="chk" title="Highlight where the live trace differs from the reference by more than 8 dB"><input v-model="showChanges" type="checkbox" /> Changes</label>
						<button class="isr-btn sm" title="Stop comparing" @click="clearReference"><icon list="fas" name="xmark" /></button>
						<span class="note">Ref: {{ reference.label }}<template v-if="!refQ"> (another band)</template></span>
					</template>
					<RouterLink class="isr-btn sm" :to="{ path: '/settings', query: { section: 'waterfall' } }" title="Overlays (max hold, band plan, anomalies, ignored), colours and smoothing">
						<icon list="fas" name="gear" /> Display settings
					</RouterLink>
				</div>
				<div class="group right">
					<template v-if="!analyzer">
						<button class="isr-btn sm" :disabled="!view" @click="resetZoom"><icon list="fas" name="magnifying-glass-minus" /> Reset zoom</button>
						<button class="isr-btn sm" :class="{ active: paused }" @click="togglePause">
							<icon list="fas" :name="paused ? 'play' : 'pause'" /> {{ paused ? 'Resume' : 'Pause' }}
						</button>
						<button class="isr-btn sm" :disabled="!latest" title="Mark the strongest signal in view" @click="peakMarker()"><icon list="fas" name="location-dot" /> Peak</button>
						<button class="isr-btn sm" :disabled="!latest" @click="saveImage"><icon list="fas" name="image" /> Save image</button>
					</template>
					<button class="isr-btn sm" :title="isFullscreen ? 'Exit fullscreen (F or Esc)' : 'Fullscreen (F)'" @click="toggleFullscreen">
						<icon list="fas" :name="isFullscreen ? 'compress' : 'expand'" /> {{ isFullscreen ? 'Exit fullscreen' : 'Fullscreen' }}
					</button>
				</div>
			</div>

			<SignalAnalyzer v-if="analyzer" />

			<div v-if="!analyzer" class="viewer-wrap">
				<WaterfallView
					ref="viewer"
					:rows="rows"
					:quant="wf.quant"
					:view="shownView"
					:db-min="prefs.dbMin"
					:db-max="prefs.dbMax"
					:palette="prefs.palette"
					:max-hold="held"
					:show-max-hold="prefs.showMaxHold"
					:overlays="overlays"
					:reference="refQ"
					:show-band-plan="prefs.showBandPlan"
					:show-spectrum="prefs.showSpectrum"					:markers="markers"
					@update:view="setView"
					@select="onSelect"
					@add-marker="addMarker"
				/>
				<div v-if="paused" class="paused-tag"><icon list="fas" name="pause" /> Paused — rows still arriving</div>

				<div v-if="selection" class="sel-pop">
					<strong>{{ formatMhz(selection.lo, selWidth) }} – {{ formatMhz(selection.hi, selWidth) }} MHz</strong>
					<small v-if="selGuess" class="guess" :title="selGuess.guesses.map((g) => g.name + ': ' + g.why).join(' · ')">
						<icon list="fas" name="lightbulb" />
						<template v-if="selGuess.guesses.length">{{ selGuess.guesses[0].confidence === 'likely' ? 'Likely' : 'Possibly' }} {{ selGuess.guesses[0].name }}</template>
						<template v-else>Unknown signal</template>
						· {{ formatBw(selGuess.width) }} wide<template v-if="selGuess.duty != null"> · present {{ Math.round(selGuess.duty * 100) }}% of the time</template>
					</small>
					<button class="isr-btn sm" :disabled="selWidth > 66" :title="selWidth > 66 ? 'Measure works on channels up to ~66 MHz' : 'Channel power, occupied bandwidth and ACPR'" @click="measureSelection"><icon list="fas" name="ruler-horizontal" /> Measure</button>
					<small>{{ selWidth >= 1 ? `${selWidth.toFixed(2)} MHz wide` : `${(selWidth * 1000).toFixed(1)} kHz wide` }}</small>
					<button class="isr-btn sm" @click="zoomToSelection"><icon list="fas" name="magnifying-glass-plus" /> Zoom</button>
					<button class="isr-btn sm" :disabled="selWidth > 200 || focusBusy" :title="selWidth > 200 ? 'The analyzer can focus on at most 200 MHz' : 'Sweep this span at high resolution'" @click="focusSelection">
						<icon list="fas" name="crosshairs" /> Focus analyzer
					</button>
					<button class="isr-btn sm" @click="peakInSelection"><icon list="fas" name="location-dot" /> Mark peak</button>
					<button class="isr-btn sm" @click="testSelection"><icon list="fas" name="tower-broadcast" /> Test equipment here</button>
					<button class="isr-btn sm" :disabled="selWidth > 200" :title="selWidth > 200 ? 'A recording can cover at most 200 MHz' : 'Record this band so it can be replayed later'" @click="recordSelection"><icon list="fas" name="circle-dot" /> Record this band</button>
					<button class="isr-btn sm" title="Open this carrier in the signal analyzer (constellation)" @click="analyzeSelection"><icon list="fas" name="bullseye" /> Analyze signal</button>
					<button class="isr-btn sm" @click="ignoreSelection"><icon list="fas" name="eye-slash" /> Ignore in detection</button>
					<button class="icon-btn" aria-label="Close" @click="selection = null"><icon list="far" name="times" /></button>
				</div>
			</div>

			<div v-if="!analyzer && changes.length" class="changes">
				<span class="lbl">Changes vs reference</span>
				<button v-for="c in changes" :key="c.mhz + c.kind" class="chip" :class="c.kind" title="Zoom here" @click="setView({ lo: c.lo - (c.hi - c.lo) * 3 - latest.stepMhz * 10, hi: c.hi + (c.hi - c.lo) * 3 + latest.stepMhz * 10 })">
					{{ formatMhz(c.mhz, 10) }} MHz {{ c.deltaDb > 0 ? '+' : '' }}{{ c.deltaDb.toFixed(0) }} dB {{ c.kind === 'new' ? '(new/stronger)' : '(gone/weaker)' }}
				</button>
			</div>

			<div v-if="!analyzer" class="foot">
				<span v-if="status">
					{{ wf.stream === 'focus' ? 'Focus' : 'Full span' }} · {{ status.resolution }} per column · {{ status.rows }} rows ({{ status.history }})
					<template v-if="status.rate"> · {{ status.rate }}</template>
					<template v-if="status.age != null"> · last row {{ status.age }} s ago</template>
					<template v-if="noiseFloor != null"> · floor ≈ {{ noiseFloor.toFixed(0) }} dBm</template>
				</span>
				<span v-else-if="wf.stream === 'focus' && !wf.focus">No focus span set — pick one above or drag across the full-span view.</span>
				<span v-else>Waiting for rows…</span>
				<span class="hint">Drag to select · wheel to zoom · Shift+drag to pan · double-click for a marker · W waterfall only · F fullscreen</span>
				<span v-if="actionMsg" :class="actionTone">{{ actionMsg }}</span>
				<span v-if="wf.errored" class="bad">{{ wf.errorMessage }}</span>
			</div>

			<p v-if="analyzer && actionMsg" class="foot" :class="actionTone">{{ actionMsg }}</p>

			<div v-if="!analyzer && markerRows.length" class="markers">
				<table>
					<thead>
						<tr>
							<th></th><th>Frequency</th><th>Live</th><th>Max hold</th><th>Occupancy</th><th>Δ vs {{ markerRows[0].label }}</th><th>Band</th><th></th>
						</tr>
					</thead>
					<tbody>
						<tr v-for="m in markerRows" :key="m.id">
							<td><span class="swatch" :style="{ background: m.color }"></span>{{ m.label }}</td>
							<td>{{ m.mhz.toFixed(m.mhz > 1000 ? 4 : 5) }} MHz</td>
							<td>{{ m.live.toFixed(1) }} dBm</td>
							<td>{{ m.max != null ? `${m.max.toFixed(1)} dBm` : '—' }}</td>
							<td :title="'Share of rows above the noise floor + 10 dB'">{{ m.occ != null ? `${(m.occ * 100).toFixed(0)} %` : '—' }}</td>
							<td>{{ m.dF != null ? `${fmtHz(m.dF)}, ${m.dDb >= 0 ? '+' : ''}${m.dDb.toFixed(1)} dB` : '—' }}</td>
							<td>{{ m.band }}</td>
							<td class="tools">
								<button class="icon-btn" title="Test equipment at this frequency" @click="router.push({ path: '/rf-test', query: { freq: m.mhz.toFixed(6) } })"><icon list="fas" name="tower-broadcast" /></button>
								<button class="icon-btn" title="Remove" @click="removeMarker(m.id)"><icon list="fas" name="trash" /></button>
							</td>
						</tr>
					</tbody>
				</table>
				<div class="marker-actions">
					<button class="isr-btn sm" @click="exportMarkers"><icon list="fas" name="file-csv" /> Markers CSV</button>
					<button class="isr-btn sm" @click="markers = []">Clear markers</button>
				</div>
			</div>
		</div>
	</DashboardContent>
</template>

<style scoped>
.wf-page {
	position: relative;
	width: 100%;
	flex: 1;
	min-height: 0;
	display: flex;
	flex-direction: column;
	gap: 0.5rem;
}

/* The fullscreen element is painted on its own black backdrop, so it needs
   the page's background and some breathing room at the screen edges. */
.wf-page.fs {
	background: #141414;
	padding: 0.75rem 1rem;
	box-sizing: border-box;
	overflow: auto;
}
.wf-page.fs .viewer-wrap { min-height: 50vh; }

.banner {
	display: flex;
	align-items: center;
	gap: 0.6rem;
	padding: 0.6rem 0.9rem;
	border: 1px solid currentColor;
	background: rgba(239, 68, 68, 0.08);
	border-radius: 6px;
}
.banner span { color: var(--color-text-secondary); }

.seg { display: inline-flex; border: 1px solid #5a5a5a; border-radius: 8px; overflow: hidden; }
.seg button {
	background: transparent;
	color: var(--color-text-secondary);
	border: none;
	padding: 4px 14px;
	font-weight: 600;
	cursor: pointer;
}
.seg button.on { background: var(--color-action); color: #fff; }
.seg button:disabled { opacity: 0.45; cursor: not-allowed; }

.bar {
	display: flex;
	flex-wrap: wrap;
	gap: 0.5rem 1.25rem;
	align-items: center;
}
.group { display: flex; align-items: center; gap: 0.4rem; flex-wrap: wrap; }
.group.right { margin-left: auto; }
.lbl { font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.5px; color: var(--color-text-muted); }
.dash { color: var(--color-text-muted); }
.note { font-size: 0.85rem; color: var(--color-text-secondary); }
.note.warn { color: var(--color-warning); }

input, select {
	background: var(--color-bg-sunken);
	color: var(--color-text-primary);
	border: 1px solid var(--color-border);
	border-radius: 6px;
	padding: 0.25rem 0.45rem;
	font-size: 0.9rem;
}
input[type='number'] { width: 7.5rem; }
input.db { width: 4.8rem; }
.legend { width: 140px; height: 12px; border-radius: 3px; border: 1px solid #444; }
.chk { display: inline-flex; align-items: center; gap: 0.3rem; font-size: 0.88rem; color: var(--color-text-secondary); }
.chk input { width: auto; }
.chk.dim { opacity: 0.45; }

.viewer-wrap {
	position: relative;
	flex: 1;
	min-height: 360px;
	border: 2px solid #383838;
}

.paused-tag {
	position: absolute;
	top: 6px;
	right: 12px;
	padding: 0.15rem 0.6rem;
	border-radius: 4px;
	background: rgba(245, 158, 11, 0.9);
	color: #111;
	font-weight: 600;
	font-size: 0.8rem;
	pointer-events: none;
}

.sel-pop {
	position: absolute;
	left: 50%;
	top: 10px;
	transform: translateX(-50%);
	display: flex;
	flex-wrap: wrap;
	align-items: center;
	gap: 0.4rem;
	padding: 0.5rem 0.7rem;
	max-width: calc(100% - 24px);
	background: rgba(20, 20, 20, 0.96);
	border: 1px solid var(--color-accent);
	border-radius: 8px;
	box-shadow: 0 8px 24px rgba(0, 0, 0, 0.5);
	z-index: 2;
}
.sel-pop strong { color: var(--color-text-primary); }
.sel-pop small { color: var(--color-text-muted); margin-right: 0.4rem; }

.changes { display: flex; flex-wrap: wrap; gap: 0.4rem; align-items: center; }
.chip { background: rgba(192, 132, 252, 0.12); border: 1px solid rgba(192, 132, 252, 0.45); color: #e9d5ff; border-radius: 12px; padding: 1px 10px; font-size: 0.82rem; cursor: pointer; }
.chip.gone { background: rgba(100, 116, 139, 0.15); border-color: rgba(100, 116, 139, 0.5); color: #cbd5e1; }
.chk { display: inline-flex; align-items: center; gap: 0.3rem; font-size: 0.85rem; color: var(--color-text-secondary); }
.sel-pop .guess { color: #fde68a; max-width: 100%; }
.foot {
	display: flex;
	flex-wrap: wrap;
	gap: 0.3rem 1rem;
	font-size: 0.83rem;
	color: var(--color-text-secondary);
	font-variant-numeric: tabular-nums;
}
.foot .hint { color: var(--color-text-muted); }
.ok { color: var(--color-success); }
.bad { color: var(--color-error); }

.markers {
	border: 2px solid #383838;
	background: linear-gradient(180deg, rgb(25, 25, 25) 0%, rgb(20, 20, 20) 100%);
	max-height: 210px;
	overflow: auto;
}
table { width: 100%; border-collapse: collapse; font-size: 0.88rem; }
th { text-align: left; color: var(--color-text-muted); font-weight: 500; padding: 0.3rem 0.6rem; position: sticky; top: 0; background: #1b1b1b; }
td { padding: 0.3rem 0.6rem; color: var(--color-text-secondary); border-bottom: 1px solid rgba(133, 133, 133, 0.08); white-space: nowrap; font-variant-numeric: tabular-nums; }
.swatch { display: inline-block; width: 0.7rem; height: 0.7rem; border-radius: 2px; margin-right: 0.35rem; vertical-align: -1px; }
.tools { width: 1%; }
.marker-actions { display: flex; gap: 0.4rem; padding: 0.4rem 0.6rem; }

.isr-btn {
	text-decoration: none;
	display: inline-flex;
	align-items: center;
	gap: 0.35rem;
	padding: 6px 14px;
	color: #fff;
	border: 1px solid #5a5a5a;
	border-radius: 8px;
	font-weight: 600;
	cursor: pointer;
	white-space: nowrap;
	background: rgba(64, 64, 64, 0.8);
	display: inline-flex;
	align-items: center;
	gap: 0.4rem;
}
.isr-btn.sm { padding: 3px 10px; font-size: 0.84rem; }
.isr-btn:hover:not(:disabled) { border-color: var(--color-accent); }
.isr-btn:disabled { opacity: 0.45; cursor: not-allowed; }
.isr-btn.active { border-color: var(--color-warning); color: var(--color-warning); }

.icon-btn {
	background: transparent;
	border: none;
	color: var(--color-text-muted);
	cursor: pointer;
	padding: 0.15rem 0.35rem;
}
.icon-btn:hover { color: var(--color-text-primary); }
</style>
