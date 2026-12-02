<script setup>
// Full-span trace from spectrum_monitor.py. The monitor has already max-pooled
// the 8000-odd bins down to ~1500 so a narrow carrier still shows at this zoom;
// every series shares the same start/step, so x is rebuilt from those two.
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps({
	trace: { type: Object, default: null },
	active: { type: Array, default: () => [] },
	pending: { type: Array, default: () => [] },
	showCfar: { type: Boolean, default: true },
	// Frequency zoom { lo, hi } in MHz, or null for the full span. Held by the
	// page (and remembered there) because the chart is redrawn several times a
	// second and ApexCharts' own zoom would not survive that.
	zoom: { type: Object, default: null },
})
const emit = defineEmits(['zoom'])

// Narrowest zoom: the trace is pooled to ~1500 points across the band, so
// below a few bins there is nothing more to see (the Waterfall has detail).
const MIN_SPAN_BINS = 8
const xRange = computed(() => {
	const t = props.trace
	if (!t) return null
	const full = { lo: t.start_mhz, hi: t.stop_mhz }
	const z = props.zoom
	if (!z || !(z.hi > z.lo)) return full
	const lo = Math.max(full.lo, z.lo)
	const hi = Math.min(full.hi, z.hi)
	return hi > lo ? { lo, hi } : full
})

function onZoomed(_ctx, { xaxis }) {
	const t = props.trace
	if (!t || xaxis?.min == null || xaxis?.max == null) return
	const minSpan = MIN_SPAN_BINS * (t.step_mhz || 0.001)
	let { min: lo, max: hi } = xaxis
	if (hi - lo < minSpan) {
		const c = (lo + hi) / 2
		lo = c - minSpan / 2
		hi = c + minSpan / 2
	}
	lo = Math.max(t.start_mhz, lo)
	hi = Math.min(t.stop_mhz, hi)
	const full = lo <= t.start_mhz && hi >= t.stop_mhz
	ownZoom = full ? null : { lo, hi }
	emit('zoom', ownZoom)
}

// A drag zoom is already shown by ApexCharts. Any other change (buttons,
// Reset Zoom, restored from a previous visit) remounts the chart so its
// internal zoom state cannot hold on to an old range.
let ownZoom
const chartKey = ref(0)
const sameZoom = (a, b) => (a == null && b == null) || (a != null && b != null && a.lo === b.lo && a.hi === b.hi)
watch(() => props.zoom && { lo: props.zoom.lo, hi: props.zoom.hi }, (z) => {
	if (ownZoom === undefined || !sameZoom(z, ownZoom)) chartKey.value++
	ownZoom = undefined
})

// Tick labels: whole MHz across the band, decimals once zoomed in.
const tickDecimals = computed(() => {
	const r = xRange.value
	const span = r ? r.hi - r.lo : 1000
	return span > 100 ? 0 : span > 10 ? 1 : span > 1 ? 2 : 3
})

// Steady power axis. Auto-scaling to every sweep made the whole trace jump
// whenever the strongest signal crossed a 10 dB step (the noise floor itself
// was steady). The range widens at once when the data needs it, and only
// tightens again after the data has fitted a smaller range for a minute.
const SHRINK_AFTER_MS = 60000
const yRange = ref(null)
let shrinkSince = 0
watch(() => props.trace, (t) => {
	if (!t?.current?.length) return
	let lo = Infinity
	let hi = -Infinity
	// Live trace and baseline set the range; the alarm threshold can spike far
	// higher at the bottom of the band (noisy below ~10 MHz) and is clipped.
	for (const arr of [t.current, t.baseline]) {
		if (!arr) continue
		for (const v of arr) {
			if (v < lo) lo = v
			if (v > hi) hi = v
		}
	}
	if (!Number.isFinite(lo) || !Number.isFinite(hi)) return
	const want = { lo: Math.floor((lo - 5) / 10) * 10, hi: Math.ceil((hi + 5) / 10) * 10 }
	const r = yRange.value
	if (!r || want.lo < r.lo || want.hi > r.hi) {
		yRange.value = { lo: Math.min(want.lo, r?.lo ?? want.lo), hi: Math.max(want.hi, r?.hi ?? want.hi) }
		shrinkSince = 0
	} else if (want.lo > r.lo || want.hi < r.hi) {
		if (!shrinkSince) shrinkSince = Date.now()
		else if (Date.now() - shrinkSince > SHRINK_AFTER_MS) {
			yRange.value = want
			shrinkSince = 0
		}
	} else {
		shrinkSince = 0
	}
}, { immediate: true })

const COLORS = {
	current: '#21b1f3',
	baseline: '#9ca3af',
	threshold: '#f59e0b',
	cfar: '#c084fc',
	active: '#ef4444',
	pending: '#f59e0b',
}

function toPoints(values) {
	if (!values || !props.trace) return []
	const { start_mhz: start, step_mhz: step } = props.trace
	return values.map((v, i) => [start + i * step, v])
}

const series = computed(() => {
	const t = props.trace
	if (!t) return []
	const out = [{ name: 'Live Sweep', data: toPoints(t.current), color: COLORS.current, width: 1.25, dash: 0 }]
	if (t.baseline) out.push({ name: 'Baseline (Median)', data: toPoints(t.baseline), color: COLORS.baseline, width: 1, dash: 0 })
	if (t.threshold) out.push({ name: 'Alarm Threshold', data: toPoints(t.threshold), color: COLORS.threshold, width: 1, dash: 4 })
	if (t.cfar && props.showCfar) out.push({ name: 'CFAR Threshold', data: toPoints(t.cfar), color: COLORS.cfar, width: 1, dash: 2 })
	return out
})

// While the mouse button is held on the chart (drag-to-zoom), new sweeps are
// held back: a redraw would wipe ApexCharts' selection box mid-drag. The
// latest sweep is drawn as soon as the button is released.
const dragging = ref(false)
const shown = ref({ series: [], options: {} })
function release() {
	if (!dragging.value) return
	// Deferred so the zoom ApexCharts reports on this same mouse-up has reached
	// the page and come back as the `zoom` prop first; otherwise the held-back
	// redraw would briefly snap the chart back to the old range.
	setTimeout(() => {
		dragging.value = false
		shown.value = { series: series.value, options: options.value }
	}, 0)
}
function onPointerDown(e) {
	if (e.button === 0) dragging.value = true
}
onMounted(() => window.addEventListener('pointerup', release))
onBeforeUnmount(() => window.removeEventListener('pointerup', release))

function band(track, color, label) {
	return {
		x: track.low_mhz,
		x2: track.high_mhz,
		fillColor: color,
		opacity: 0.25,
		borderColor: color,
		label: {
			text: label,
			borderWidth: 0,
			orientation: 'horizontal',
			style: { background: color, color: '#0f0f0f', fontSize: '11px', fontWeight: 600 },
		},
	}
}

const options = computed(() => ({
	chart: {
		type: 'line',
		height: '100%',
		background: 'transparent',
		fontFamily: 'Barlow, Segoe UI, Helvetica Neue, Arial, Noto Sans, sans-serif',
		parentHeightOffset: 0,
		// Redrawn several times a second with thousands of points: tweening that
		// costs more than it shows.
		animations: { enabled: false },
		// Drag across the chart to zoom (frequency only; the power axis stays
		// steady). The page's buttons replace the toolbar.
		toolbar: { show: false, autoSelected: 'zoom' },
		zoom: { enabled: true, type: 'x', autoScaleYaxis: false },
		selection: { enabled: false },
		events: { zoomed: onZoomed },
	},
	colors: series.value.map((x) => x.color),
	stroke: { width: series.value.map((x) => x.width), curve: 'straight', dashArray: series.value.map((x) => x.dash) },
	markers: { size: 0 },
	dataLabels: { enabled: false },
	legend: {
		show: true,
		position: 'top',
		horizontalAlign: 'left',
		labels: { colors: '#e5e7eb' },
		fontSize: '12px',
	},
	grid: { borderColor: 'rgba(64, 64, 64, 0.6)', strokeDashArray: 4 },
	xaxis: {
		type: 'numeric',
		min: xRange.value?.lo,
		max: xRange.value?.hi,
		tickAmount: 12,
		title: { text: 'Frequency (MHz)', style: { color: '#9ca3af', fontWeight: 500 } },
		labels: { style: { colors: '#9ca3af', fontSize: '12px' }, formatter: (v) => Number(v).toFixed(tickDecimals.value) },
		tooltip: { enabled: false },
	},
	yaxis: {
		title: { text: 'Power (dBm)', style: { color: '#9ca3af', fontWeight: 500 } },
		labels: { style: { colors: '#9ca3af', fontSize: '12px' }, formatter: (v) => v?.toFixed(0) },
		...(yRange.value
			? { min: yRange.value.lo, max: yRange.value.hi, tickAmount: Math.max(2, Math.round((yRange.value.hi - yRange.value.lo) / 10)) }
			: { forceNiceScale: true }),
	},
	tooltip: {
		theme: 'dark',
		shared: true,
		x: { formatter: (v) => `${Number(v).toFixed(2)} MHz` },
		y: { formatter: (v) => (v == null ? '' : `${v.toFixed(1)} dBm`) },
	},
	annotations: {
		xaxis: [
			...props.active.map((t) => band(t, COLORS.active, `${t.center_mhz.toFixed(1)} MHz`)),
			...props.pending.map((t) => band(t, COLORS.pending, '?')),
		],
	},
}))

watch([series, options], ([s, o]) => {
	if (!dragging.value) shown.value = { series: s, options: o }
}, { immediate: true })
</script>

<template>
	<div class="spectrum-chart" @pointerdown="onPointerDown">
		<VueApexCharts v-if="shown.series.length" :key="chartKey" type="line" height="100%" :options="shown.options" :series="shown.series" />
		<div v-else class="empty">
			<icon list="fas" name="wave-square" size="2x" />
			<p>Waiting for the first sweep from the analyzer…</p>
		</div>
	</div>
</template>

<style scoped>
.spectrum-chart {
	width: 100%;
	height: 100%;
	min-height: 0;
}

.empty {
	height: 100%;
	display: flex;
	flex-direction: column;
	align-items: center;
	justify-content: center;
	gap: 1rem;
	color: var(--color-text-muted);
}
</style>
