<script setup>
// The running (or last) test: what the operator must do now, the live
// readings and the spectrum the analyzer sees. Reads rfTestStore.test (polled
// by the store; cancel goes through the store). Emits 'rerun' and
// 'use-frequency' (MHz). Contains RfTestChart and RfTestResult.
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import RfTestChart from '@/components/rftest/RfTestChart.vue'
import RfTestResult from '@/components/rftest/RfTestResult.vue'
import { useRfTestStore } from '@/stores/rfTestStore'
import {
	LOCATE_PHASES, TEST_PHASES, formatFreqError, formatMHz, formatPower, isFiniteNumber, phaseIndex, secondsUntil,
} from '@/utils/rfTest'

const emit = defineEmits(['rerun', 'use-frequency'])
const store = useRfTestStore()
const now = ref(Date.now())
const cancelError = ref('')
let clock = null
onMounted(() => { clock = setInterval(() => { now.value = Date.now() }, 250) })
onBeforeUnmount(() => clearInterval(clock))

const t = computed(() => store.test)
const isLocate = computed(() => t.value?.mode === 'locate')
const phases = computed(() => {
	const list = isLocate.value ? LOCATE_PHASES : TEST_PHASES
	// The harmonics phase shows only when the test plans harmonics.
	return list.filter((p) => p.key !== 'harmonics' || t.value?.harmonics_planned?.length)
})
const current = computed(() => phaseIndex(phases.value, t.value?.phase))
const left = computed(() => secondsUntil(t.value?.phase_ends, now.value))

// The countdown is computed here (250 ms clock) so it ticks smoothly between polls.
const prompt = computed(() => {
	const p = t.value
	if (!p) return ''
	if (left.value == null) return p.prompt
	return p.prompt.replace(/\(\D*\d+ s( left)?\)/, (m) => m.replace(/\d+/, String(left.value)))
})

const TONE = {
	background: 'off', waiting: 'key', measuring: 'tx', harmonics: 'tx', refining: 'tx',
	done: 'done', cancelled: 'stop', error: 'stop',
}
const tone = computed(() => TONE[t.value?.phase] || 'done')

const harmonicN = computed(() => {
	const kind = t.value?.trace?.kind || ''
	return /^h\d+$/.test(kind) ? Number(kind.slice(1)) : 1
})

const center = computed(() => {
	if (isLocate.value) return null
	const f = t.value?.target?.frequency_mhz
	return isFiniteNumber(f) ? f * harmonicN.value : null
})

const LIVE_SERIES = [
	{ key: 'current', name: 'Live sweep', color: '#21b1f3' },
	{ key: 'maxhold', name: 'Max hold', color: '#f59e0b', width: 1 },
	{ key: 'threshold', name: 'Detection threshold', color: '#6b7280', width: 1, dash: 4 },
]

const stats = computed(() => t.value?.stats)
const readouts = computed(() => {
	const s = stats.value
	if (!s) return []
	if (s.hopping) {
		return [
			{ label: 'Current hop', value: formatMHz(s.frequency_mhz, 3) },
			{ label: 'Hops seen', value: `${s.band_edge_low_mhz.toFixed(3)}–${s.band_edge_high_mhz.toFixed(3)} MHz`, tone: s.in_tolerance ? 'ok' : 'bad' },
			{ label: 'Channels', value: s.channels_seen },
			{ label: 'Output power', value: formatPower(s.power_dbm) },
			{ label: 'Hop width', value: isFiniteNumber(s.obw_khz) ? `${s.obw_khz.toFixed(0)} kHz` : '—' },
		]
	}
	return [
		{ label: 'Frequency', value: formatMHz(s.frequency_mhz, 6) },
		{ label: 'Error', value: formatFreqError(s.freq_error_hz, s.freq_error_ppm), tone: s.in_tolerance ? 'ok' : 'bad' },
		{ label: 'Output power', value: formatPower(s.power_dbm) },
		{ label: 'Occupied BW', value: isFiniteNumber(s.obw_khz) ? `${s.obw_khz.toFixed(2)} kHz` : '—' },
		{ label: 'Carrier present', value: isFiniteNumber(s.presence_pct) ? `${s.presence_pct.toFixed(0)} %` : '—' },
	]
})

const chartTitle = computed(() => {
	const kind = t.value?.trace?.kind
	if (!kind) return ''
	if (kind === 'wide') return 'Wide sweep'
	if (kind === 'refine') return 'Zoomed in on the new signal'
	if (harmonicN.value > 1) return `${harmonicN.value}× harmonic (${formatMHz(center.value, 4)})`
	return t.value.phase === 'background' ? 'Background (transmitter off)' : 'Test channel'
})

async function cancel() {
	cancelError.value = ''
	try {
		await store.cancel()
	} catch (e) {
		cancelError.value = e.message
	}
}
</script>

<template>
	<div class="live">
		<div v-if="!t" class="intro">
			<icon list="fas" name="tower-broadcast" size="2x" />
			<h3>How a test runs</h3>
			<ol>
				<li>Connect the transmitter through a suitable <b>attenuator</b> (or use an antenna at a distance).</li>
				<li>Enter the assigned frequency and limits, or pick a preset, then <b>Start test</b>.</li>
				<li>Keep the transmitter <b>off</b> while the background is captured.</li>
				<li><b>Key up</b> when prompted and hold until the test says Done.</li>
			</ol>
			<p>Don't know the frequency? Use <b>Locate</b> to find it first.</p>
		</div>

		<template v-else>
			<ol class="stepper">
				<li v-for="(p, i) in phases" :key="p.key"
					:class="{ done: current > i || t.phase === 'done', now: current === i && t.phase !== 'done' }">
					<span class="dot">{{ current > i || t.phase === 'done' ? '✓' : i + 1 }}</span>
					<span class="lbl">{{ p.label }}</span>
				</li>
			</ol>

			<div class="prompt" :class="tone">
				<icon list="fas" :name="tone === 'key' || tone === 'tx' ? 'tower-broadcast' : tone === 'off' ? 'power-off' : tone === 'stop' ? 'hand' : 'flag-checkered'" />
				<div>
					<strong>{{ prompt }}</strong>
					<small>
						{{ isLocate ? `Locate ${t.params.low_mhz}–${t.params.high_mhz} MHz` : `${t.target.signal_type === 'hopping' ? `hopping ${t.target.band_low_mhz}–${t.target.band_high_mhz} MHz` : formatMHz(t.target.frequency_mhz)} · ${t.equipment?.name || 'equipment'}${t.equipment?.serial ? ` #${t.equipment.serial}` : ''}` }}
						· {{ t.sweeps }} sweeps · started by {{ t.requested_by || '—' }}
					</small>
				</div>
				<button v-if="store.running" class="isr-btn" @click="cancel"><icon list="fas" name="stop" /> Cancel</button>
			</div>
			<p v-if="t.error" class="error"><icon list="fas" name="circle-exclamation" /> {{ t.error }}</p>
			<p v-if="cancelError" class="error">{{ cancelError }}</p>

			<div v-if="readouts.length && t.phase !== 'done'" class="readouts">
				<div v-for="r in readouts" :key="r.label" class="tile" :class="r.tone">
					<span>{{ r.label }}</span><strong>{{ r.value }}</strong>
				</div>
			</div>

			<div v-if="isLocate && t.candidate && t.phase !== 'done'" class="found pending">
				New signal near {{ formatMHz(t.candidate.frequency_mhz, 3) }} ({{ t.candidate.level_dbm }} dBm) — confirming…
			</div>
			<div v-if="isLocate && t.result" class="found" :class="t.result.found ? 'ok' : 'bad'">
				<template v-if="t.result.found">
					<div>
						<strong>{{ formatMHz(t.result.frequency_mhz, 6) }}</strong>
						<span>{{ t.result.level_dbm }} dBm at the analyzer{{ t.result.obw_khz ? ` · ~${t.result.obw_khz} kHz wide` : '' }}</span>
						<small>{{ t.result.message }}</small>
					</div>
					<button class="isr-btn btn-primary" @click="emit('use-frequency', t.result.frequency_mhz)">
						Use this frequency
					</button>
				</template>
				<span v-else>{{ t.result.message }}</span>
			</div>

			<div class="chart-wrap">
				<span v-if="chartTitle" class="chart-title">{{ chartTitle }}</span>
				<RfTestChart
					:trace="t.trace"
					:series="LIVE_SERIES"
					:center-mhz="center"
					:tolerance-hz="harmonicN === 1 && t.target?.signal_type !== 'hopping' ? t.target?.tolerance_hz : null"
					:channel-bw-khz="isLocate ? null : t.target?.channel_bw_khz * harmonicN"
					:measured-mhz="harmonicN === 1 && stats && !stats.hopping ? stats.frequency_mhz : null"
					:band-low-mhz="harmonicN === 1 && t.target?.signal_type === 'hopping' ? t.target.band_low_mhz : null"
					:band-high-mhz="harmonicN === 1 && t.target?.signal_type === 'hopping' ? t.target.band_high_mhz : null"
					empty-text="Waiting for the first sweep…"
				/>
			</div>

			<RfTestResult v-if="t.mode === 'test' && t.result" :result="t.result" :show-chart="false" @rerun="emit('rerun', $event)" />
		</template>
	</div>
</template>

<style scoped>
.live {
	display: flex;
	flex-direction: column;
	gap: 0.6rem;
	padding: 0.75rem;
	min-height: 0;
}

.intro {
	color: var(--color-text-muted);
	display: flex;
	flex-direction: column;
	align-items: center;
	text-align: center;
	padding: 1.5rem 1rem;
	gap: 0.5rem;
}
.intro h3 { margin: 0; color: var(--color-text-primary); font-size: 1.05rem; }
.intro ol { text-align: left; margin: 0; padding-left: 1.2rem; line-height: 1.7; color: var(--color-text-secondary); }
.intro p { margin: 0; }

.stepper {
	list-style: none;
	display: flex;
	margin: 0;
	padding: 0;
	gap: 0.25rem;
}
.stepper li {
	flex: 1;
	display: flex;
	align-items: center;
	gap: 0.4rem;
	padding: 0.35rem 0.5rem;
	border-bottom: 3px solid #383838;
	color: var(--color-text-muted);
	font-size: 0.85rem;
}
.stepper .dot {
	width: 1.4rem;
	height: 1.4rem;
	border-radius: 50%;
	display: inline-flex;
	align-items: center;
	justify-content: center;
	border: 1px solid currentColor;
	font-size: 0.75rem;
	flex: none;
}
.stepper li.done { color: var(--color-success); border-color: var(--color-success); }
.stepper li.now { color: var(--color-accent); border-color: var(--color-accent); font-weight: 600; }

.prompt {
	display: flex;
	align-items: center;
	gap: 0.8rem;
	padding: 0.7rem 0.9rem;
	border-radius: 6px;
	border: 1px solid currentColor;
	font-size: 1.1rem;
}
.prompt > div { flex: 1; display: flex; flex-direction: column; gap: 0.15rem; }
.prompt small { font-size: 0.8rem; color: var(--color-text-muted); }
.prompt strong { color: var(--color-text-primary); }
.prompt.off { color: var(--color-warning); background: rgba(245, 158, 11, 0.08); }
.prompt.key { color: var(--color-accent); background: rgba(33, 177, 243, 0.1); animation: pulse 1.2s ease-in-out infinite; }
.prompt.tx { color: var(--color-success); background: rgba(34, 197, 94, 0.08); }
.prompt.done { color: var(--color-text-muted); }
.prompt.stop { color: var(--color-error); background: rgba(239, 68, 68, 0.08); }
@keyframes pulse { 50% { background: rgba(33, 177, 243, 0.22); } }

.error { margin: 0; color: var(--color-error); }

.readouts {
	display: grid;
	grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
	gap: 0.45rem;
}
.tile {
	display: flex;
	flex-direction: column;
	padding: 0.4rem 0.6rem;
	border: 1px solid #383838;
	border-radius: 6px;
}
.tile span { font-size: 0.78rem; color: var(--color-text-muted); text-transform: uppercase; letter-spacing: 0.4px; }
.tile strong { font-variant-numeric: tabular-nums; color: var(--color-text-primary); }
.tile.ok strong { color: var(--color-success); }
.tile.bad strong { color: var(--color-error); }

.found {
	display: flex;
	align-items: center;
	gap: 0.8rem;
	padding: 0.6rem 0.8rem;
	border: 1px solid currentColor;
	border-radius: 6px;
}
.found > div { flex: 1; display: flex; flex-direction: column; }
.found strong { font-size: 1.2rem; color: var(--color-text-primary); }
.found span, .found small { color: var(--color-text-secondary); }
.found.ok { color: var(--color-success); }
.found.bad { color: var(--color-warning); }
.found.pending { color: var(--color-accent); }

.chart-wrap {
	position: relative;
	height: 300px;
	flex: none;
}
.chart-title {
	position: absolute;
	right: 0.5rem;
	top: 0;
	font-size: 0.8rem;
	color: var(--color-text-muted);
	z-index: 1;
}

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
	font-size: 0.9rem;
}
.isr-btn:hover:not(:disabled) { border-color: var(--color-accent); }
.isr-btn.btn-primary { border-color: transparent; background: var(--color-action); }
.isr-btn.btn-primary:hover { background: var(--color-action-hover); }
</style>
