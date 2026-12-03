<script setup>
// One stored or just-finished test result: verdict, every check with its
// reason, key measurements and a printable report (download). Props: result,
// showChart. Emits 'rerun' (result). No store or API calls.
import { computed, ref } from 'vue'
import RfTestChart from '@/components/rftest/RfTestChart.vue'
import {
	CHECK_STATUS, formatFreqError, formatMHz, formatPower, isFiniteNumber, reportHtml, toleranceHz,
} from '@/utils/rfTest'
import { downloadText, safeFilename, stampFragment } from '@/utils/download'

const props = defineProps({
	result: { type: Object, required: true },
	showChart: { type: Boolean, default: true },
})
const emit = defineEmits(['rerun'])

const printError = ref('')
const m = computed(() => props.result.measurements || {})
const p = computed(() => props.result.params || {})
const pass = computed(() => props.result.verdict === 'pass')

const hopping = computed(() => p.value.signal_type === 'hopping')
const tiles = computed(() => (hopping.value
	? [
		{ label: 'Hops seen', value: isFiniteNumber(m.value.band_edge_low_mhz) ? `${m.value.band_edge_low_mhz.toFixed(3)}–${m.value.band_edge_high_mhz.toFixed(3)} MHz` : '—' },
		{ label: 'Channels', value: m.value.channels_seen ?? '—' },
		{ label: 'Output power', value: formatPower(m.value.power_dbm) },
		{ label: 'Hop width', value: isFiniteNumber(m.value.obw_khz) ? `${m.value.obw_khz.toFixed(0)} kHz` : '—' },
	]
	: [
		{ label: 'Measured', value: formatMHz(m.value.frequency_mhz, 6) },
		{ label: 'Frequency error', value: formatFreqError(m.value.freq_error_hz, m.value.freq_error_ppm) },
		{ label: 'Output power', value: formatPower(m.value.power_dbm) },
		{ label: 'Occupied BW', value: isFiniteNumber(m.value.obw_khz) ? `${m.value.obw_khz.toFixed(2)} kHz` : '—' },
	]))

const CHART_SERIES = [
	{ key: 'average', name: 'Average', color: '#21b1f3' },
	{ key: 'maxhold', name: 'Max hold', color: '#f59e0b', width: 1 },
	{ key: 'background', name: 'Background', color: '#6b7280', width: 1, dash: 3 },
]

function status(c) {
	return CHECK_STATUS[c.status] || { label: c.status, tone: 'muted', icon: 'circle' }
}

function printReport() {
	printError.value = ''
	const w = window.open('', '_blank')
	if (!w) {
		printError.value = 'The report window was blocked — allow pop-ups for this site.'
		return
	}
	w.document.open()
	w.document.write(reportHtml(props.result))
	w.document.close()
	w.focus()
	setTimeout(() => w.print(), 300)
}

function downloadJson() {
	const eq = props.result.equipment || {}
	const name = `rf-test-${safeFilename(eq.name || 'equipment')}-${safeFilename(eq.serial || '')}-${stampFragment(props.result.started_at)}.json`
	downloadText(name, 'application/json', JSON.stringify(props.result, null, 2))
}
</script>

<template>
	<div class="rf-result">
		<div class="verdict" :class="pass ? 'ok' : 'bad'">
			<icon list="fas" :name="pass ? 'circle-check' : 'circle-xmark'" size="xl" />
			<div>
				<strong>{{ pass ? 'PASS' : 'FAIL' }}</strong>
				<span v-if="result.attention" class="attention">· some checks need attention</span>
				<p>{{ result.summary }}</p>
			</div>
		</div>

		<div class="tiles">
			<div v-for="t in tiles" :key="t.label" class="tile">
				<span>{{ t.label }}</span>
				<strong>{{ t.value }}</strong>
			</div>
		</div>

		<table class="checks">
			<tbody>
				<tr v-for="c in result.checks" :key="c.key">
					<td class="st" :class="status(c).tone">
						<icon list="fas" :name="status(c).icon" /> {{ status(c).label }}
					</td>
					<td class="label">{{ c.label }}</td>
					<td class="detail">{{ c.detail }}</td>
				</tr>
			</tbody>
		</table>

		<ul v-if="result.notes?.length" class="notes">
			<li v-for="(n, i) in result.notes" :key="i"><icon list="fas" name="circle-info" /> {{ n }}</li>
		</ul>

		<div v-if="showChart && result.spectrum" class="chart">
			<RfTestChart
				:trace="result.spectrum"
				:series="CHART_SERIES"
				:center-mhz="p.frequency_mhz"
				:tolerance-hz="toleranceHz(p)"
				:channel-bw-khz="p.channel_bw_khz"
				:measured-mhz="m.frequency_mhz ?? null"
				:band-low-mhz="hopping ? p.band_low_mhz : null"
				:band-high-mhz="hopping ? p.band_high_mhz : null"
			/>
		</div>

		<div class="actions">
			<button class="isr-btn" @click="printReport"><icon list="fas" name="print" /> Print report</button>
			<button class="isr-btn" @click="downloadJson"><icon list="fas" name="download" /> JSON</button>
			<button class="isr-btn" @click="emit('rerun', result)"><icon list="fas" name="rotate-right" /> Test again</button>
			<span v-if="printError" class="err">{{ printError }}</span>
		</div>
	</div>
</template>

<style scoped>
.rf-result {
	display: flex;
	flex-direction: column;
	gap: 0.6rem;
}

.verdict {
	display: flex;
	align-items: flex-start;
	gap: 0.75rem;
	padding: 0.6rem 0.8rem;
	border: 1px solid currentColor;
	border-radius: 6px;
}
.verdict.ok { color: var(--color-success); background: rgba(34, 197, 94, 0.08); }
.verdict.bad { color: var(--color-error); background: rgba(239, 68, 68, 0.08); }
.verdict strong { font-size: 1.3rem; letter-spacing: 1px; }
.verdict p { margin: 0.15rem 0 0; color: var(--color-text-secondary); }
.attention { color: var(--color-warning); font-weight: 600; margin-left: 0.4rem; }

.tiles {
	display: grid;
	grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
	gap: 0.5rem;
}
.tile {
	display: flex;
	flex-direction: column;
	gap: 0.15rem;
	padding: 0.45rem 0.6rem;
	border: 1px solid #383838;
	border-radius: 6px;
	background: rgba(255, 255, 255, 0.02);
}
.tile span { font-size: 0.8rem; color: var(--color-text-muted); text-transform: uppercase; letter-spacing: 0.4px; }
.tile strong { font-size: 1rem; color: var(--color-text-primary); font-variant-numeric: tabular-nums; }

.checks {
	width: 100%;
	border-collapse: collapse;
	font-size: 0.9rem;
}
.checks td {
	padding: 0.35rem 0.5rem;
	border-bottom: 1px solid rgba(133, 133, 133, 0.1);
	vertical-align: top;
	color: var(--color-text-secondary);
}
.checks .st { white-space: nowrap; font-weight: 600; width: 1%; }
.checks .label { white-space: nowrap; color: var(--color-text-primary); width: 1%; }
.ok { color: var(--color-success); }
.bad { color: var(--color-error); }
.warn { color: var(--color-warning); }
.muted { color: var(--color-text-muted); }

.notes {
	list-style: none;
	margin: 0;
	padding: 0;
	font-size: 0.85rem;
	color: var(--color-text-muted);
}

.chart {
	height: 240px;
}

.actions {
	display: flex;
	flex-wrap: wrap;
	gap: 0.4rem;
	align-items: center;
}
.err { color: var(--color-error); font-size: 0.85rem; }

.isr-btn {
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
.isr-btn:hover:not(:disabled) { border-color: var(--color-accent); }
</style>
