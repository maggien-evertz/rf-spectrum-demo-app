<script setup>
// Occupancy tab of the Analysis Tools page: for each frequency, the share of
// monitoring sweeps in which it was busy, by hour of day or by date, as a heat
// map. The monitor builds it from every analysed sweep (one per scan
// interval). Emits 'measure' {lo, hi}. Uses analysisStore.getOccupancy
// (refreshed every 60 s) and prefsStore. View options saved in localStorage.
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useAnalysisStore } from '@/stores/analysisStore'
import { usePrefsStore } from '@/stores/prefsStore'
import { paletteColor, niceTicks, formatMhz, bandAt } from '@/utils/waterfall'
import { identifySignal } from '@/utils/identify'

const emit = defineEmits(['measure'])
const api = useAnalysisStore()
const prefs = usePrefsStore()

const OCC_KEY = 'rfdemo.analysis.occupancy'
const occSaved = (() => { try { return JSON.parse(localStorage.getItem(OCC_KEY) || '{}') || {} } catch { return {} } })()
const mode = ref(['absolute', 'baseline'].includes(occSaved.mode) ? occSaved.mode : 'absolute')
const by = ref(['hour', 'day'].includes(occSaved.by) ? occSaved.by : 'hour')
watch([mode, by], ([m, b]) => { try { localStorage.setItem(OCC_KEY, JSON.stringify({ mode: m, by: b })) } catch { /* not remembered */ } })
const data = ref(null)
const error = ref('')
const view = ref(null)            // { lo, hi } MHz
const wrap = ref(null)
const canvas = ref(null)
let hover = null
let drag = null
let timer = null
let W = 0
const H_LINE = 70
const GL = 64
const GR = 10
const AXIS = 22

async function load() {
	try {
		data.value = (await api.getOccupancy(mode.value)).occupancy
		error.value = ''
	} catch (e) {
		error.value = e.message
	}
}
watch(mode, load)
onMounted(() => { load(); timer = setInterval(load, 60000); window.addEventListener('resize', draw) })
onBeforeUnmount(() => { clearInterval(timer); window.removeEventListener('resize', draw) })

const rows = computed(() => {
	const d = data.value
	if (!d) return []
	const list = by.value === 'hour' ? d.hours.map((h) => ({ label: `${String(h.hour).padStart(2, '0')}:00`, n: h.n, d: h.d }))
		: d.days.map((x) => ({ label: x.date.slice(5), n: x.n, d: x.d }))
	return list.map((r) => {
		if (!r.d) return { ...r, v: null }
		const bin = atob(r.d)
		const v = new Uint8Array(bin.length)
		for (let i = 0; i < bin.length; i++) v[i] = bin.charCodeAt(i)
		return { ...r, v }
	})
})
const grid = computed(() => data.value?.grid)
const full = computed(() => grid.value ? { lo: grid.value.start_mhz - grid.value.step_mhz / 2, hi: grid.value.start_mhz + grid.value.step_mhz * (grid.value.cols - 0.5) } : { lo: 0, hi: 1 })
const v = () => view.value || full.value
const rowH = () => Math.max(10, Math.min(22, Math.floor(480 / Math.max(1, rows.value.length))))
const heatH = () => rows.value.length * rowH()
const totalH = () => H_LINE + AXIS + heatH() + 4

function colOf(mhz) { const g = grid.value; return Math.round((mhz - g.start_mhz) / g.step_mhz) }

function draw() {
	const el = canvas.value
	const g = grid.value
	if (!el || !wrap.value) return
	W = wrap.value.clientWidth
	const dpr = window.devicePixelRatio || 1
	const H = totalH()
	el.width = Math.round(W * dpr); el.height = Math.round(H * dpr)
	el.style.width = `${W}px`; el.style.height = `${H}px`
	const ctx = el.getContext('2d')
	ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
	ctx.fillStyle = '#0b0b0b'
	ctx.fillRect(0, 0, W, H)
	if (!g) return
	const { lo, hi } = v()
	const pw = W - GL - GR
	const X = (mhz) => GL + ((mhz - lo) / (hi - lo)) * pw
	const c0 = Math.max(0, colOf(lo) - 1)
	const c1 = Math.min(g.cols - 1, colOf(hi) + 1)
	ctx.font = '11px Barlow, Segoe UI, sans-serif'

	// overall occupancy line (all history)
	const ov = data.value.overall
	ctx.fillStyle = '#9ca3af'; ctx.textAlign = 'right'; ctx.textBaseline = 'middle'
	for (const p of [0, 50, 100]) {
		const y = 6 + (1 - p / 100) * (H_LINE - 12)
		ctx.fillText(`${p}%`, GL - 6, y)
		ctx.strokeStyle = 'rgba(80,80,80,0.4)'; ctx.beginPath(); ctx.moveTo(GL, y); ctx.lineTo(W - GR, y); ctx.stroke()
	}
	if (ov) {
		ctx.beginPath()
		for (let c = c0; c <= c1; c++) {
			const x = X(g.start_mhz + c * g.step_mhz)
			const y = 6 + (1 - ov[c]) * (H_LINE - 12)
			if (c === c0) ctx.moveTo(x, y); else ctx.lineTo(x, y)
		}
		ctx.strokeStyle = '#21b1f3'; ctx.lineWidth = 1.2; ctx.stroke(); ctx.lineWidth = 1
	}
	// frequency axis
	ctx.textAlign = 'center'; ctx.textBaseline = 'top'
	for (const f of niceTicks(lo, hi, Math.max(3, Math.floor(pw / 100)))) {
		ctx.fillStyle = '#9ca3af'; ctx.fillText(formatMhz(f, hi - lo), X(f), H_LINE + 4)
	}
	// heat map
	const top = H_LINE + AXIS
	const rh = rowH()
	const lut = []
	for (let i = 0; i < 256; i++) lut.push(i === 0 ? '#141414' : `rgb(${paletteColor('inferno', 0.08 + (i / 255) * 0.92).join(',')})`)
	rows.value.forEach((r, ri) => {
		const y = top + ri * rh
		ctx.fillStyle = '#9ca3af'; ctx.textAlign = 'right'; ctx.textBaseline = 'middle'
		ctx.fillText(r.label, GL - 6, y + rh / 2)
		if (!r.v) { ctx.fillStyle = '#121212'; ctx.fillRect(GL, y, pw, rh - 1); return }
		for (let c = c0; c <= c1; c++) {
			const x0 = X(g.start_mhz + (c - 0.5) * g.step_mhz)
			const x1 = X(g.start_mhz + (c + 0.5) * g.step_mhz)
			ctx.fillStyle = lut[r.v[c]]
			ctx.fillRect(x0, y, Math.max(1, x1 - x0 + 0.5), rh - 1)
		}
	})
	if (drag) {
		ctx.fillStyle = 'rgba(33,177,243,0.2)'
		ctx.fillRect(Math.min(drag.x0, drag.x), 0, Math.abs(drag.x - drag.x0), H)
	}
	if (hover && hover.x >= GL && hover.x <= W - GR) {
		const mhz = lo + ((hover.x - GL) / pw) * (hi - lo)
		const c = Math.max(0, Math.min(g.cols - 1, colOf(mhz)))
		const lines = [`${formatMhz(mhz, (hi - lo) / 20)} MHz`]
		if (ov) lines.push(`Overall ${(ov[c] * 100).toFixed(1)}% busy`)
		const ri = Math.floor((hover.y - top) / rh)
		if (ri >= 0 && ri < rows.value.length && rows.value[ri].v) lines.push(`${rows.value[ri].label}: ${((rows.value[ri].v[c] / 255) * 100).toFixed(0)}% (${rows.value[ri].n} sweeps)`)
		const b = bandAt(mhz)
		if (b) lines.push(b.name)
		ctx.strokeStyle = 'rgba(255,255,255,0.5)'; ctx.beginPath(); ctx.moveTo(hover.x + 0.5, 0); ctx.lineTo(hover.x + 0.5, H); ctx.stroke()
		ctx.font = '12px Barlow, Segoe UI, sans-serif'
		const w = Math.max(...lines.map((l) => ctx.measureText(l).width)) + 12
		const h = lines.length * 15 + 8
		let bx = hover.x + 12
		if (bx + w > W) bx = hover.x - w - 12
		const by = Math.min(Math.max(2, hover.y - h / 2), H - h - 2)
		ctx.fillStyle = 'rgba(20,20,20,0.92)'; ctx.fillRect(bx, by, w, h)
		ctx.fillStyle = '#e5e7eb'; ctx.textAlign = 'left'; ctx.textBaseline = 'top'
		lines.forEach((l, i) => ctx.fillText(l, bx + 6, by + 4 + i * 15))
	}
}
watch([rows, view, by], () => requestAnimationFrame(draw), { flush: 'post' })

function px(e) { const r = canvas.value.getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top } }
function mhzAt(x) { const { lo, hi } = v(); return lo + ((x - GL) / (W - GL - GR)) * (hi - lo) }
function down(e) { const p = px(e); drag = { x0: p.x, x: p.x }; canvas.value.setPointerCapture(e.pointerId) }
function move(e) { hover = px(e); if (drag) drag.x = hover.x; draw() }
function up() {
	if (drag && Math.abs(drag.x - drag.x0) > 5) {
		const a = mhzAt(Math.min(drag.x0, drag.x)); const b = mhzAt(Math.max(drag.x0, drag.x))
		view.value = { lo: a, hi: b }
	}
	drag = null
	draw()
}
function leave() { hover = null; draw() }

const busiest = computed(() => (data.value?.busiest || []).map((b) => ({ ...b, guess: identifySignal({ centerMhz: (b.low_mhz + b.high_mhz) / 2, bwMhz: b.high_mhz - b.low_mhz })[0] })))
const sweeps = computed(() => (data.value?.days || []).reduce((a, d) => a + d.n, 0))
</script>

<template>
	<div class="panel">
		<div class="card">
			<h2><icon list="fas" name="table-cells" /> Spectrum occupancy
				<small v-if="data" class="sub">{{ sweeps.toLocaleString() }} sweeps since {{ prefs.formatTime(data.started_at) }}</small></h2>
			<div class="bar">
				<div class="seg">
					<button :class="{ on: mode === 'absolute' }" title="Any emission above the noise floor (+10 dB)" @click="mode = 'absolute'">Any signal</button>
					<button :class="{ on: mode === 'baseline' }" title="Only above its normal level (baseline + 6 dB), i.e. unusual activity" @click="mode = 'baseline'">Above normal</button>
				</div>
				<div class="seg">
					<button :class="{ on: by === 'hour' }" @click="by = 'hour'">By hour of day</button>
					<button :class="{ on: by === 'day' }" @click="by = 'day'">By date</button>
				</div>
				<button class="isr-btn sm" :disabled="!view" @click="view = null"><icon list="fas" name="magnifying-glass-minus" /> Reset zoom</button>
				<span class="hint">Drag across the map to zoom. Brighter = busier.</span>
			</div>
			<p v-if="error" class="error">{{ error }}</p>
			<p v-else-if="!data" class="hint">No occupancy yet: it starts counting once the monitor has learned its baseline, then adds every analysed sweep (one per scan interval). Leave it running for a day for the hour-of-day view to fill in.</p>
			<div ref="wrap" class="heat" :class="{ hidden: !data }">
				<canvas ref="canvas" @pointerdown="down" @pointermove="move" @pointerup="up" @pointerleave="leave" />
			</div>
		</div>
		<div v-if="busiest.length" class="card">
			<h2>Busiest bands <small class="sub">Over all history · {{ mode === 'absolute' ? 'Any signal' : 'Above normal' }}</small></h2>
			<table>
				<thead><tr><th>Band (MHz)</th><th class="num">Average busy</th><th class="num">Peak busy</th><th>Looks like</th><th></th></tr></thead>
				<tbody>
					<tr v-for="b in busiest" :key="b.low_mhz">
						<td>{{ b.low_mhz.toFixed(1) }} – {{ b.high_mhz.toFixed(1) }}</td>
						<td class="num">{{ (b.mean * 100).toFixed(0) }}%</td><td class="num">{{ (b.max * 100).toFixed(0) }}%</td>
						<td class="muted">{{ b.guess ? b.guess.name : bandAt((b.low_mhz + b.high_mhz) / 2)?.name || '' }}</td>
						<td class="tools-cell">
							<button class="icon-btn" title="Zoom the map here" @click="view = { lo: b.low_mhz - 5, hi: b.high_mhz + 5 }"><icon list="fas" name="magnifying-glass-plus" /></button>
							<button v-if="b.high_mhz - b.low_mhz <= 66" class="icon-btn" title="Measure" @click="emit('measure', { lo: b.low_mhz, hi: b.high_mhz })"><icon list="fas" name="ruler-horizontal" /></button>
						</td>
					</tr>
				</tbody>
			</table>
		</div>
	</div>
</template>

<style scoped>
.panel { display: flex; flex-direction: column; gap: 1rem; }
.bar { display: flex; flex-wrap: wrap; gap: 0.6rem 1rem; align-items: center; }
.heat { border: 1px solid #383838; border-radius: 4px; overflow: hidden; touch-action: none; }
.heat.hidden { display: none; }
canvas { display: block; cursor: crosshair; }
.muted { color: var(--color-text-muted); font-size: 0.85rem; }
.tools-cell { text-align: right; white-space: nowrap; }
</style>
