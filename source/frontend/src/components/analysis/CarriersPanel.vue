<script setup>
// Carriers tab of the Analysis Tools page: a carrier finder (the unit's
// Automatic Carrier Extraction) and a carrier watch (DVB-S/S2 carriers checked
// in turn with the demodulator, SNR history, incident when SNR drops or lock
// is lost). Emits 'measure' {lo, hi}. Uses analysisStore (ACE job, watch list
// get/save) and prefsStore. The finder form is saved in localStorage.
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import TracePlot from './TracePlot.vue'
import { useAnalysisStore } from '@/stores/analysisStore'
import { usePrefsStore } from '@/stores/prefsStore'
import { identifySignal, formatBw } from '@/utils/identify'

const emit = defineEmits(['measure'])
const api = useAnalysisStore()
const prefs = usePrefsStore()
const router = useRouter()

// ------------------------------------------------------------ finder
const FKEY = 'rfdemo.analysis.finder'
const finder = ref({ lo: 690, hi: 760, excursion: 12 })
try { Object.assign(finder.value, JSON.parse(localStorage.getItem(FKEY) || '{}')) } catch { /* defaults */ }
const found = ref(null)
const finding = ref(false)
const findError = ref('')

async function find() {
	findError.value = ''
	finding.value = true
	try { localStorage.setItem(FKEY, JSON.stringify(finder.value)) } catch { /* not remembered */ }
	try {
		found.value = await api.runJob('ace', { low_mhz: Number(finder.value.lo), high_mhz: Number(finder.value.hi), peak_excursion_db: Number(finder.value.excursion) })
	} catch (e) {
		findError.value = e.message
	} finally {
		finding.value = false
	}
}
const foundRegions = computed(() => (found.value?.carriers || []).map((c, i) => ({
	lo: c.center_mhz - c.span_mhz / 2, hi: c.center_mhz + c.span_mhz / 2, color: i % 2 ? '#a3e635' : '#38bdf8', alpha: 0.18,
})))
function guess(c) {
	const g = identifySignal({ centerMhz: c.center_mhz, bwMhz: c.span_mhz })
	return g[0] ? `${g[0].name}${g[0].confidence === 'possible' ? '?' : ''}` : ''
}
function watchCarrier(c) {
	// A DVB-S/S2 carrier occupies about symbol rate x (1 + roll-off).
	form.value = { ...blankForm(), name: `${c.center_mhz.toFixed(3)} MHz`, settings: { ...defaults.value, frequency_mhz: c.center_mhz, symbol_rate_msps: Math.max(1, +(c.span_mhz / 1.35).toFixed(3)) } }
	editing.value = 'new'
}
function recordCarrier(c) {
	const pad = Math.max(0.5, c.span_mhz * 0.5)
	router.push({ path: '/recordings', query: { lo: (c.center_mhz - c.span_mhz / 2 - pad).toFixed(3), hi: (c.center_mhz + c.span_mhz / 2 + pad).toFixed(3) } })
}

// ------------------------------------------------------------ watch
const carriers = ref([])
const state = ref({})
const caps = ref(null)
const defaults = ref({})
const rollOffs = ref([])
const available = ref(true)
const editing = ref(null)        // null | 'new' | index
const form = ref(null)
const saveError = ref('')
let timer = null

function blankForm() {
	return { id: '', name: '', enabled: true, min_snr_db: 8, interval_s: 120, settings: { ...defaults.value } }
}
async function loadWatch() {
	try {
		const d = await api.getCarriers()
		if (editing.value === null) carriers.value = d.carriers
		state.value = d.state
		caps.value = d.capabilities
		defaults.value = d.defaults
		rollOffs.value = d.roll_offs
		available.value = d.available
	} catch (e) {
		saveError.value = e.message
	}
}
onMounted(() => { loadWatch(); timer = setInterval(loadWatch, 5000) })
onBeforeUnmount(() => clearInterval(timer))

const modcods = computed(() => {
	const std = form.value?.settings.modulation_standard
	const all = caps.value?.modulation_codings || []
	const own = all.filter((m) => m.split(' ')[0] === std)
	return own.length || !String(std).startsWith('DVB-S2') ? own : all.filter((m) => m.split(' ')[0] === 'DVB-S2')
})
function add() { form.value = blankForm(); editing.value = 'new' }
function edit(i) { form.value = JSON.parse(JSON.stringify(carriers.value[i])); editing.value = i }
async function persist(list) {
	saveError.value = ''
	try {
		const d = await api.saveCarriers(list)
		carriers.value = d.carriers
		editing.value = null
		loadWatch()
	} catch (e) {
		saveError.value = e.message
	}
}
function saveForm() {
	const list = [...carriers.value]
	if (editing.value === 'new') list.push(form.value)
	else list[editing.value] = form.value
	persist(list)
}
function remove(i) {
	if (!window.confirm(`Stop watching "${carriers.value[i].name}"? Its history is dropped.`)) return
	persist(carriers.value.filter((_, k) => k !== i))
}
function toggle(i) {
	const list = carriers.value.map((c, k) => (k === i ? { ...c, enabled: !c.enabled } : c))
	persist(list)
}
function st(c) { return state.value[c.id] || {} }
function pill(c) {
	const s = st(c)
	if (!c.enabled) return ['idle', 'off']
	if (s.error) return ['warn', 'error']
	if (!s.status) return ['idle', 'waiting']
	return { ok: ['ok', 'ok'], low_snr: ['bad', 'low SNR'], no_lock: ['bad', 'no lock'] }[s.status] || ['idle', s.status]
}
function spark(c) {
	const h = (st(c).history || []).slice(-60)
	if (h.length < 2) return ''
	const vals = h.map((p) => (p.snr_db == null || !p.lock ? 0 : p.snr_db))
	const max = Math.max(c.min_snr_db + 4, ...vals)
	return vals.map((v, i) => `${(i / (vals.length - 1)) * 120},${30 - (Math.max(0, v) / max) * 28}`).join(' ')
}
function minLine(c) {
	const h = (st(c).history || []).slice(-60)
	const vals = h.map((p) => (p.snr_db == null || !p.lock ? 0 : p.snr_db))
	const max = Math.max(c.min_snr_db + 4, ...vals, 1)
	return 30 - (c.min_snr_db / max) * 28
}
</script>

<template>
	<div class="panel">
		<div class="card">
			<h2><icon list="fas" name="magnifying-glass-chart" /> Carrier finder <small class="sub">The analyzer's Automatic Carrier Extraction</small></h2>
			<div class="grid">
				<label>From (MHz)<input v-model="finder.lo" type="number" step="any" /></label>
				<label>To (MHz)<input v-model="finder.hi" type="number" step="any" /><small>Up to 200 MHz wide</small></label>
				<label>Peak excursion (dB)<input v-model="finder.excursion" type="number" min="1" max="60" /><small>How far above the floor counts as a carrier</small></label>
			</div>
			<div class="btns">
				<span v-if="findError" class="error">{{ findError }}</span>
				<span v-else-if="found" class="hint">{{ found.carriers.length }} carriers · Noise floor {{ found.noise_floor_dbm }} dBm</span>
				<button class="isr-btn primary" :disabled="finding" @click="find"><icon list="fas" name="magnifying-glass" /> {{ finding ? 'Searching…' : 'Find carriers' }}</button>
			</div>
			<template v-if="found">
				<TracePlot :traces="[{ trace: found.trace, label: 'Sweep' }]" :regions="foundRegions" :height="240" />
				<div class="table-wrap">
					<table>
						<thead><tr><th>Centre (MHz)</th><th>Width</th><th class="num">Peak (dBm)</th><th class="num">Band power (dBm)</th><th>Looks like</th><th></th></tr></thead>
						<tbody>
							<tr v-for="c in found.carriers" :key="c.center_mhz">
								<td>{{ c.center_mhz.toFixed(4) }}</td><td>{{ formatBw(c.span_mhz) }}</td>
								<td class="num">{{ c.peak_dbm.toFixed(1) }}</td><td class="num">{{ c.band_power_dbm.toFixed(1) }}</td>
								<td class="guess">{{ guess(c) }}</td>
								<td class="tools-cell">
									<button class="icon-btn" title="Measure channel power / bandwidth" @click="emit('measure', { lo: c.center_mhz - c.span_mhz / 2, hi: c.center_mhz + c.span_mhz / 2 })"><icon list="fas" name="ruler-horizontal" /></button>
									<button class="icon-btn" title="Watch as a DVB-S/S2 carrier" @click="watchCarrier(c)"><icon list="fas" name="satellite-dish" /></button>
									<button class="icon-btn" title="Record this band" @click="recordCarrier(c)"><icon list="fas" name="circle-dot" /></button>
								</td>
							</tr>
						</tbody>
					</table>
				</div>
			</template>
		</div>

		<div class="card">
			<h2><icon list="fas" name="satellite-dish" /> Carrier watch <small class="sub">DVB-S/S2 carriers checked with the demodulator</small></h2>
			<p v-if="!available" class="warn">This analyzer reports no demodulator licence, so carriers can't be checked.</p>
			<p class="hint">Each check holds the analyzer ~4.5 s, so keep intervals of a couple of minutes. An incident is raised after two failed checks in a row (no lock, or SNR below the minimum). Paused while a fast band recording or the signal analyzer page is running.</p>
			<table v-if="carriers.length">
				<thead><tr><th>Carrier</th><th>Frequency</th><th>Mod/cod · Msym/s</th><th>Status</th><th class="num">SNR</th><th>Last hour</th><th>Checked</th><th></th></tr></thead>
				<tbody>
					<tr v-for="(c, i) in carriers" :key="c.id">
						<td>{{ c.name }}</td>
						<td>{{ c.settings.frequency_mhz }} MHz</td>
						<td>{{ c.settings.modcod }} · {{ c.settings.symbol_rate_msps }}</td>
						<td><span class="pill" :class="pill(c)[0]">{{ pill(c)[1] }}</span><span v-if="st(c).alarm" class="pill bad" style="margin-left:4px">alarm</span></td>
						<td class="num">{{ st(c).last?.snr_db != null ? st(c).last.snr_db.toFixed(1) + ' dB' : '—' }}</td>
						<td>
							<svg v-if="spark(c)" width="120" height="32" class="spark">
								<line x1="0" x2="120" :y1="minLine(c)" :y2="minLine(c)" stroke="#ef4444" stroke-dasharray="3 3" stroke-width="1" />
								<polyline :points="spark(c)" fill="none" stroke="#21b1f3" stroke-width="1.5" />
							</svg>
						</td>
						<td :title="st(c).error || ''">{{ st(c).last_checked ? prefs.formatTime(st(c).last_checked) : '—' }}</td>
						<td class="tools-cell">
							<button class="icon-btn" :title="c.enabled ? 'Pause' : 'Resume'" @click="toggle(i)"><icon list="fas" :name="c.enabled ? 'pause' : 'play'" /></button>
							<button class="icon-btn" title="Edit" @click="edit(i)"><icon list="fas" name="pen" /></button>
							<button class="icon-btn" title="Remove" @click="remove(i)"><icon list="fas" name="trash" /></button>
						</td>
					</tr>
				</tbody>
			</table>
			<p v-else class="hint">No carriers watched yet. Add one, or use the dish icon on a carrier the finder found.</p>

			<div v-if="form && editing !== null" class="edit">
				<h3>{{ editing === 'new' ? 'Watch a carrier' : 'Edit carrier' }}</h3>
				<div class="grid">
					<label>Name<input v-model="form.name" maxlength="60" placeholder="e.g. Sat 1 TP 12" /></label>
					<label>Frequency (MHz)<input v-model.number="form.settings.frequency_mhz" type="number" step="any" /></label>
					<label>Standard<select v-model="form.settings.modulation_standard"><option v-for="s in caps?.modulation_standards || []" :key="s">{{ s }}</option></select></label>
					<label>Mod/cod<select v-model="form.settings.modcod"><option v-for="m in modcods" :key="m">{{ m }}</option></select></label>
					<label>Symbol rate (Msym/s)<input v-model.number="form.settings.symbol_rate_msps" type="number" step="any" /></label>
					<label>Roll-off (%)<select v-model="form.settings.roll_off"><option v-for="r in rollOffs" :key="r">{{ r }}</option></select></label>
					<label>Minimum SNR (dB)<input v-model.number="form.min_snr_db" type="number" step="0.5" /></label>
					<label>Check every (s)<input v-model.number="form.interval_s" type="number" min="30" /></label>
				</div>
				<div class="btns">
					<span v-if="saveError" class="error">{{ saveError }}</span>
					<button class="isr-btn" @click="editing = null">Cancel</button>
					<button class="isr-btn primary" @click="saveForm">Save</button>
				</div>
			</div>
			<div v-else class="btns">
				<span v-if="saveError" class="error">{{ saveError }}</span>
				<button class="isr-btn" @click="add"><icon list="fas" name="plus" /> Add carrier</button>
			</div>
		</div>
	</div>
</template>

<style scoped>
.panel { display: flex; flex-direction: column; gap: 1rem; }
.table-wrap { max-height: 320px; overflow: auto; }
.guess { color: var(--color-text-muted); font-size: 0.82rem; white-space: normal; }
.tools-cell { white-space: nowrap; text-align: right; }
.spark { display: block; }
.edit { border-top: 1px solid var(--color-border-subtle); padding-top: 0.6rem; display: flex; flex-direction: column; gap: 0.6rem; }
</style>
