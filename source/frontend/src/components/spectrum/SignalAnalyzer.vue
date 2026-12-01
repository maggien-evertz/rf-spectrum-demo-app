<script setup>
// Signal analyzer view of the waterfall page: the 7881SA's DVB-S/S2/S2X/DSS
// demodulator, run by spectrum_monitor.py while this panel keeps the request
// alive. Settings form · constellation · readings.
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import ConstellationView from '@/components/spectrum/ConstellationView.vue'
import { useDemodStore } from '@/stores/demodStore'
import { constellationOrder, formatFreqError, modcodsFor, sameSettings, signalQuality } from '@/utils/constellation'

const demod = useDemodStore()
const plot = ref(null)

const DRAFT_KEY = 'rfdemo.demod.draft'
const VIEW_KEY = 'rfdemo.demod.view'

function loadView() {
	try {
		return { persistence: 2, pointSize: 1.6, ...JSON.parse(localStorage.getItem(VIEW_KEY) || '{}') }
	} catch {
		return { persistence: 2, pointSize: 1.6 }
	}
}
const view = ref(loadView())
watch(view, (v) => {
	try { localStorage.setItem(VIEW_KEY, JSON.stringify(v)) } catch { /* private window */ }
}, { deep: true })

onMounted(() => {
	if (!demod.draft) {
		try {
			const saved = JSON.parse(localStorage.getItem(DRAFT_KEY) || 'null')
			if (saved) demod.prefill(saved)
		} catch { /* nothing saved */ }
	}
	demod.startPolling()
})
onBeforeUnmount(() => demod.stopPolling())

// ------------------------------------------------------------------- form

const caps = computed(() => demod.capabilities)
const standards = computed(() => caps.value?.modulation_standards || [])
const codings = computed(() => modcodsFor(demod.draft?.modulation_standard, caps.value?.modulation_codings || []))
const isS2 = computed(() => String(demod.draft?.modulation_standard || '').startsWith('DVB-S2'))

function onStandard() {
	const list = codings.value
	if (demod.draft && !list.includes(demod.draft.modcod)) demod.draft.modcod = list[0] || ''
}

const running = computed(() => !!demod.request)
const dirty = computed(() => running.value && !sameSettings(demod.draft, demod.request.settings))
const busy = ref(false)
const msg = ref('')
const msgTone = ref('ok')

async function start() {
	busy.value = true
	msg.value = ''
	try {
		const req = await demod.start({ ...demod.draft })
		demod.prefill(req.settings)
		try { localStorage.setItem(DRAFT_KEY, JSON.stringify(req.settings)) } catch { /* private window */ }
		msg.value = 'Analyzing — the first result takes about 5 s.'
		msgTone.value = 'ok'
	} catch (e) {
		msg.value = e.message
		msgTone.value = 'bad'
	} finally {
		busy.value = false
	}
}

async function stop() {
	busy.value = true
	try {
		await demod.stop()
		msg.value = 'Signal analyzer stopped; the analyzer is back to full-speed sweeps.'
		msgTone.value = 'ok'
	} catch (e) {
		msg.value = e.message
		msgTone.value = 'bad'
	} finally {
		busy.value = false
	}
}

// --------------------------------------------------------------- readings

const now = ref(Date.now())
let clock = null
onMounted(() => { clock = setInterval(() => { now.value = Date.now() }, 1000) })
onBeforeUnmount(() => clearInterval(clock))

const latest = computed(() => demod.latest)
const quality = computed(() => signalQuality(latest.value, demod.series))
const age = computed(() => (latest.value?.t ? Math.max(0, Math.round(now.value / 1000 - latest.value.t)) : null))
const shownPoints = computed(() => demod.batches.slice(-view.value.persistence).reduce((n, b) => n + b.iq.length / 2, 0))
const order = computed(() => constellationOrder(demod.request?.settings?.modcod))

const status = computed(() => {
	if (!demod.available) return { tone: 'bad', text: 'This analyzer reports no demodulator — the signal analyzer needs its licence on the unit.' }
	if (demod.equipmentTest?.active) return { tone: 'warn', text: 'Paused: an equipment test is using the analyzer.' }
	if (demod.error && running.value) return { tone: 'bad', text: demod.error }
	if (!running.value) return { tone: 'muted', text: demod.batches.length ? 'Stopped — showing the last results.' : 'Stopped. Set the carrier and press Start.' }
	if (!latest.value) return { tone: 'muted', text: 'Analyzing… the first result takes about 5 s.' }
	const by = demod.request.requested_by ? ` · set by ${demod.request.requested_by}` : ''
	return { tone: 'ok', text: `Running${by}` }
})

// SNR history sparkline
const spark = computed(() => {
	const pts = demod.series.map((m) => m.snr_db).filter((v) => v != null)
	if (pts.length < 2) return null
	const lo = Math.min(...pts)
	const hi = Math.max(...pts)
	const span = Math.max(1, hi - lo)
	const W = 240
	const H = 48
	const d = pts.map((v, i) => `${(i / (pts.length - 1)) * W},${H - 4 - ((v - lo) / span) * (H - 8)}`).join(' ')
	return { d, lo, hi, W, H }
})

function saveImage() {
	const c = plot.value?.snapshot()
	if (!c) return
	c.toBlob((blob) => {
		if (!blob) return
		const url = URL.createObjectURL(blob)
		const a = document.createElement('a')
		a.href = url
		a.download = `constellation-${new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19)}.png`
		document.body.appendChild(a)
		a.click()
		document.body.removeChild(a)
		setTimeout(() => URL.revokeObjectURL(url), 0)
	})
}
</script>

<template>
	<div class="sa">
		<section class="form">
			<h3>Carrier</h3>
			<template v-if="demod.draft">
				<label>Frequency (MHz)
					<input v-model.number="demod.draft.frequency_mhz" type="number" step="any" :min="caps?.min_mhz" :max="caps?.max_mhz" />
				</label>
				<label>Standard
					<select v-model="demod.draft.modulation_standard" @change="onStandard">
						<option v-for="s in standards" :key="s" :value="s">{{ s }}</option>
					</select>
				</label>
				<label>Modulation / coding
					<select v-model="demod.draft.modcod">
						<option v-for="m in codings" :key="m" :value="m">{{ m.replace(/^\S+ /, '') }}</option>
					</select>
				</label>
				<label>Symbol rate (Msym/s)
					<input v-model.number="demod.draft.symbol_rate_msps" type="number" step="any" min="1" :max="caps?.max_symbol_rate_msps" />
				</label>
				<label>Roll-off (%)
					<select v-model="demod.draft.roll_off">
						<option v-for="r in demod.rollOffs" :key="r" :value="r">{{ r }}</option>
					</select>
				</label>
				<label>Scrambling code
					<input v-model.number="demod.draft.scrambling_code" type="number" step="1" min="0" :max="caps?.max_scrambling_code" />
				</label>
				<template v-if="isS2">
					<label>Frame length
						<select v-model="demod.draft.frame_length">
							<option value="NORMAL">Normal</option>
							<option value="SHORT">Short</option>
						</select>
					</label>
					<label>Pilots
						<select v-model="demod.draft.pilots">
							<option value="DISABLE">Off</option>
							<option value="ENABLE">On</option>
						</select>
					</label>
				</template>
				<div class="actions">
					<button class="isr-btn" :disabled="busy || !demod.available" @click="start">
						<icon list="fas" :name="running ? 'rotate' : 'play'" /> {{ running ? (dirty ? 'Apply' : 'Restart') : 'Start' }}
					</button>
					<button class="isr-btn" :disabled="busy || !running" @click="stop"><icon list="fas" name="stop" /> Stop</button>
				</div>
				<p v-if="msg" class="msg" :class="msgTone">{{ msg }}</p>
				<p class="hint">
					DVB-S / S2 / S2X / DSS carriers only. Each analysis holds the analyzer about 5 s, so while this runs
					monitoring sweeps slow to about one per 5 s and focus sweeps pause. It stops by itself 30 s after
					you leave this view.
				</p>
			</template>
			<p v-else class="hint">Loading the analyzer's options…</p>
		</section>

		<section class="plot">
			<div class="plot-bar">
				<span class="status" :class="status.tone">{{ status.text }}</span>
				<span class="spacer"></span>
				<label class="inline">Show
					<select v-model.number="view.persistence">
						<option :value="1">Last result</option>
						<option :value="2">Last 2</option>
						<option :value="4">Last 4</option>
						<option :value="8">Last 8</option>
					</select>
				</label>
				<label class="inline">Dots
					<select v-model.number="view.pointSize">
						<option :value="1">Small</option>
						<option :value="1.6">Medium</option>
						<option :value="2.5">Large</option>
					</select>
				</label>
				<button class="isr-btn sm" :disabled="!demod.batches.length" @click="demod.clearPoints()"><icon list="fas" name="eraser" /> Clear</button>
				<button class="isr-btn sm" :disabled="!demod.batches.length" @click="saveImage"><icon list="fas" name="image" /> Save image</button>
			</div>
			<div class="plot-area">
				<ConstellationView ref="plot" :batches="demod.batches" :persistence="view.persistence" :point-size="view.pointSize" />
			</div>
		</section>

		<section class="readings">
			<h3>Readings</h3>
			<div class="quality" :class="quality.tone">{{ quality.text }}</div>
			<dl>
				<dt>SNR</dt><dd>{{ latest?.snr_db != null ? `${latest.snr_db.toFixed(1)} dB` : '—' }}</dd>
				<dt>Carrier offset</dt><dd>{{ formatFreqError(latest?.frequency_error_hz) }}</dd>
				<dt>Symbol-rate error</dt><dd>{{ formatFreqError(latest?.symbol_rate_error_hz) }}</dd>
				<template v-if="latest?.total_blocks != null"><dt>Blocks</dt><dd>{{ latest.total_blocks }}</dd></template>
				<template v-if="latest?.corrected_blocks != null"><dt>Corrected</dt><dd>{{ latest.corrected_blocks }}</dd></template>
				<template v-if="latest?.bad_blocks != null"><dt>Bad blocks</dt><dd>{{ latest.bad_blocks }}</dd></template>
				<template v-if="latest?.viterbi_errors != null"><dt>Viterbi errors</dt><dd>{{ latest.viterbi_errors }}</dd></template>
				<dt>Symbols shown</dt><dd>{{ shownPoints.toLocaleString() }}<template v-if="order"> · {{ order }}-point ideal</template></dd>
				<dt>Analysis time</dt><dd>{{ demod.analysisMs != null ? `${(demod.analysisMs / 1000).toFixed(1)} s` : '—' }}</dd>
				<dt>Last result</dt><dd>{{ age != null ? `${age} s ago` : '—' }}</dd>
			</dl>
			<div v-if="spark" class="spark">
				<div class="spark-head"><span>SNR history</span><span>{{ spark.lo.toFixed(1) }}–{{ spark.hi.toFixed(1) }} dB</span></div>
				<svg :viewBox="`0 0 ${spark.W} ${spark.H}`" preserveAspectRatio="none">
					<polyline :points="spark.d" fill="none" stroke="#21b1f3" stroke-width="1.5" vector-effect="non-scaling-stroke" />
				</svg>
			</div>
			<p class="hint">
				The unit reports "lock" even on plain noise (about 4–5 dB SNR). A real carrier shows tight dot clusters
				and a steady SNR well above that. The dashed ring is the average symbol amplitude.
			</p>
			<p v-if="demod.errored" class="msg bad">{{ demod.errorMessage }}</p>
		</section>
	</div>
</template>

<style scoped>
.sa {
	flex: 1;
	min-height: 360px;
	display: grid;
	grid-template-columns: minmax(220px, 260px) minmax(0, 1fr) minmax(220px, 270px);
	gap: 0.75rem;
}
@media (max-width: 1100px) {
	.sa { grid-template-columns: 1fr; }
	.plot-area { min-height: 360px; }
}
section {
	border: 2px solid #383838;
	background: linear-gradient(180deg, rgb(25, 25, 25) 0%, rgb(20, 20, 20) 100%);
	padding: 0.6rem 0.75rem;
	min-width: 0;
	min-height: 0;
}
h3 {
	margin: 0 0 0.5rem;
	font-size: 0.78rem;
	text-transform: uppercase;
	letter-spacing: 0.5px;
	color: var(--color-text-muted);
	font-weight: 600;
}
.form { display: flex; flex-direction: column; gap: 0.45rem; overflow: auto; }
.form label { display: flex; flex-direction: column; gap: 0.15rem; font-size: 0.82rem; color: var(--color-text-secondary); }
input, select {
	background: var(--color-bg-sunken);
	color: var(--color-text-primary);
	border: 1px solid var(--color-border);
	border-radius: 6px;
	padding: 0.25rem 0.45rem;
	font-size: 0.9rem;
}
.actions { display: flex; gap: 0.4rem; margin-top: 0.3rem; }
.hint { font-size: 0.78rem; color: var(--color-text-muted); margin: 0.3rem 0 0; line-height: 1.35; }
.msg { font-size: 0.83rem; margin: 0.2rem 0 0; }

.plot { display: flex; flex-direction: column; gap: 0.4rem; }
.plot-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 0.4rem 0.6rem; }
.plot-bar .spacer { flex: 1; }
.inline { display: inline-flex; align-items: center; gap: 0.3rem; font-size: 0.82rem; color: var(--color-text-secondary); }
.status { font-size: 0.86rem; }
.plot-area { flex: 1; min-height: 0; position: relative; }

.readings { overflow: auto; }
.quality { font-weight: 600; margin-bottom: 0.5rem; font-size: 0.92rem; }
dl { display: grid; grid-template-columns: auto 1fr; gap: 0.25rem 0.75rem; margin: 0; font-size: 0.88rem; }
dt { color: var(--color-text-muted); }
dd { margin: 0; color: var(--color-text-primary); font-variant-numeric: tabular-nums; text-align: right; }
.spark { margin-top: 0.7rem; }
.spark-head { display: flex; justify-content: space-between; font-size: 0.78rem; color: var(--color-text-muted); }
.spark svg { width: 100%; height: 48px; display: block; }

.ok { color: var(--color-success); }
.warn { color: var(--color-warning); }
.bad { color: var(--color-error); }
.muted { color: var(--color-text-muted); }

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
.isr-btn.sm { padding: 3px 10px; font-size: 0.84rem; }
.isr-btn:hover:not(:disabled) { border-color: var(--color-accent); }
.isr-btn:disabled { opacity: 0.45; cursor: not-allowed; }
</style>
