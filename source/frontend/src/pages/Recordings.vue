<script setup>
// Band recorder: record a band's spectrum over time and replay it later.
// recordingsStore calls the recordings API; spectrum_monitor.py does the
// sweeping, so a recording continues with the page closed and stops at the set
// duration or on Stop. The new-recording form is saved in localStorage
// (rfdemo.recordings.form).
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import DashboardContent from '@/components/dashboard/DashboardContent.vue'
import '@/assets/styles/tools.css'
import RecordingPlayer from '@/components/recordings/RecordingPlayer.vue'
import { useRecordingsStore } from '@/stores/recordingsStore'
import { usePrefsStore } from '@/stores/prefsStore'
import { bandName, estimate, formatBytes, formatDuration } from '@/utils/recording'

const route = useRoute()
const router = useRouter()
const store = useRecordingsStore()
const prefs = usePrefsStore()

const FORM_KEY = 'rfdemo.recordings.form'
const RATES = [
	{ v: 0, label: 'As fast as possible' },
	{ v: 1, label: 'Every second' },
	{ v: 5, label: 'Every 5 s' },
	{ v: 10, label: 'Every 10 s' },
	{ v: 30, label: 'Every 30 s' },
	{ v: 60, label: 'Every minute' },
]
const DURATIONS = [
	{ v: 1, label: '1 minute' }, { v: 5, label: '5 minutes' }, { v: 10, label: '10 minutes' },
	{ v: 30, label: '30 minutes' }, { v: 60, label: '1 hour' }, { v: 120, label: '2 hours' },
	{ v: 240, label: '4 hours' }, { v: 480, label: '8 hours' }, { v: 720, label: '12 hours' },
	{ v: 1440, label: '24 hours' },
]
const RESOLUTIONS = [
	{ v: 501, label: '501 points (coarse, smallest files)' },
	{ v: 1001, label: '1001 points' },
	{ v: 2001, label: '2001 points (fine)' },
]

function loadForm() {
	const base = { name: '', lo: '', hi: '', points: 1001, averages: 3, intervalS: 0, maxMinutes: 30, notes: '' }
	try {
		const saved = JSON.parse(localStorage.getItem(FORM_KEY) || 'null')
		if (saved && typeof saved === 'object') Object.assign(base, saved, { name: '', notes: '' })
	} catch {
		// Storage blocked: use defaults.
	}
	return base
}
const form = ref(loadForm())
watch(form, (f) => {
	try {
		localStorage.setItem(FORM_KEY, JSON.stringify({ ...f, name: '', notes: '' }))
	} catch {
		// Not saved; harmless.
	}
}, { deep: true })

// Links from the Waterfall and incidents prefill the band.
function applyQuery() {
	const lo = Number(route.query.lo)
	const hi = Number(route.query.hi)
	if (Number.isFinite(lo) && Number.isFinite(hi) && route.query.lo !== undefined) {
		form.value.lo = String(Math.min(lo, hi))
		form.value.hi = String(Math.max(lo, hi))
		form.value.name = route.query.name ? String(route.query.name) : ''
	}
}

const selectedId = ref(null)
const pendingSelect = ref(null)
const busy = ref(false)
const formError = ref('')
const message = ref('')
const lastCommandId = ref(null)
const editing = ref(null)
const editName = ref('')
const editNotes = ref('')

onMounted(() => {
	applyQuery()
	if (route.query.play) selectedId.value = String(route.query.play)
	store.startPolling(1000)
})
onBeforeUnmount(() => store.stopPolling())

watch(() => [route.query.lo, route.query.hi], applyQuery)
// ?t= (seconds into the recording) applies only to the recording the link
// opened; other recordings start at the beginning.
const startAt = ref(route.query.t !== undefined && Number.isFinite(Number(route.query.t)) ? Number(route.query.t) : null)
watch(selectedId, (v, old) => {
	const q = { ...route.query }
	delete q.lo
	delete q.hi
	delete q.name
	if (old !== null && old !== undefined) {
		delete q.t
		startAt.value = null
	}
	if (v) q.play = v
	else delete q.play
	router.replace({ query: q })
})
function onPosition(sec) {
	const q = { ...route.query }
	if (sec == null || !selectedId.value) delete q.t
	else q.t = String(sec)
	if (q.t !== route.query.t) router.replace({ query: q })
}

const selected = computed(() => store.recordings.find((r) => r.id === selectedId.value) || null)

watch(() => store.recordings, (list) => {
	if (pendingSelect.value && list.some((r) => r.id === pendingSelect.value)) {
		selectedId.value = pendingSelect.value
		pendingSelect.value = null
	}
	// If a recording is already running, show it.
	if (!selectedId.value && store.active && list.some((r) => r.id === store.active.id)) selectedId.value = store.active.id
	if (selectedId.value && !store.loading && !list.some((r) => r.id === selectedId.value) && !pendingSelect.value) selectedId.value = null
})

const rejectedMine = computed(() => (store.rejected && store.rejected.command_id === lastCommandId.value ? store.rejected : null))

const span = computed(() => Number(form.value.hi) - Number(form.value.lo))
const bandOk = computed(() => form.value.lo !== '' && form.value.hi !== '' && span.value > 0)
const est = computed(() => estimate({ points: form.value.points, intervalS: form.value.intervalS, maxMinutes: form.value.maxMinutes }))
const sharesAnalyzer = computed(() => form.value.intervalS >= (store.limits?.share_interval_s ?? 5))
const tooBig = computed(() => store.diskFree != null && est.value.bytes > store.diskFree * 0.9)

async function start() {
	formError.value = ''
	message.value = ''
	busy.value = true
	const f = form.value
	try {
		const data = await store.start({
			name: f.name.trim() || bandName(f.lo, f.hi),
			low_mhz: Number(f.lo), high_mhz: Number(f.hi),
			points: f.points, averages: f.averages, interval_s: f.intervalS, max_minutes: f.maxMinutes,
			notes: f.notes,
		})
		lastCommandId.value = data.command_id
		pendingSelect.value = data.id
		form.value.name = ''
		form.value.notes = ''
		message.value = 'Starting…'
		setTimeout(() => { if (message.value === 'Starting…') message.value = '' }, 4000)
	} catch (e) {
		formError.value = e.message
	} finally {
		busy.value = false
	}
}

async function stop() {
	if (!store.active) return
	busy.value = true
	try {
		await store.stop(store.active.id)
	} catch (e) {
		formError.value = e.message
	} finally {
		busy.value = false
	}
}

function beginEdit(r) {
	editing.value = r.id
	editName.value = r.name
	editNotes.value = r.notes || ''
}
async function saveEdit(r) {
	try {
		await store.update(r.id, { name: editName.value, notes: editNotes.value })
		editing.value = null
	} catch (e) {
		message.value = e.message
	}
}

async function remove(r) {
	if (!window.confirm(`Delete the recording "${r.name}" (${formatBytes(r.bytes)})? This cannot be undone.`)) return
	try {
		await store.remove(r.id)
		if (selectedId.value === r.id) selectedId.value = null
	} catch (e) {
		message.value = e.message
	}
}

function band(r) {
	return prefs.formatBand(r.low_mhz, r.high_mhz, r.high_mhz - r.low_mhz < 1 ? 3 : 1)
}
const totalBytes = computed(() => store.recordings.reduce((a, r) => a + (r.bytes || 0), 0))
const activeRate = computed(() => {
	const a = store.active
	return a && a.elapsed_s > 2 ? (a.rows / a.elapsed_s).toFixed(1) : null
})
</script>

<template>
	<DashboardContent title="Band Recorder">
		<div class="tools rec-page">
			<div v-if="!store.monitorOnline && !store.loading" class="banner bad">
				<icon list="fas" name="circle-exclamation" />
				<span>The spectrum monitor service isn't running, so nothing can be recorded. Close this app and start it again with <code>START.bat</code>.</span>
			</div>
			<div v-if="store.error" class="banner bad"><icon list="fas" name="circle-exclamation" /><span>{{ store.error }}</span></div>

			<div class="top">
				<!-- Recording now -->
				<div v-if="store.active" class="card live">
					<h2><span class="rec-dot" /> Recording: {{ store.active.name }}</h2>
					<div class="stats">
						<div><small>Band</small>{{ band(store.active) }}</div>
						<div><small>Elapsed</small>{{ formatDuration(store.active.elapsed_s) }} of {{ formatDuration(store.active.max_minutes * 60) }}</div>
						<div><small>Sweeps</small>{{ store.active.rows }}<template v-if="activeRate"> ({{ activeRate }}/s)</template></div>
						<div><small>Size</small>{{ formatBytes(store.active.bytes) }}</div>
					</div>
					<div class="progress"><div :style="{ width: Math.min(100, (store.active.elapsed_s / (store.active.max_minutes * 60)) * 100) + '%' }" /></div>
					<p v-if="store.active.paused" class="warn"><icon list="fas" name="pause" /> Paused: {{ store.active.paused }}. It carries on when that finishes.</p>
					<p v-if="store.active.error" class="error">Analyzer error, retrying: {{ store.active.error }}</p>
					<p class="hint">
						It keeps recording if you close this page. Stops by itself after the set time.
						<template v-if="store.active.fast"> The Waterfall focus view and the signal analyzer are paused until it ends.</template>
					</p>
					<div class="btns">
						<button v-if="selectedId !== store.active.id" class="isr-btn sm" @click="selectedId = store.active.id"><icon list="fas" name="eye" /> Watch</button>
						<button class="isr-btn sm danger" :disabled="busy" @click="stop"><icon list="fas" name="stop" /> Stop recording</button>
					</div>
				</div>

				<!-- New recording -->
				<div v-else class="card">
					<h2><icon list="fas" name="circle-dot" /> New recording</h2>
					<div class="grid">
						<label>From (MHz)<input v-model="form.lo" type="number" step="any" placeholder="e.g. 902" /></label>
						<label>To (MHz)<input v-model="form.hi" type="number" step="any" placeholder="e.g. 928" /></label>
						<label>Name<input v-model="form.name" type="text" maxlength="80" :placeholder="bandOk ? bandName(form.lo, form.hi) : 'Optional'" /></label>
						<label>Resolution
							<select v-model.number="form.points"><option v-for="r in RESOLUTIONS" :key="r.v" :value="r.v">{{ r.label }}</option></select>
							<small v-if="bandOk">{{ ((span / (form.points - 1)) * 1000).toFixed(span / (form.points - 1) < 0.01 ? 2 : 1) }} kHz between points</small>
						</label>
						<label>Averages per sweep
							<input v-model.number="form.averages" type="number" min="1" :max="store.limits?.max_averages || 10" />
							<small>More = quieter, slower</small>
						</label>
						<label>Sweep
							<select v-model.number="form.intervalS"><option v-for="r in RATES" :key="r.v" :value="r.v">{{ r.label }}</option></select>
						</label>
						<label>Stop after
							<select v-model.number="form.maxMinutes"><option v-for="d in DURATIONS" :key="d.v" :value="d.v">{{ d.label }}</option></select>
						</label>
						<label class="wide">Notes<input v-model="form.notes" type="text" maxlength="1000" placeholder="Optional" /></label>
					</div>
					<p class="hint">
						About {{ formatBytes(est.bytes) }} if it runs the full time (~{{ est.rate < 1 ? est.rate.toFixed(2) : est.rate.toFixed(0) }} sweeps/s).
						<template v-if="sharesAnalyzer"> The Waterfall focus view and the signal analyzer keep working in between sweeps.</template>
						<template v-else> While it runs, the Waterfall focus view and the signal analyzer pause; incident detection keeps running.</template>
					</p>
					<p v-if="tooBig" class="warn">That may not fit: {{ formatBytes(store.diskFree) }} free on this disk.</p>
					<div class="btns">
						<span v-if="formError" class="error">{{ formError }}</span>
						<span v-else-if="rejectedMine" class="error">The monitor refused it: {{ rejectedMine.message }}</span>
						<span v-else-if="message" class="ok">{{ message }}</span>
						<button class="isr-btn sm primary" :disabled="busy || !bandOk || !store.monitorOnline" @click="start">
							<icon list="fas" name="circle-dot" /> Start recording
						</button>
					</div>
				</div>

				<!-- Library -->
				<div class="card library">
					<h2>
						<icon list="fas" name="folder-open" /> Recordings
						<small class="sub">{{ store.recordings.length }} · {{ formatBytes(totalBytes) }}<template v-if="store.diskFree != null"> · {{ formatBytes(store.diskFree) }} free</template></small>
					</h2>
					<p v-if="store.last && !store.active" class="hint">Last recording ended: {{ store.last.reason }}.</p>
					<div v-if="!store.recordings.length" class="hint empty-lib">
						{{ store.loading ? 'Loading…' : 'Nothing recorded yet. Pick a band on the left and press Start, or use "Record this band" on the Waterfall or an incident.' }}
					</div>
					<div v-else class="table-wrap">
						<table>
							<thead>
								<tr><th>Name</th><th>Band</th><th>Started</th><th>Length</th><th>Size</th><th></th></tr>
							</thead>
							<tbody>
								<template v-for="r in store.recordings" :key="r.id">
									<tr :class="{ sel: r.id === selectedId }" @click="selectedId = r.id">
										<td class="name">
											<span v-if="r.active" class="rec-tag">REC</span>
											<span :title="r.notes || ''">{{ r.name }}</span>
										</td>
										<td>{{ band(r) }}</td>
										<td>{{ prefs.formatTime(new Date(r.started_epoch * 1000)) }}</td>
										<td :title="r.end_reason || 'Still recording'">{{ formatDuration(r.duration_s) }} <small>({{ r.rows }})</small></td>
										<td>{{ formatBytes(r.bytes) }}</td>
										<td class="acts" @click.stop>
											<button class="icon-btn" title="Play" @click="selectedId = r.id"><icon list="fas" name="play" /></button>
											<button class="icon-btn" title="Rename / notes" @click="beginEdit(r)"><icon list="fas" name="pen" /></button>
											<a v-if="r.rows" class="icon-btn" :href="store.csvUrl(r.id)" title="Download as CSV (one line per sweep, one column per frequency)"><icon list="fas" name="file-csv" /></a>
											<button class="icon-btn" :disabled="r.active" :title="r.active ? 'Stop it first' : 'Delete'" @click="remove(r)"><icon list="fas" name="trash" /></button>
										</td>
									</tr>
									<tr v-if="editing === r.id" class="edit" @click.stop>
										<td colspan="6">
											<input v-model="editName" type="text" maxlength="80" placeholder="Name" @keyup.enter="saveEdit(r)" @keyup.esc="editing = null" />
											<input v-model="editNotes" type="text" maxlength="1000" placeholder="Notes" @keyup.enter="saveEdit(r)" @keyup.esc="editing = null" />
											<button class="isr-btn sm primary" @click="saveEdit(r)">Save</button>
											<button class="isr-btn sm" @click="editing = null">Cancel</button>
										</td>
									</tr>
								</template>
							</tbody>
						</table>
					</div>
				</div>
			</div>

			<div v-if="selected" class="card player-card">
				<h2>
					<icon list="fas" :name="selected.active ? 'circle-dot' : 'play'" /> {{ selected.name }}
					<small class="sub">{{ band(selected) }} · {{ prefs.formatTime(new Date(selected.started_epoch * 1000)) }}<template v-if="selected.end_reason"> · {{ selected.end_reason }}</template></small>
					<button class="icon-btn close" aria-label="Close player" @click="selectedId = null"><icon list="far" name="times" /></button>
				</h2>
				<p v-if="selected.notes" class="hint">{{ selected.notes }}</p>
				<RecordingPlayer :recording="selected" :start-at="startAt" @position="onPosition" />
			</div>
			<div v-else-if="store.recordings.length" class="pick">Pick a recording to play it back.</div>
		</div>
	</DashboardContent>
</template>

<style scoped>
.rec-page {
	display: flex;
	flex-direction: column;
	gap: 1rem;
	flex: 1;
	min-height: 0;
	overflow-y: auto;
	padding-bottom: 1rem;
}
.top { display: grid; grid-template-columns: minmax(340px, 1fr) minmax(400px, 1.4fr); gap: 1rem; align-items: start; }
.card.live { border-color: rgba(255, 47, 32, 0.55); }
td { white-space: nowrap; }
.player-card { min-height: 640px; }
h2 .close { margin-left: auto; }
.stats { display: grid; grid-template-columns: repeat(auto-fill, minmax(130px, 1fr)); gap: 0.5rem; font-variant-numeric: tabular-nums; color: var(--color-text-primary); }
.stats small { display: block; font-size: 0.75rem; color: var(--color-text-muted); text-transform: uppercase; letter-spacing: 0.4px; }
.progress { height: 6px; border-radius: 3px; background: rgba(255, 255, 255, 0.08); overflow: hidden; }
.progress div { height: 100%; background: #ff2f20; transition: width 0.5s; }
.rec-dot { width: 12px; height: 12px; border-radius: 50%; background: #ff2f20; animation: blink 1.2s infinite; }
@keyframes blink { 50% { opacity: 0.3; } }
.rec-tag { font-size: 0.68rem; font-weight: 700; color: #fff; background: #ff2f20; border-radius: 3px; padding: 0 5px; margin-right: 0.35rem; }

.library .table-wrap { max-height: 300px; overflow: auto; }
.empty-lib { padding: 1rem 0; }
td small { color: var(--color-text-muted); }
td.name { color: var(--color-text-primary); max-width: 220px; overflow: hidden; text-overflow: ellipsis; }
tbody tr { cursor: pointer; }
tbody tr:hover td { background: rgba(33, 177, 243, 0.04); }
tr.sel td { background: #142431; }
tr.edit td { display: flex; gap: 0.4rem; align-items: center; background: rgba(255, 255, 255, 0.03); }
tr.edit { display: table-row; }
td.acts { text-align: right; white-space: nowrap; }
.pick { color: var(--color-text-muted); text-align: center; padding: 2rem; }


@media (max-width: 1100px) {
	.top { grid-template-columns: 1fr; }
}
</style>

