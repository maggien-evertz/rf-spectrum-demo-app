<script setup>
// Blind scan tab of the Analysis Tools page (server side: app/blindscan_core.py).
// The unit's carrier extraction (ACE) runs over the band in 200 MHz spans, then
// the demodulator runs on every carrier found. Symbol rate is estimated from
// the carrier width and refined from the unit's error estimate. Symbols kept
// per locked carrier are analysed here (modulation, MER, best DVB-S2 MODCOD).
// Emits 'measure' {lo, hi}. Uses analysisStore (blind scan start/stop/poll,
// carriers), demodStore and prefsStore. The form is saved in localStorage.
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import TracePlot from './TracePlot.vue'
import MiniConstellation from './MiniConstellation.vue'
import ConstellationView from '@/components/spectrum/ConstellationView.vue'
import { useAnalysisStore } from '@/stores/analysisStore'
import { useDemodStore } from '@/stores/demodStore'
import { usePrefsStore } from '@/stores/prefsStore'
import { formatDuration } from '@/utils/recording'
import { formatFreqError } from '@/utils/constellation'
import { analyseConstellation, detectModulation, idealConstellation, requiredEsN0 } from '@/utils/constellationAnalysis'

const emit = defineEmits(['measure'])
const api = useAnalysisStore()
const demod = useDemodStore()
const prefs = usePrefsStore()
const router = useRouter()

// ----------------------------------------------------------------- form
const PRESETS = [
	{ id: 'lband', label: 'L-Band IF (950–2150 MHz)', lo: 950, hi: 2150 },
	{ id: 'lband-ext', label: 'Extended L-Band (950–2450 MHz)', lo: 950, hi: 2450 },
	{ id: 'cband', label: 'C-Band Downlink (3400–4200 MHz)', lo: 3400, hi: 4200 },
	{ id: 'custom', label: 'Custom', lo: null, hi: null },
]
const FKEY = 'rfdemo.analysis.blindscan'
const form = ref({ preset: 'lband', lo: 950, hi: 2150, excursion: 10, minSr: 1, s2: true, s1: true, refine: true, averages: 3 })
try { Object.assign(form.value, JSON.parse(localStorage.getItem(FKEY) || '{}')) } catch { /* defaults */ }
watch(form, (v) => { try { localStorage.setItem(FKEY, JSON.stringify(v)) } catch { /* not remembered */ } }, { deep: true })
function pickPreset() {
	const p = PRESETS.find((x) => x.id === form.value.preset)
	if (p?.lo != null) { form.value.lo = p.lo; form.value.hi = p.hi }
}
const spans = computed(() => {
	const w = Math.abs(Number(form.value.hi) - Number(form.value.lo))
	return w <= 200 ? 1 : Math.ceil((w - 200) / 130) + 1
})

// ---------------------------------------------------------------- state
const doc = ref(null)
const error = ref('')
const busy = ref(false)
let timer = null
const st = computed(() => doc.value?.state || {})
const running = computed(() => ['finding', 'demodulating'].includes(st.value.status))
async function load() {
	try { doc.value = await api.getBlindScan(); error.value = '' } catch (e) { error.value = e.message }
	clearTimeout(timer)
	timer = setTimeout(load, running.value ? 1500 : 8000)
}
onMounted(load)
onBeforeUnmount(() => clearTimeout(timer))

async function start() {
	busy.value = true
	error.value = ''
	const f = form.value
	try {
		await api.startBlindScan({
			low_mhz: Number(f.lo), high_mhz: Number(f.hi), peak_excursion_db: Number(f.excursion), min_symbol_rate_msps: Number(f.minSr),
			standards: [f.s2 && 'DVB-S2', f.s1 && 'DVB-S'].filter(Boolean), refine: !!f.refine, averages: Number(f.averages),
		})
		selected.value = null
		setTimeout(load, 800)
	} catch (e) {
		error.value = e.message
	} finally {
		busy.value = false
	}
}
async function stop() {
	busy.value = true
	try { await api.stopBlindScan(); setTimeout(load, 800) } catch (e) { error.value = e.message } finally { busy.value = false }
}

// -------------------------------------------------------------- results
const carriers = computed(() => st.value.carriers || [])
const prog = computed(() => st.value.progress || {})
// Every poll (1.5 s while scanning) returns the whole carrier list. A finished
// carrier's symbols do not change, so its analysis (four fits) is cached.
const analysisCache = new Map()
let cacheScan = null
const analysed = computed(() => {
	if (st.value.id !== cacheScan) {
		analysisCache.clear()
		cacheScan = st.value.id
	}
	const out = {}
	for (const c of carriers.value) {
		if (c.status !== 'locked' || !c.iq?.length) continue
		const key = `${c.n}:${c.tries?.length}:${c.iq.length}`
		let hit = analysisCache.get(key)
		if (!hit) {
			const iq = Float32Array.from(c.iq)
			const det = detectModulation(iq)
			const a = det ? analyseConstellation(iq, idealConstellation(det.order)) : null
			hit = { iq, det, a, best: a?.resolved ? bestModcod(a.mer_db) : null }
			analysisCache.set(key, hit)
		}
		out[c.n] = hit
	}
	return out
})
// Highest DVB-S2 MODCOD whose QEF threshold is at least 1 dB under the measured MER.
const S2_LADDER = ['QPSK-1/4', 'QPSK-1/3', 'QPSK-2/5', 'QPSK-1/2', 'QPSK-3/5', 'QPSK-2/3', 'QPSK-3/4', 'QPSK-4/5', 'QPSK-5/6', '8PSK-3/5', 'QPSK-8/9', 'QPSK-9/10',
	'8PSK-2/3', '8PSK-3/4', '16APSK-2/3', '8PSK-5/6', '16APSK-3/4', '8PSK-8/9', '8PSK-9/10', '16APSK-4/5', '16APSK-5/6', '32APSK-3/4', '16APSK-8/9', '16APSK-9/10',
	'32APSK-4/5', '32APSK-5/6', '32APSK-8/9', '32APSK-9/10']
function bestModcod(mer) {
	let best = null
	for (const m of S2_LADDER) {
		const req = requiredEsN0(`DVB-S2 ${m}`)
		if (req != null && req <= mer - 1 && (!best || req > best.req)) best = { modcod: m, req }
	}
	return best
}

const traces = computed(() => (st.value.traces || []).map((t) => ({ trace: t, color: '#21b1f3', width: 1 })))
const COLORS = { locked: '#10b981', no_lock: '#6b7280', trying: '#f59e0b', pending: '#9ca3af', skipped: '#4b5563' }
const regions = computed(() => carriers.value.map((c) => ({
	lo: c.center_mhz - c.span_mhz / 2, hi: c.center_mhz + c.span_mhz / 2, color: c.n === selected.value ? '#ffffff' : COLORS[c.status] || '#6b7280',
	alpha: c.n === selected.value ? 0.3 : c.status === 'locked' ? 0.25 : 0.15, label: c.status === 'locked' ? `#${c.n}` : '',
})))
const STATUS = { locked: ['ok', 'Locked'], no_lock: ['idle', 'No Lock'], trying: ['warn', 'Trying'], pending: ['idle', 'Queued'], skipped: ['idle', 'Skipped'] }
const statusText = computed(() => {
	const s = st.value
	if (!s.status) return 'No scan yet. Choose a band and press Start.'
	if (s.status === 'error') return `Scan failed: ${s.error}`
	if (s.status === 'finding') return `Finding carriers: span ${prog.value.chunks_done + 1} of ${prog.value.chunks}…`
	if (s.status === 'demodulating') {
		const c = carriers.value[s.current]
		return `Demodulating ${c ? `#${c.n} at ${c.center_mhz.toFixed(2)} MHz` : '…'} · ${prog.value.carriers_done} of ${prog.value.carriers} carriers done · About ${formatDuration(prog.value.eta_s)} left`
	}
	const took = s.finished_epoch && s.started_epoch ? formatDuration(s.finished_epoch - s.started_epoch) : ''
	return `${s.status === 'stopped' ? 'Stopped' : 'Finished'}${took ? ` in ${took}` : ''}: ${prog.value.locked} of ${prog.value.carriers} carriers locked (${s.params?.low_mhz}–${s.params?.high_mhz} MHz).`
})

const selected = ref(null)
const sel = computed(() => carriers.value.find((c) => c.n === selected.value) || null)
const selA = computed(() => (sel.value ? analysed.value[sel.value.n] : null))
const f = (v, d = 1) => (v == null || !Number.isFinite(v) ? '—' : v.toFixed(d))

// --------------------------------------------------------------- actions
function openAnalyzer(c) {
	demod.prefill({ ...c.settings, frequency_mhz: c.corrected_mhz ?? c.settings.frequency_mhz })
	try { localStorage.setItem('rfdemo.demod.draft', JSON.stringify({ ...c.settings, frequency_mhz: c.corrected_mhz ?? c.settings.frequency_mhz })) } catch { /* not remembered */ }
	prefs.waterfall = { ...prefs.waterfall, panel: 'analyzer' }
	router.push('/waterfall')
}
const watchMsg = ref('')
async function addWatch(c) {
	watchMsg.value = ''
	try {
		const d = await api.getCarriers()
		const list = d.carriers || []
		const freq = c.corrected_mhz ?? c.settings.frequency_mhz
		if (list.some((x) => Math.abs(x.settings.frequency_mhz - freq) < 0.5)) { watchMsg.value = `#${c.n} is already in Carrier Watch.`; return }
		const mod = analysed.value[c.n]?.det
		const name = `Scan #${c.n} ${freq.toFixed(1)} MHz${mod?.resolved ? ` ${mod.label}` : ''}`
		await api.saveCarriers([...list, { name, enabled: true, min_snr_db: Math.max(6, Math.floor((c.result.snr_db || 10) - 4)), interval_s: 120, settings: { ...c.settings, frequency_mhz: Number(freq.toFixed(4)) } }])
		watchMsg.value = `Added "${name}" to Carrier Watch (Carriers tab).`
	} catch (e) {
		watchMsg.value = e.message
	}
}
function measure(c) { emit('measure', { lo: c.center_mhz - c.span_mhz * 0.75, hi: c.center_mhz + c.span_mhz * 0.75 }) }

function exportCsv() {
	const rows = [['#', 'Centre MHz', 'Corrected MHz', 'Width MHz', 'Band Power dBm', 'Status', 'Standard', 'Symbol Rate Msym/s', 'Detected Modulation', 'Unit SNR dB', 'MER dB', 'Frequency Error Hz', 'Note']]
	for (const c of carriers.value) {
		const a = analysed.value[c.n]
		rows.push([c.n, c.center_mhz, c.corrected_mhz ?? '', c.span_mhz, c.band_power_dbm, STATUS[c.status]?.[1] || c.status, c.result?.standard ?? '',
			c.result?.symbol_rate_msps ?? '', a?.det?.resolved ? a.det.label : '', c.result?.snr_db ?? '', a?.a ? a.a.mer_db.toFixed(2) : '',
			c.result?.frequency_error_hz ?? '', c.reason ?? ''])
	}
	const csv = rows.map((r) => r.map((v) => (/[",\n]/.test(String(v)) ? `"${String(v).replace(/"/g, '""')}"` : v)).join(',')).join('\n')
	const a = document.createElement('a')
	a.href = URL.createObjectURL(new Blob([csv], { type: 'text/csv' }))
	a.download = `${st.value.id || 'blind-scan'}.csv`
	document.body.appendChild(a)
	a.click()
	document.body.removeChild(a)
	setTimeout(() => URL.revokeObjectURL(a.href), 0)
}
</script>

<template>
	<div class="panel">
		<div class="card">
			<h2><icon list="fas" name="magnifying-glass-chart" /> Blind Scan
				<small class="sub">Finds every carrier in a band with the unit's carrier extraction, then demodulates each one</small></h2>
			<div class="grid">
				<label class="wide2">Band
					<select v-model="form.preset" :disabled="running" @change="pickPreset">
						<option v-for="p in PRESETS" :key="p.id" :value="p.id">{{ p.label }}</option>
					</select>
				</label>
				<label>Low (MHz)<input v-model.number="form.lo" type="number" step="any" :disabled="running" @input="form.preset = 'custom'" /></label>
				<label>High (MHz)<input v-model.number="form.hi" type="number" step="any" :disabled="running" @input="form.preset = 'custom'" /></label>
				<label>Peak Excursion (dB)<input v-model.number="form.excursion" type="number" min="3" max="40" step="1" :disabled="running" /><small>Carrier height above the floor</small></label>
				<label>Min Symbol Rate (Msym/s)<input v-model.number="form.minSr" type="number" min="1" max="45" step="0.5" :disabled="running" /><small>Narrower carriers are listed, not tried</small></label>
				<label>Averages<input v-model.number="form.averages" type="number" min="1" max="32" step="1" :disabled="running" /></label>
			</div>
			<div class="opts">
				<label class="check"><input v-model="form.s2" type="checkbox" :disabled="running" /> Try DVB-S2</label>
				<label class="check"><input v-model="form.s1" type="checkbox" :disabled="running" /> Try DVB-S</label>
				<label class="check"><input v-model="form.refine" type="checkbox" :disabled="running" /> Refine Symbol Rate After Lock</label>
				<span class="hint">{{ spans }} Analyzer Span{{ spans > 1 ? 's' : '' }} · About 5 s per demodulator try. Monitoring keeps running between steps.</span>
			</div>
			<div class="btns">
				<span v-if="error" class="error">{{ error }}</span>
				<button v-if="carriers.length" class="isr-btn" :disabled="running" @click="exportCsv"><icon list="fas" name="file-csv" /> Export CSV</button>
				<button v-if="running" class="isr-btn danger" :disabled="busy" @click="stop"><icon list="fas" name="stop" /> Stop</button>
				<button v-else class="isr-btn primary" :disabled="busy || (!form.s1 && !form.s2)" @click="start"><icon list="fas" name="play" /> Start Scan</button>
			</div>
		</div>

		<div class="card">
			<h2><icon list="fas" name="chart-area" /> Spectrum and Carriers
				<small class="sub">Green: Locked · Grey: No Lock / Skipped · Amber: Trying</small></h2>
			<div class="scanstat" :class="{ bad: st.status === 'error' }">
				<icon list="fas" :name="running ? 'spinner' : st.status === 'error' ? 'triangle-exclamation' : 'circle-info'" :class="{ spin: running }" />
				<span>{{ statusText }}</span>
			</div>
			<div v-if="running" class="bar"><div :style="{ width: (prog.fraction || 0) * 100 + '%' }" /></div>
			<TracePlot v-if="traces.length" :traces="traces" :regions="regions" :height="260" />
		</div>

		<div v-if="carriers.length" class="card">
			<h2><icon list="fas" name="list" /> Carriers
				<small class="sub">{{ prog.locked || 0 }} Locked of {{ carriers.length }} · Click a row for its constellation</small></h2>
			<p v-if="watchMsg" class="hint">{{ watchMsg }}</p>
			<div class="scroll">
				<table>
					<thead>
						<tr><th>#</th><th class="num">Centre</th><th class="num">Width</th><th class="num">Power</th><th>Status</th><th>Standard</th><th class="num">Symbol Rate</th>
							<th>Modulation</th><th class="num">Unit SNR</th><th class="num">MER</th><th class="num">Freq Error</th><th>Symbols</th><th /></tr>
					</thead>
					<tbody>
						<tr v-for="c in carriers" :key="c.n" class="clickable" :class="{ sel: c.n === selected, dim: c.status !== 'locked' }" @click="selected = selected === c.n ? null : c.n">
							<td>{{ c.n }}</td>
							<td class="num">{{ (c.corrected_mhz ?? c.center_mhz).toFixed(3) }} MHz</td>
							<td class="num">{{ c.span_mhz.toFixed(2) }} MHz</td>
							<td class="num">{{ f(c.band_power_dbm) }} dBm</td>
							<td><span class="pill" :class="STATUS[c.status]?.[0]">{{ STATUS[c.status]?.[1] || c.status }}</span>
								<small v-if="c.reason" class="muted reason" :title="c.reason">{{ c.reason }}</small></td>
							<td>{{ c.result?.standard || '—' }}</td>
							<td class="num">{{ c.result ? c.result.symbol_rate_msps.toFixed(3) : '—' }}</td>
							<td>{{ analysed[c.n]?.det?.resolved ? analysed[c.n].det.label : '—' }}</td>
							<td class="num">{{ c.result ? f(c.result.snr_db) + ' dB' : '—' }}</td>
							<td class="num">{{ analysed[c.n]?.a ? f(analysed[c.n].a.mer_db) + ' dB' : '—' }}</td>
							<td class="num">{{ c.result ? formatFreqError(c.result.frequency_error_hz) : '—' }}</td>
							<td><MiniConstellation v-if="analysed[c.n]" :iq="analysed[c.n].iq" :size="40" /></td>
							<td class="acts" @click.stop>
								<button v-if="c.status === 'locked'" class="icon-btn" title="Open in Signal Analyzer" @click="openAnalyzer(c)"><icon list="fas" name="bullseye" /></button>
								<button v-if="c.status === 'locked'" class="icon-btn" title="Add to Carrier Watch" @click="addWatch(c)"><icon list="fas" name="satellite-dish" /></button>
								<button class="icon-btn" title="Measure (channel power, OBW)" @click="measure(c)"><icon list="fas" name="ruler-horizontal" /></button>
							</td>
						</tr>
					</tbody>
				</table>
			</div>
		</div>

		<div v-if="sel" class="card">
			<h2><icon list="fas" name="bullseye" /> Carrier #{{ sel.n }} <small class="sub">{{ (sel.corrected_mhz ?? sel.center_mhz).toFixed(4) }} MHz</small>
				<button class="isr-btn sm" style="margin-left:auto" @click="selected = null">Close</button></h2>
			<div class="detail">
				<div class="plotbox">
					<ConstellationView v-if="selA" :batches="[{ iq: selA.iq }]" :persistence="1" :point-size="1.6" :ideal="selA.a?.resolved ? selA.a.ideal_raw : null" />
					<p v-else class="hint">{{ sel.status === 'locked' ? 'No symbols kept.' : 'Not locked: no constellation.' }}</p>
				</div>
				<div class="info">
					<div v-if="selA?.a" class="stats">
						<div class="stat"><small>Detected Modulation</small><b>{{ selA.det.resolved ? selA.det.label : '—' }}</b></div>
						<div class="stat"><small>MER</small><b>{{ f(selA.a.mer_db) }}</b><span>dB</span></div>
						<div class="stat"><small>EVM RMS</small><b>{{ f(selA.a.evm_rms_pct) }}</b><span>%</span></div>
						<div class="stat"><small>Phase Error RMS</small><b>{{ f(selA.a.phase_err_rms_deg, 2) }}</b><span>°</span></div>
						<div class="stat"><small>Best DVB-S2 MODCOD</small><b>{{ selA.best ? selA.best.modcod : '—' }}</b><span v-if="selA.best">Needs {{ selA.best.req.toFixed(2) }} dB</span></div>
						<div class="stat"><small>Symbol Rate</small><b>{{ sel.result.symbol_rate_msps.toFixed(4) }}</b><span>Msym/s</span></div>
					</div>
					<h3>Demodulator Tries</h3>
					<table>
						<thead><tr><th>Standard</th><th class="num">Frequency</th><th class="num">Symbol Rate</th><th>Lock</th><th class="num">SNR</th><th class="num">Freq Error</th><th class="num">SR Error</th><th>Result</th></tr></thead>
						<tbody>
							<tr v-for="(t, k) in sel.tries" :key="k">
								<template v-if="t.error"><td colspan="8" class="error">{{ t.error }}</td></template>
								<template v-else>
									<td>{{ t.standard }}{{ t.refine ? ' (Refine)' : '' }}</td>
									<td class="num">{{ t.frequency_mhz.toFixed(4) }}</td>
									<td class="num">{{ t.symbol_rate_msps.toFixed(4) }}</td>
									<td>{{ t.lock ? 'Yes' : 'No' }}</td>
									<td class="num">{{ f(t.snr_db) }} dB</td>
									<td class="num">{{ formatFreqError(t.frequency_error_hz) }}</td>
									<td class="num">{{ formatFreqError(t.symbol_rate_error_hz) }}</td>
									<td><span class="pill" :class="t.locked ? 'ok' : 'idle'">{{ t.locked ? 'Locked' : t.lock ? 'Noise Lock' : 'No Lock' }}</span></td>
								</template>
							</tr>
						</tbody>
					</table>
					<p class="hint">"Noise Lock" means the unit reported lock with an SNR noise alone gives (under 6 dB) or a frequency error over a quarter of the symbol rate.
						The scan tries a QPSK coding; the modulation shown is detected from the symbols themselves. The best MODCOD keeps 1 dB of margin over the
						DVB-S2 quasi-error-free threshold at the measured MER.</p>
				</div>
			</div>
		</div>
	</div>
</template>

<style scoped>
.panel { display: flex; flex-direction: column; gap: 1rem; }
.grid .wide2 { grid-column: span 2; }
.opts { display: flex; flex-wrap: wrap; gap: 0.5rem 1.2rem; align-items: center; }
.opts .hint { margin-left: auto; }
.scanstat { display: flex; gap: 0.6rem; align-items: center; padding: 0.5rem 0.8rem; border: 1px solid rgba(33, 177, 243, 0.3); background: rgba(33, 177, 243, 0.08); color: var(--color-text-secondary); font-size: 0.9rem; }
.scanstat.bad { border-color: rgba(255, 47, 32, 0.4); background: rgba(255, 47, 32, 0.12); color: #ffb3ad; }
.bar { height: 6px; background: rgba(255, 255, 255, 0.08); }
.bar div { height: 100%; background: var(--color-action); transition: width 0.4s; }
.spin { animation: spin 1.2s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
.scroll { overflow-x: auto; max-height: 520px; overflow-y: auto; }
tr.sel td { background: rgba(33, 177, 243, 0.08); }
tr.dim td { opacity: 0.75; }
.muted { color: var(--color-text-muted); font-size: 0.78rem; }
.reason { display: block; max-width: 220px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.acts { white-space: nowrap; }
.acts .icon-btn + .icon-btn { margin-left: 0.25rem; }
.detail { display: flex; gap: 1rem; flex-wrap: wrap; align-items: flex-start; }
.plotbox { width: 340px; height: 340px; position: relative; flex: 0 0 auto; }
.info { flex: 1 1 420px; display: flex; flex-direction: column; gap: 0.6rem; min-width: 0; }
</style>
