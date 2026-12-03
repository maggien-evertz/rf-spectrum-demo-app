<script setup>
// Spectrum of one equipment test, used by RfTestLive and RfTestResult. Narrow
// spans read best as an offset (kHz) from the assigned frequency, so x is
// relative whenever `centerMhz` is given; a locate sweep over hundreds of MHz
// stays in absolute MHz. Props only (trace, series, centerMhz, tolerance,
// channel bandwidth, measured frequency, hopper band); no events or stores.
import { computed } from 'vue'

const props = defineProps({
	trace: { type: Object, default: null },
	// [{ key, name, color, width?, dash? }]: which arrays of `trace` to draw
	series: { type: Array, required: true },
	centerMhz: { type: Number, default: null },
	toleranceHz: { type: Number, default: null },
	channelBwKhz: { type: Number, default: null },
	measuredMhz: { type: Number, default: null },
	// A hopper's authorised band: shaded with marked edges, instead of an
	// "assigned" line plus tolerance.
	bandLowMhz: { type: Number, default: null },
	bandHighMhz: { type: Number, default: null },
	emptyText: { type: String, default: 'No sweep yet' },
})

const relative = computed(() => props.centerMhz != null)

function x(mhz) {
	return relative.value ? (mhz - props.centerMhz) * 1000 : mhz
}

const drawn = computed(() => {
	const t = props.trace
	if (!t) return []
	return props.series
		.filter((s) => Array.isArray(t[s.key]) && t[s.key].length)
		.map((s) => ({ ...s, data: t[s.key].map((v, i) => [x(t.start_mhz + i * t.step_mhz), v]) }))
})

const chartSeries = computed(() => drawn.value.map((s) => ({ name: s.name, data: s.data })))

function vline(at, color, label, dash = 0) {
	return {
		x: at,
		borderColor: color,
		strokeDashArray: dash,
		label: label ? {
			text: label,
			borderWidth: 0,
			orientation: 'horizontal',
			style: { background: color, color: '#0f0f0f', fontSize: '11px', fontWeight: 600 },
		} : undefined,
	}
}

const annotations = computed(() => {
	const xs = []
	if (props.bandLowMhz != null && props.bandHighMhz != null) {
		xs.push({ x: x(props.bandLowMhz), x2: x(props.bandHighMhz), fillColor: '#22c55e', opacity: 0.1, borderColor: 'transparent' })
		xs.push(vline(x(props.bandLowMhz), '#22c55e', 'band', 4))
		xs.push(vline(x(props.bandHighMhz), '#22c55e', '', 4))
	} else if (relative.value) {
		if (props.channelBwKhz) {
			xs.push({ x: -props.channelBwKhz / 2, x2: props.channelBwKhz / 2, fillColor: '#21b1f3', opacity: 0.06, borderColor: 'transparent' })
		}
		if (props.toleranceHz) {
			const k = props.toleranceHz / 1000
			xs.push({ x: -k, x2: k, fillColor: '#22c55e', opacity: 0.14, borderColor: 'transparent' })
		}
		xs.push(vline(0, '#22c55e', 'assigned', 4))
	}
	if (props.measuredMhz != null) xs.push(vline(x(props.measuredMhz), '#f8fafc', 'measured'))
	return { xaxis: xs }
})

const options = computed(() => ({
	chart: {
		type: 'line',
		height: '100%',
		background: 'transparent',
		fontFamily: 'Barlow, Segoe UI, Helvetica Neue, Arial, Noto Sans, sans-serif',
		parentHeightOffset: 0,
		animations: { enabled: false },
		toolbar: { show: false },
		zoom: { enabled: false },
	},
	colors: drawn.value.map((s) => s.color),
	stroke: { width: drawn.value.map((s) => s.width ?? 1.25), curve: 'straight', dashArray: drawn.value.map((s) => s.dash ?? 0) },
	markers: { size: 0 },
	dataLabels: { enabled: false },
	legend: { show: true, position: 'top', horizontalAlign: 'left', labels: { colors: '#e5e7eb' }, fontSize: '12px' },
	grid: { borderColor: 'rgba(64, 64, 64, 0.6)', strokeDashArray: 4 },
	xaxis: {
		type: 'numeric',
		min: props.trace ? x(props.trace.start_mhz) : undefined,
		max: props.trace ? x(props.trace.stop_mhz) : undefined,
		tickAmount: 10,
		title: {
			text: relative.value ? `Offset from ${props.centerMhz.toFixed(6)} MHz (kHz)` : 'Frequency (MHz)',
			style: { color: '#9ca3af', fontWeight: 500 },
		},
		labels: {
			style: { colors: '#9ca3af', fontSize: '12px' },
			formatter: (v) => (relative.value ? Number(v).toFixed(Math.abs(v) < 10 ? 1 : 0) : Number(v).toFixed(1)),
		},
		tooltip: { enabled: false },
	},
	yaxis: {
		title: { text: 'Level at analyzer (dBm)', style: { color: '#9ca3af', fontWeight: 500 } },
		labels: { style: { colors: '#9ca3af', fontSize: '12px' }, formatter: (v) => v?.toFixed(0) },
		forceNiceScale: true,
	},
	tooltip: {
		theme: 'dark',
		shared: true,
		x: {
			formatter: (v) => (relative.value
				? `${(props.centerMhz + v / 1000).toFixed(6)} MHz (${v >= 0 ? '+' : ''}${Number(v).toFixed(2)} kHz)`
				: `${Number(v).toFixed(4)} MHz`),
		},
		y: { formatter: (v) => (v == null ? '' : `${v.toFixed(1)} dBm`) },
	},
	annotations: annotations.value,
}))
</script>

<template>
	<div class="rf-chart">
		<VueApexCharts v-if="chartSeries.length" type="line" height="100%" :options="options" :series="chartSeries" />
		<div v-else class="empty">
			<icon list="fas" name="tower-broadcast" size="2x" />
			<p>{{ emptyText }}</p>
		</div>
	</div>
</template>

<style scoped>
.rf-chart {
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
	gap: 0.75rem;
	color: var(--color-text-muted);
	text-align: center;
	padding: 1rem;
}
</style>
