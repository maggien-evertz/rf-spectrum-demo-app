<script setup>
// Full-span trace from spectrum_monitor.py. The monitor has already max-pooled
// the 8000-odd bins down to ~1500 so a narrow carrier still shows at this zoom;
// every series shares the same start/step, so x is rebuilt from those two.
import { computed, ref, watch } from 'vue'

const props = defineProps({
	trace: { type: Object, default: null },
	active: { type: Array, default: () => [] },
	pending: { type: Array, default: () => [] },
	showCfar: { type: Boolean, default: true },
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
		// Redrawn every couple of seconds with thousands of points: tweening that
		// costs more than it shows, and zoom would be reset by each refresh anyway.
		animations: { enabled: false },
		toolbar: { show: false },
		zoom: { enabled: false },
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
		min: props.trace?.start_mhz,
		max: props.trace?.stop_mhz,
		tickAmount: 12,
		title: { text: 'Frequency (MHz)', style: { color: '#9ca3af', fontWeight: 500 } },
		labels: { style: { colors: '#9ca3af', fontSize: '12px' }, formatter: (v) => Math.round(v) },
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
</script>

<template>
	<div class="spectrum-chart">
		<VueApexCharts v-if="series.length" type="line" height="100%" :options="options" :series="series" />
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
