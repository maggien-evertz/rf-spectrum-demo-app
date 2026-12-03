<script setup>
// Masks tab of the Analysis Tools page: a limit line over a band, checked by
// the monitor with its own peak-detector sweep every interval_s. A breach that
// persists raises an incident with a trace snapshot. Masks can be learned from
// a live sweep (mask_learn job). Uses analysisStore (get/save masks, runJob)
// and prefsStore; polls the mask state. No props or events.
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import TracePlot from './TracePlot.vue'
import { useAnalysisStore } from '@/stores/analysisStore'
import { usePrefsStore } from '@/stores/prefsStore'

const api = useAnalysisStore()
const prefs = usePrefsStore()

const masks = ref([])
const state = ref({})
const selected = ref(null)
const editing = ref(null)        // null | 'new' | index
const form = ref(null)
const error = ref('')
const learning = ref(false)
const learnTrace = ref(null)
let timer = null

async function load() {
	try {
		const d = await api.getMasks()
		if (editing.value === null) masks.value = d.masks
		state.value = d.state
		if (!selected.value && d.masks.length) selected.value = d.masks[0].id
	} catch (e) {
		error.value = e.message
	}
}
onMounted(() => { load(); timer = setInterval(load, 3000) })
onBeforeUnmount(() => clearInterval(timer))

function blank() {
	return { id: '', name: '', enabled: true, low_mhz: '', high_mhz: '', kind: 'flat', flat_dbm: -70, limitText: '', limit: [],
		learnMargin: 6, learnSweeps: 20, interval_s: 10, breach_sweeps: 2, severity: 'medium' }
}
function add() { form.value = blank(); learnTrace.value = null; editing.value = 'new' }
function edit(i) {
	const m = masks.value[i]
	const flat = m.limit.length === 2 && m.limit[0][1] === m.limit[1][1]
	form.value = { ...blank(), ...JSON.parse(JSON.stringify(m)), kind: flat ? 'flat' : 'points', flat_dbm: m.limit[0][1],
		limitText: m.limit.map((p) => `${p[0]} ${p[1]}`).join('\n') }
	learnTrace.value = null
	editing.value = i
}

function parsePoints(text) {
	return text.split(/\n/).map((l) => l.trim()).filter(Boolean).map((l) => l.split(/[\s,;]+/).map(Number)).filter((p) => p.length >= 2 && p.every(Number.isFinite)).map((p) => [p[0], p[1]])
}

async function learn() {
	error.value = ''
	learning.value = true
	try {
		const r = await api.runJob('mask_learn', { low_mhz: Number(form.value.low_mhz), high_mhz: Number(form.value.high_mhz),
			margin_db: Number(form.value.learnMargin), sweeps: Number(form.value.learnSweeps) }, { timeoutMs: 120000 })
		form.value.limit = r.limit
		form.value.limitText = r.limit.map((p) => `${p[0]} ${p[1]}`).join('\n')
		form.value.kind = 'points'
		learnTrace.value = r.trace
	} catch (e) {
		error.value = e.message
	} finally {
		learning.value = false
	}
}

function toSave(m) {
	const out = { id: m.id || undefined, name: m.name, enabled: m.enabled, low_mhz: Number(m.low_mhz), high_mhz: Number(m.high_mhz),
		interval_s: Number(m.interval_s), breach_sweeps: Number(m.breach_sweeps), severity: m.severity }
	if (m.kind === 'flat') out.flat_dbm = Number(m.flat_dbm)
	else if (m.kind) out.limit = parsePoints(m.limitText)
	else out.limit = m.limit
	return out
}
async function persist(list) {
	error.value = ''
	try {
		const d = await api.saveMasks(list)
		masks.value = d.masks
		editing.value = null
		learnTrace.value = null
		load()
	} catch (e) {
		error.value = e.message
	}
}
function saveForm() {
	const list = masks.value.map((m) => toSave(m))
	if (editing.value === 'new') list.push(toSave(form.value))
	else list[editing.value] = toSave(form.value)
	persist(list)
}
function remove(i) {
	if (!window.confirm(`Delete the mask "${masks.value[i].name}"?`)) return
	persist(masks.value.filter((_, k) => k !== i).map(toSave))
}
function toggle(i) {
	persist(masks.value.map((m, k) => toSave(k === i ? { ...m, enabled: !m.enabled } : m)))
}

function pill(m) {
	const s = state.value[m.id]
	if (!m.enabled) return ['idle', 'off']
	if (!s || s.status === 'pending') return ['idle', 'waiting']
	if (s.error) return ['warn', 'error']
	return { ok: ['ok', 'ok'], over: ['warn', 'over'], breach: ['bad', 'breach'] }[s.status] || ['idle', s.status]
}
const sel = computed(() => masks.value.find((m) => m.id === selected.value) || null)
const previewLimit = computed(() => {
	if (editing.value !== null && form.value) {
		const f = form.value
		if (f.kind === 'flat' && f.low_mhz !== '' && f.high_mhz !== '') return [[Number(f.low_mhz), Number(f.flat_dbm)], [Number(f.high_mhz), Number(f.flat_dbm)]]
		return parsePoints(f.limitText || '')
	}
	return sel.value?.limit || []
})
const previewTrace = computed(() => (editing.value !== null ? learnTrace.value : state.value[selected.value]?.trace))
</script>

<template>
	<div class="panel">
		<div class="card">
			<h2><icon list="fas" name="chart-line" /> Limit masks <small class="sub">A limit line over a band; crossing it raises an incident</small></h2>
			<p class="hint">Each enabled mask gets its own peak-detector sweep every few seconds. Use <b>Learn from now</b> to capture what the band normally looks like (max hold over a number of sweeps plus a margin) and alarm on anything new.</p>
			<table v-if="masks.length">
				<thead><tr><th>Mask</th><th>Band (MHz)</th><th>Status</th><th class="num">Worst margin</th><th>Last checked</th><th>Severity</th><th></th></tr></thead>
				<tbody>
					<tr v-for="(m, i) in masks" :key="m.id" class="clickable" :class="{ sel: m.id === selected }" @click="selected = m.id">
						<td>{{ m.name }}</td>
						<td>{{ m.low_mhz }} – {{ m.high_mhz }}</td>
						<td><span class="pill" :class="pill(m)[0]">{{ pill(m)[1] }}</span></td>
						<td class="num">{{ state[m.id]?.last?.worst_margin_db != null ? (state[m.id].last.worst_margin_db > 0 ? '+' : '') + state[m.id].last.worst_margin_db.toFixed(1) + ' dB' : '—' }}</td>
						<td>{{ state[m.id]?.last_checked ? prefs.formatTime(state[m.id].last_checked) : '—' }}</td>
						<td class="cap">{{ m.severity }}</td>
						<td class="tools-cell" @click.stop>
							<button class="icon-btn" :title="m.enabled ? 'Disable' : 'Enable'" @click="toggle(i)"><icon list="fas" :name="m.enabled ? 'pause' : 'play'" /></button>
							<button class="icon-btn" title="Edit" @click="edit(i)"><icon list="fas" name="pen" /></button>
							<button class="icon-btn" title="Delete" @click="remove(i)"><icon list="fas" name="trash" /></button>
						</td>
					</tr>
				</tbody>
			</table>
			<p v-else-if="editing === null" class="hint">No masks yet.</p>

			<div v-if="editing !== null && form" class="edit">
				<h3>{{ editing === 'new' ? 'New mask' : 'Edit mask' }}</h3>
				<div class="grid">
					<label>Name<input v-model="form.name" maxlength="60" /></label>
					<label>From (MHz)<input v-model="form.low_mhz" type="number" step="any" /></label>
					<label>To (MHz)<input v-model="form.high_mhz" type="number" step="any" /></label>
					<label>Limit
						<select v-model="form.kind"><option value="flat">Flat level</option><option value="points">Points (MHz dBm per line)</option></select>
					</label>
					<label v-if="form.kind === 'flat'">Level (dBm)<input v-model="form.flat_dbm" type="number" step="any" /></label>
					<label>Check every (s)<input v-model="form.interval_s" type="number" min="2" /></label>
					<label>Confirm after<input v-model="form.breach_sweeps" type="number" min="1" max="20" /><small>Consecutive checks over the line</small></label>
					<label>Severity<select v-model="form.severity"><option value="low">Low</option><option value="medium">Medium</option><option value="high">High</option><option value="critical">Critical</option></select></label>
					<label v-if="form.kind === 'points'" class="wide">Limit points<textarea v-model="form.limitText" rows="4" placeholder="902 -70&#10;915 -50&#10;928 -70" /></label>
				</div>
				<div class="learn">
					<b>Learn from now:</b>
					<label class="inline">Margin <input v-model="form.learnMargin" type="number" min="0" max="40" /> dB</label>
					<label class="inline">Over <input v-model="form.learnSweeps" type="number" min="3" max="200" /> sweeps</label>
					<button class="isr-btn sm" :disabled="learning || form.low_mhz === '' || form.high_mhz === ''" @click="learn"><icon list="fas" name="wand-magic-sparkles" /> {{ learning ? 'Learning…' : 'Learn' }}</button>
				</div>
				<div class="btns">
					<span v-if="error" class="error">{{ error }}</span>
					<button class="isr-btn" @click="editing = null">Cancel</button>
					<button class="isr-btn primary" @click="saveForm">Save</button>
				</div>
			</div>
			<div v-else class="btns">
				<span v-if="error" class="error">{{ error }}</span>
				<button class="isr-btn" @click="add"><icon list="fas" name="plus" /> New mask</button>
			</div>

			<template v-if="previewLimit.length >= 2 || previewTrace">
				<h3>{{ editing !== null ? 'Preview' : sel?.name }}<small v-if="editing === null && state[selected]?.last" class="sub"> · Worst {{ state[selected].last.worst_dbm }} dBm at {{ state[selected].last.worst_mhz }} MHz</small></h3>
				<TracePlot :traces="previewTrace ? [{ trace: previewTrace, label: editing !== null ? 'Max hold' : 'Last check' }] : []"
					:lines="[{ points: previewLimit, color: '#ef4444', label: 'Limit' }]" :height="260" />
			</template>
		</div>
	</div>
</template>

<style scoped>
.panel { display: flex; flex-direction: column; gap: 1rem; }
.tools-cell { white-space: nowrap; text-align: right; }
.cap { text-transform: capitalize; }
tr.sel td { background: #142431; }
.edit { border-top: 1px solid var(--color-border-subtle); padding-top: 0.6rem; display: flex; flex-direction: column; gap: 0.6rem; }
.learn { display: flex; align-items: center; gap: 0.6rem; flex-wrap: wrap; font-size: 0.88rem; color: var(--color-text-secondary); }
.learn .inline { flex-direction: row; align-items: center; gap: 0.3rem; }
.learn .inline input { width: 4.5rem; }
</style>
