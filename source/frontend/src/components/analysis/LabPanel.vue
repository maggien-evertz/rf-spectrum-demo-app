<script setup>
// Lab tab of the Analysis Tools page: one band swept alternately with two sets
// of analyzer settings (A and B), live, so the effect of RBW, detector,
// attenuation, averaging and optimization shows side by side. Uses
// analysisStore (setLab, getLab polled every 300 ms, keepLab every 10 s so the
// request stays alive, stopLab). Settings are saved in localStorage. No events.
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import TracePlot from './TracePlot.vue'
import { useAnalysisStore } from '@/stores/analysisStore'

const api = useAnalysisStore()

const PRESETS = [
	{ id: 'rbw', label: 'RBW 10 kHz vs 300 kHz', a: { rbwMode: 'manual', rbw: 10 }, b: { rbwMode: 'manual', rbw: 300 },
		explain: 'Resolution bandwidth is how wide a slice of spectrum each point measures. A 30× wider RBW collects 30× more noise, so the floor rises about 10·log₁₀(30) ≈ 15 dB, and close carriers blur together. A narrow RBW digs weak signals out of the noise, at the cost of sweep time.' },
	{ id: 'det', label: 'Normal vs Peak detector', a: { detector: 'Normal' }, b: { detector: 'Peak' },
		explain: 'The Peak detector keeps the highest value inside each point; Normal reports a representative one. Short bursts (packets, radar, hopping) that Normal averages away stand out with Peak, and the noise floor reads a couple of dB higher.' },
	{ id: 'att', label: 'Attenuation 0 dB vs 20 dB', a: { attMode: 'manual', att: 0 }, b: { attMode: 'manual', att: 20 },
		explain: 'Input attenuation protects the analyzer from strong signals that would overload it (and create false signals), but raises the displayed noise floor by roughly the same amount, hiding weak signals. Auto lets the unit choose.' },
	{ id: 'avg', label: '1 average vs 50 averages', a: { averages: 1 }, b: { averages: 50 },
		explain: 'Averaging several sweeps smooths the noise (the trace gets thinner) without changing the true level of steady carriers, so weak steady signals become easier to see. It costs time and hides short bursts.' },
	{ id: 'opt', label: 'Optimization: Speed vs Spurious', a: { optimization: 'Speed' }, b: { optimization: 'Spurious' },
		explain: '"Speed" sweeps as fast as possible; "Spurious" trades speed for rejecting the analyzer\'s own internal spurious responses, useful when hunting small unwanted emissions.' },
]

function blankSide() { return { detector: 'Normal', rbwMode: 'auto', rbw: 30, attMode: 'auto', att: 10, averages: 3, optimization: 'Speed' } }
const KEY = 'rfdemo.analysis.lab'
const f = ref({ lo: 900, hi: 930, points: 1001, compare: true, a: blankSide(), b: { ...blankSide(), rbwMode: 'manual', rbw: 300 }, preset: 'rbw' })
try { Object.assign(f.value, JSON.parse(localStorage.getItem(KEY) || '{}')) } catch { /* defaults */ }

const running = ref(false)
const state = ref(null)
const info = ref(null)
const error = ref('')
let poll = null
let keep = null

function applyPreset(p) {
	f.value.preset = p.id
	f.value.a = { ...blankSide(), ...p.a }
	f.value.b = { ...blankSide(), ...p.b }
	f.value.compare = true
	if (running.value) start()
}
const preset = computed(() => PRESETS.find((p) => p.id === f.value.preset) || null)

function side(s) {
	return { detector: s.detector, averages: Number(s.averages), optimization: s.optimization,
		rbw_khz: s.rbwMode === 'manual' ? Number(s.rbw) : null, attenuation_db: s.attMode === 'manual' ? Number(s.att) : null }
}
async function start() {
	error.value = ''
	try { localStorage.setItem(KEY, JSON.stringify(f.value)) } catch { /* not remembered */ }
	try {
		await api.setLab({ low_mhz: Number(f.value.lo), high_mhz: Number(f.value.hi), points: Number(f.value.points),
			a: side(f.value.a), b: f.value.compare ? side(f.value.b) : null })
		running.value = true
		clearInterval(poll); clearInterval(keep)
		poll = setInterval(refresh, 300)
		keep = setInterval(() => api.keepLab().catch(() => {}), 10000)
	} catch (e) {
		error.value = e.message
	}
}
async function stop() {
	clearInterval(poll); clearInterval(keep)
	running.value = false
	try { await api.stopLab() } catch { /* lapses on its own */ }
}
async function refresh() {
	try {
		const d = await api.getLab()
		info.value = d
		state.value = d.state
		if (!d.request) running.value = false
	} catch (e) {
		error.value = e.message
	}
}
// A lab already running elsewhere (another tab or operator): show its settings.
function fromParams(p) {
	const toSide = (s) => ({ detector: s.detector || 'Normal', averages: s.averages ?? 3, optimization: s.optimization || 'Speed',
		rbwMode: s.rbw_khz ? 'manual' : 'auto', rbw: s.rbw_khz || 30, attMode: s.attenuation_db != null ? 'manual' : 'auto', att: s.attenuation_db ?? 10 })
	f.value = { ...f.value, lo: p.low_mhz, hi: p.high_mhz, points: p.points || 1001, compare: !!p.b, a: toSide(p.a || {}), b: p.b ? toSide(p.b) : f.value.b }
	const same = (x, y) => Object.keys(blankSide()).every((k) => String(x[k]) === String(y[k]))
	const match = PRESETS.find((x) => same({ ...blankSide(), ...x.a }, f.value.a) && same({ ...blankSide(), ...x.b }, f.value.b))
	f.value.preset = match ? match.id : null
}
onMounted(async () => {
	await refresh()
	if (info.value?.request?.params) fromParams(info.value.request.params)
	if (info.value?.request) { running.value = true; poll = setInterval(refresh, 300); keep = setInterval(() => api.keepLab().catch(() => {}), 10000) }
})
onBeforeUnmount(() => { clearInterval(poll); clearInterval(keep) })

const traces = computed(() => {
	const out = []
	if (state.value?.a) out.push({ trace: state.value.a.trace, color: '#21b1f3', label: 'A' })
	if (state.value?.b) out.push({ trace: state.value.b.trace, color: '#f59e0b', label: 'B' })
	return out
})
const diff = computed(() => {
	const a = state.value?.a
	const b = state.value?.b
	if (!a || !b) return null
	const out = { floor: b.stats.floor_dbm - a.stats.floor_dbm, std: b.stats.noise_std_db - a.stats.noise_std_db }
	if (a.used.rbw_khz && b.used.rbw_khz) out.expectedFloor = 10 * Math.log10(b.used.rbw_khz / a.used.rbw_khz)
	return out
})
const busyNote = computed(() => {
	if (info.value?.equipment_test?.active) return 'An equipment test is using the analyzer; the lab resumes when it finishes.'
	if (info.value?.recording?.fast) return 'A fast band recording is running, so lab sweeps are paused until it ends.'
	return ''
})
const fmt = (v, d = 1) => (v == null ? '—' : Number(v).toFixed(d))
const usedText = (u) => u ? `${u.detector}, RBW ${u.rbw_khz != null ? fmt(u.rbw_khz, u.rbw_khz < 10 ? 2 : 0) : '?'} kHz (${u.rbw_mode}), att ${u.auto_attenuation ? 'auto ' : ''}${u.attenuation_db} dB, ${u.averages} avg, ${u.optimization}` : ''
</script>

<template>
	<div class="panel">
		<div class="card">
			<h2><icon list="fas" name="flask" /> Analyzer lab <small class="sub">See what each analyzer setting does, live</small></h2>
			<div class="presets">
				<span class="hint">Try:</span>
				<button v-for="p in PRESETS" :key="p.id" class="isr-btn sm" :class="{ primary: f.preset === p.id }" @click="applyPreset(p)">{{ p.label }}</button>
			</div>
			<p v-if="preset" class="explain"><icon list="fas" name="circle-info" /> {{ preset.explain }}</p>
			<div class="grid">
				<label>From (MHz)<input v-model="f.lo" type="number" step="any" /></label>
				<label>To (MHz)<input v-model="f.hi" type="number" step="any" /></label>
				<label>Points<select v-model.number="f.points"><option v-for="p in [501, 1001, 2001, 4001]" :key="p" :value="p">{{ p }}</option></select></label>
				<label class="check"><input v-model="f.compare" type="checkbox" /> Compare A with B</label>
			</div>
			<div class="sides">
				<div v-for="k in (f.compare ? ['a', 'b'] : ['a'])" :key="k" class="side" :class="k">
					<h3>{{ k.toUpperCase() }}</h3>
					<div class="grid">
						<label>Detector<select v-model="f[k].detector" @change="f.preset = null"><option>Normal</option><option>Peak</option></select></label>
						<label>RBW<select v-model="f[k].rbwMode" @change="f.preset = null"><option value="auto">Auto</option><option value="manual">Manual</option></select></label>
						<label v-if="f[k].rbwMode === 'manual'">RBW (kHz)<input v-model="f[k].rbw" type="number" step="any" min="0.001" max="15000" @input="f.preset = null" /></label>
						<label>Attenuation<select v-model="f[k].attMode" @change="f.preset = null"><option value="auto">Auto</option><option value="manual">Manual</option></select></label>
						<label v-if="f[k].attMode === 'manual'">dB (0–45)<input v-model="f[k].att" type="number" min="0" max="45" @input="f.preset = null" /></label>
						<label>Averages<input v-model="f[k].averages" type="number" min="1" max="256" @input="f.preset = null" /></label>
						<label>Optimization<select v-model="f[k].optimization" @change="f.preset = null"><option>Speed</option><option>Spurious</option></select></label>
					</div>
				</div>
			</div>
			<div class="btns">
				<span v-if="error" class="error">{{ error }}</span>
				<span v-else-if="state?.error" class="error">{{ state.error }}</span>
				<span v-else-if="busyNote" class="warn">{{ busyNote }}</span>
				<span v-else-if="running" class="hint">Running · it stops by itself 30 s after you leave this page</span>
				<button v-if="running" class="isr-btn" @click="stop"><icon list="fas" name="stop" /> Stop</button>
				<button class="isr-btn primary" @click="start"><icon list="fas" name="play" /> {{ running ? 'Apply' : 'Start' }}</button>
			</div>
		</div>

		<div v-if="traces.length" class="card">
			<TracePlot :traces="traces" :height="340" />
			<div class="cmp">
				<div v-for="k in ['a', 'b']" v-show="state?.[k]" :key="k" class="stat-col" :class="k">
					<h3>{{ k.toUpperCase() }} <small class="sub">{{ usedText(state?.[k]?.used) }}</small></h3>
					<div class="stats">
						<div class="stat"><small>Noise floor</small><b>{{ fmt(state?.[k]?.stats.floor_dbm) }}</b><span>dBm</span></div>
						<div class="stat"><small>Noise spread</small><b>{{ fmt(state?.[k]?.stats.noise_std_db, 2) }}</b><span>dB</span></div>
						<div class="stat"><small>Peak</small><b>{{ fmt(state?.[k]?.stats.peak_dbm) }}</b><span>dBm</span></div>
						<div class="stat"><small>Sweep time</small><b>{{ state?.[k]?.sweep_ms ?? '—' }}</b><span>ms</span></div>
					</div>
				</div>
			</div>
			<p v-if="diff" class="hint">
				B vs A: noise floor {{ diff.floor >= 0 ? '+' : '' }}{{ fmt(diff.floor) }} dB<template v-if="diff.expectedFloor != null && Math.abs(diff.expectedFloor) > 0.5"> (theory for the RBW change: {{ diff.expectedFloor >= 0 ? '+' : '' }}{{ fmt(diff.expectedFloor) }} dB)</template>,
				noise spread {{ diff.std >= 0 ? '+' : '' }}{{ fmt(diff.std, 2) }} dB.
			</p>
		</div>
	</div>
</template>

<style scoped>
.panel { display: flex; flex-direction: column; gap: 1rem; }
.presets { display: flex; flex-wrap: wrap; gap: 0.4rem; align-items: center; }
.explain { margin: 0; font-size: 0.88rem; color: var(--color-text-secondary); background: rgba(33, 177, 243, 0.06); border-left: 3px solid #21b1f3; padding: 0.5rem 0.75rem; border-radius: 4px; }
.sides { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 0.8rem; }
.side { border: 1px solid var(--color-border-subtle); border-radius: 8px; padding: 0.6rem; }
.side.a h3, .stat-col.a h3 { color: #21b1f3; }
.side.b h3, .stat-col.b h3 { color: #f59e0b; }
.cmp { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 0.8rem; }
</style>
