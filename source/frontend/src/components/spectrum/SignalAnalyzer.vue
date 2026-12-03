<script setup>
// Signal analyzer view of the Waterfall page: the 7881SA's DVB-S/S2/S2X/DSS
// demodulator, run by spectrum_monitor.py while this panel keeps the request
// alive. Shows a settings form, constellation and readings. No props or events.
// Uses demodStore (start, stop, polling, results). The draft and view options
// are saved in localStorage (rfdemo.demod.draft, rfdemo.demod.view).
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import ConstellationView from '@/components/spectrum/ConstellationView.vue'
import { useDemodStore } from '@/stores/demodStore'
import { constellationOrder, formatFreqError, modcodsFor, sameSettings, signalQuality } from '@/utils/constellation'
import { analyseConstellation, detectModulation, diagnose, ebN0, idealConstellation, parseModcod, requiredEsN0 } from '@/utils/constellationAnalysis'

const demod = useDemodStore()
const plot = ref(null)

const DRAFT_KEY = 'rfdemo.demod.draft'
const VIEW_KEY = 'rfdemo.demod.view'

function loadView() {
	try {
		return { persistence: 2, pointSize: 1.6, showIdeal: true, ...JSON.parse(localStorage.getItem(VIEW_KEY) || '{}') }
	} catch {
		return { persistence: 2, pointSize: 1.6, showIdeal: true }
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

// ------------------------------------------------------ constellation analysis

const modcod = computed(() => demod.request?.settings?.modcod || demod.resultSettings?.modcod || demod.draft?.modcod)
const mc = computed(() => parseModcod(modcod.value))
const ideal = computed(() => (mc.value ? idealConstellation(mc.value.order, mc.value.rateText) : null))
const lastIq = computed(() => demod.batches[demod.batches.length - 1]?.iq || null)
const ana = computed(() => (lastIq.value && ideal.value ? analyseConstellation(lastIq.value, ideal.value) : null))
const detected = computed(() => (lastIq.value ? detectModulation(lastIq.value) : null))
const reqEsN0 = computed(() => requiredEsN0(modcod.value))
const margin = computed(() => (ana.value?.resolved && reqEsN0.value != null ? ana.value.mer_db - reqEsN0.value : null))
const ebn0 = computed(() => (ana.value?.resolved ? ebN0(ana.value.mer_db, modcod.value) : null))
const findings = computed(() => diagnose(ana.value, { configuredOrder: mc.value?.order, detected: detected.value, marginDb: margin.value }))
const merTrend = computed(() => (ideal.value ? demod.batches.map((b) => analyseConstellation(b.iq, ideal.value)?.mer_db).filter((v) => v != null) : []))
const idealOverlay = computed(() => (view.value.showIdeal && ana.value?.resolved ? ana.value.ideal_raw : null))
const minMer = computed(() => ({ 4: 7, 8: 11, 16: 13, 32: 16 })[ana.value?.order] ?? 7)
const f = (v, d = 1) => (v == null || !Number.isFinite(v) ? '—' : v.toFixed(d))
const sgn = (v, d = 1) => (v == null || !Number.isFinite(v) ? '—' : `${v >= 0 ? '+' : '−'}${Math.abs(v).toFixed(d)}`)
function tone(v, warn, bad) { return v == null ? '' : Math.abs(v) >= bad ? 'bad' : Math.abs(v) >= warn ? 'warn' : 'ok' }
const merSpark = computed(() => {
	const pts = merTrend.value
	if (pts.length < 2) return null
	const lo = Math.min(...pts)
	const hi = Math.max(...pts)
	const span = Math.max(0.5, hi - lo)
	const W = 160
	const H = 40
	return { d: pts.map((v, i) => `${(i / (pts.length - 1)) * W},${H - 4 - ((v - lo) / span) * (H - 8)}`).join(' '), lo, hi, W, H }
})
function ringName(k, n) { return k === 0 ? 'Inner' : k === n - 1 ? 'Outer' : 'Middle' }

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
				<label class="inline check"><input v-model="view.showIdeal" type="checkbox" /> Ideal Points</label>
				<button class="isr-btn sm" :disabled="!demod.batches.length" @click="demod.clearPoints()"><icon list="fas" name="eraser" /> Clear</button>
				<button class="isr-btn sm" :disabled="!demod.batches.length" @click="saveImage"><icon list="fas" name="image" /> Save image</button>
			</div>
			<div class="plot-area">
				<ConstellationView ref="plot" :batches="demod.batches" :persistence="view.persistence" :point-size="view.pointSize" :ideal="idealOverlay" />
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

		<section class="analysis">
			<h3>Constellation Analysis
				<small v-if="ana">{{ ana.symbols.toLocaleString() }} Symbols · Fitted to {{ ana.label }}{{ mc && mc.rateText ? ' ' + mc.rateText : '' }} · Residual Rotation {{ sgn(ana.residual_rotation_deg) }}°</small>
			</h3>
			<p v-if="!ana" class="hint">{{ !ideal ? 'Choose a modulation / coding to analyse against.' : 'Start the signal analyzer: the analysis runs on each result.' }}</p>
			<template v-else>
				<div class="tiles">
					<div class="tile" :class="ana.resolved ? 'ok' : 'bad'"><small>MER</small><b>{{ f(ana.mer_db) }}</b><span>dB</span></div>
					<div class="tile"><small>EVM RMS / Peak</small><b>{{ f(ana.evm_rms_pct) }}</b><span>% / {{ f(ana.evm_peak_pct, 0) }}%</span></div>
					<div class="tile" :class="margin == null ? '' : margin < 0 ? 'bad' : margin < 2 ? 'warn' : 'ok'"><small>Link Margin</small><b>{{ sgn(margin) }}</b><span>dB<template v-if="reqEsN0 != null"> (QEF {{ f(reqEsN0, 2) }} dB)</template></span></div>
					<div class="tile"><small>Eb/N0 (From MER)</small><b>{{ f(ebn0) }}</b><span>dB</span></div>
					<div class="tile" :class="detected && mc && detected.resolved && detected.order !== mc.order ? 'warn' : ''"><small>Detected Modulation</small><b>{{ detected && detected.resolved ? detected.label : '—' }}</b><span v-if="detected && detected.resolved && mc">{{ detected.order === mc.order ? 'Matches Settings' : 'Settings Differ' }}</span></div>
					<div class="tile"><small>Unit SNR / MER</small><b>{{ f(latest?.snr_db) }}</b><span>/ {{ f(ana.mer_db) }} dB</span></div>
					<div class="tile"><small>Phase Error RMS</small><b>{{ f(ana.phase_err_rms_deg, 2) }}</b><span>°</span></div>
					<div class="tile"><small>Amplitude Error RMS</small><b>{{ f(ana.amp_err_rms_pct) }}</b><span>%</span></div>
					<div class="tile" :class="tone(ana.tangential_vs_radial_db, 3, 6)"><small>Tangential vs Radial</small><b>{{ sgn(ana.tangential_vs_radial_db) }}</b><span>dB</span></div>
					<div class="tile" :class="tone(ana.iq_gain_imbalance_db, 0.5, 1)"><small>I/Q Gain Imbalance</small><b>{{ sgn(ana.iq_gain_imbalance_db, 2) }}</b><span>dB</span></div>
					<div class="tile" :class="tone(ana.quadrature_error_deg, 2, 5)"><small>Quadrature Error</small><b>{{ sgn(ana.quadrature_error_deg, 2) }}</b><span>°</span></div>
					<div class="tile" :class="ana.origin_offset_dbc > -25 ? 'warn' : ''"><small>Origin Offset</small><b>{{ ana.origin_offset_dbc <= -59.9 ? '< −60' : f(ana.origin_offset_dbc) }}</b><span>dBc</span></div>
				</div>
				<div class="lower">
					<ul class="findings">
						<li v-for="(x, k) in findings" :key="k" :class="x.tone">
							<icon list="fas" :name="x.tone === 'ok' ? 'circle-check' : x.tone === 'bad' ? 'circle-xmark' : 'triangle-exclamation'" /> {{ x.text }}
						</li>
					</ul>
					<table v-if="ana.rings.length > 1" class="rings">
						<thead><tr><th>Ring</th><th>Points</th><th>Symbols</th><th>Radius Ratio</th><th>Ideal</th><th>Error</th><th>Phase vs Inner</th><th>MER</th></tr></thead>
						<tbody>
							<tr v-for="(r, k) in ana.rings" :key="k">
								<td>{{ ringName(k, ana.rings.length) }}</td>
								<td>{{ r.count }}</td>
								<td>{{ r.symbols }}</td>
								<td>{{ f(r.ratio, 3) }}</td>
								<td>{{ f(r.ideal_ratio, 3) }}</td>
								<td :class="k ? tone(r.ratio_error_pct, 2, 4) : ''">{{ k === 0 ? '—' : sgn(r.ratio_error_pct) + '%' }}</td>
								<td :class="k ? tone(r.phase_vs_inner_deg, 2, 4) : ''">{{ k === 0 ? '—' : sgn(r.phase_vs_inner_deg) + '°' }}</td>
								<td>{{ f(r.mer_db) }} dB</td>
							</tr>
						</tbody>
					</table>
					<div v-if="merSpark" class="spark mer">
						<div class="spark-head"><span>MER, Last {{ merTrend.length }} Results</span><span>{{ merSpark.lo.toFixed(1) }}–{{ merSpark.hi.toFixed(1) }} dB</span></div>
						<svg :viewBox="'0 0 ' + merSpark.W + ' ' + merSpark.H" preserveAspectRatio="none">
							<polyline :points="merSpark.d" fill="none" stroke="#34d399" stroke-width="1.5" vector-effect="non-scaling-stroke" />
						</svg>
					</div>
				</div>
				<p class="hint">
					MER and EVM follow ETSI TR 101 290, measured against the ideal {{ ana.label }} points after fitting scale and rotation (red crosses on the plot).
					Link margin is MER minus the Es/N0 the MODCOD needs for quasi-error-free reception (EN 302 307 / EN 300 421, AWGN). Because MER includes every
					impairment, this is the margin left before errors start. Tangential vs radial compares error along the circle (phase noise) with error toward the
					centre (amplitude noise). At low SNR symbols snap to the wrong point and MER reads high, so below {{ minMer }} dB the clusters count as not resolved.
				</p>
			</template>
		</section>
	</div>
</template>

<style scoped>
.sa {
	flex: 1;
	min-height: 360px;
	display: grid;
	grid-template-columns: minmax(220px, 260px) minmax(0, 1fr) minmax(220px, 270px);
	grid-template-rows: minmax(420px, 1fr) auto;
	gap: 0.75rem;
	overflow-y: auto;
}
.analysis { grid-column: 1 / -1; }
.analysis h3 small { text-transform: none; letter-spacing: 0; font-weight: 400; margin-left: 0.5rem; }
.tiles { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 0.5rem; }
.tile { border: 2px solid #383838; padding: 0.4rem 0.6rem; background: rgba(255, 255, 255, 0.02); }
.tile small { display: block; font-size: 0.7rem; color: var(--color-text-muted); text-transform: uppercase; letter-spacing: 0.4px; }
.tile b { font-size: 1.2rem; color: var(--color-text-primary); font-variant-numeric: tabular-nums; font-weight: 600; }
.tile span { font-size: 0.78rem; color: var(--color-text-muted); margin-left: 0.25rem; }
.tile.ok b { color: #34d399; }
.tile.warn b { color: #fbbf24; }
.tile.bad b { color: #f87171; }
.lower { display: flex; flex-wrap: wrap; gap: 1rem; margin-top: 0.7rem; align-items: flex-start; }
.findings { list-style: none; margin: 0; padding: 0; flex: 1 1 360px; display: flex; flex-direction: column; gap: 0.3rem; font-size: 0.86rem; }
.findings li.ok { color: #81c784; }
.findings li.warn { color: #fbbf24; }
.findings li.bad { color: #f87171; }
.rings { border-collapse: collapse; font-size: 0.82rem; flex: 0 1 auto; }
.rings th { text-align: left; color: var(--color-text-muted); font-weight: 600; font-size: 0.72rem; text-transform: uppercase; padding: 0.2rem 0.5rem; border-bottom: 1px solid #383838; }
.rings td { padding: 0.2rem 0.5rem; color: var(--color-text-secondary); font-variant-numeric: tabular-nums; }
.spark.mer { flex: 0 0 180px; margin-top: 0; }
.check input { margin: 0; }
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
