<script setup>
// Incidents: list of detected unauthorized signals with severity, acknowledge and
// close actions. Data and actions come from incidentsStore (/api); prefsStore
// holds display preferences. The open/all/closed filter is saved in localStorage.
import { computed, ref, watch } from 'vue'
import DashboardContent from '@/components/dashboard/DashboardContent.vue'
import Metric from '@/components/Metric.vue'
import { useIncidentsStore } from '@/stores/incidentsStore'
import { usePrefsStore } from '@/stores/prefsStore'
import TracePlot from '@/components/analysis/TracePlot.vue'
import { identifySignal } from '@/utils/identify'

const store = useIncidentsStore()
const prefs = usePrefsStore()
// Filter: open | all | closed. Saved per browser.
const FILTER_KEY = 'rfdemo.incidents.filter'
const FILTERS = ['open', 'closed', 'all']
function loadFilter() {
	try {
		const saved = localStorage.getItem(FILTER_KEY)
		return FILTERS.includes(saved) ? saved : 'open'
	} catch {
		return 'open'	// private window / storage blocked
	}
}
const filter = ref(loadFilter())
watch(filter, (v) => {
	try { localStorage.setItem(FILTER_KEY, v) } catch { /* private window */ }
})
const expanded = ref(null)
const actionError = ref('')

const counts = computed(() => {
	const c = { active: 0, acknowledged: 0, closed: 0 }
	for (const i of store.incidents) c[i.status] = (c[i.status] || 0) + 1
	return c
})

const shown = computed(() => store.incidents.filter((i) =>
	filter.value === 'all' ? true : filter.value === 'closed' ? i.status === 'closed' : i.status !== 'closed'))

function when(iso) {
	return prefs.formatTime(iso)
}

function bandOf(i) {
	const t = i.track || {}
	if (t.hopping) return prefs.formatBand(t.low_mhz, t.high_mhz)
	return prefs.formatFreq(t.center_mhz)
}

function waterfallLink(i) {
	const t = i.track || {}
	if (t.low_mhz == null || t.high_mhz == null) return null
	const pad = Math.max(1, (t.high_mhz - t.low_mhz) * 0.5)
	return { path: '/waterfall', query: { lo: (t.low_mhz - pad).toFixed(3), hi: (t.high_mhz + pad).toFixed(3) } }
}

// "Looks like" from where the signal sits and how wide it is.
function guessFor(i) {
	const t = i.track || {}
	if (t.center_mhz == null || t.kind === 'carrier') return null
	const bw = t.kind === 'mask' ? null : t.bandwidth_mhz
	return identifySignal({ centerMhz: t.kind === 'mask' && i.source?.worst_mhz ? i.source.worst_mhz : t.center_mhz, bwMhz: bw, hopping: !!t.hopping })[0] || null
}

// Opens the Recordings form prefilled with the incident's band plus margin.
function recordLink(i) {
	const t = i.track || {}
	if (t.low_mhz == null || t.high_mhz == null) return null
	const pad = Math.max(0.5, (t.high_mhz - t.low_mhz) * 0.5)
	return { path: '/recordings', query: { lo: (t.low_mhz - pad).toFixed(3), hi: (t.high_mhz + pad).toFixed(3), name: `Incident #${i.id}` } }
}

async function act(i, status) {
	actionError.value = ''
	try {
		await store.setStatus(i.id, status)
	} catch (e) {
		actionError.value = e.message
	}
}

const SEVERITIES = ['low', 'medium', 'high', 'critical']

async function changeSeverity(i, event) {
	const severity = event.target.value
	actionError.value = ''
	try {
		await store.setSeverity(i.id, severity)
	} catch (e) {
		event.target.value = i.severity		// put the dropdown back
		actionError.value = e.message
	}
}

async function clearClosed() {
	if (!window.confirm('Remove all closed incidents from the list?')) return
	actionError.value = ''
	try {
		await store.clear(false)
	} catch (e) {
		actionError.value = e.message
	}
}

async function clearAll() {
	if (!window.confirm('Remove EVERY incident, including open ones? Use this for a clean slate before a demo.')) return
	actionError.value = ''
	try {
		await store.clear(true)
	} catch (e) {
		actionError.value = e.message
	}
}
</script>

<template>
	<DashboardContent title="Incidents">
		<div class="incidents-page">
			<div v-if="store.errored" class="banner bad">
				<icon list="fas" name="circle-exclamation" /><span>Can't load incidents: {{ store.errorMessage }}</span>
			</div>
			<div v-if="actionError" class="banner bad">
				<icon list="fas" name="circle-exclamation" /><span>{{ actionError }}</span>
			</div>

			<div class="metrics">
				<Metric title="Active" iconList="fas" iconName="bell" :value="counts.active">
					<template #subtitle>Not yet acknowledged</template>
				</Metric>
				<Metric title="Acknowledged" iconList="fas" iconName="eye" :value="counts.acknowledged">
					<template #subtitle>Being looked at</template>
				</Metric>
				<Metric title="Closed" iconList="fas" iconName="check" :value="counts.closed">
					<template #subtitle>Resolved</template>
				</Metric>
				<div class="actions">
					<div class="seg">
						<button :class="{ on: filter === 'open' }" @click="filter = 'open'">Open</button>
						<button :class="{ on: filter === 'closed' }" @click="filter = 'closed'">Closed</button>
						<button :class="{ on: filter === 'all' }" @click="filter = 'all'">All</button>
					</div>
					<button class="isr-btn" :disabled="!counts.closed" @click="clearClosed">
						<icon list="fas" name="broom" /> Clear closed
					</button>
					<button class="isr-btn" :disabled="!store.incidents.length" @click="clearAll">
						<icon list="fas" name="trash" /> Clear all
					</button>
				</div>
			</div>

			<div class="panel">
				<table v-if="shown.length">
					<thead>
						<tr>
							<th>#</th><th>Incident</th><th>Frequency</th><th>Peak</th><th>Severity</th>
							<th>First seen</th><th>Status</th><th></th>
						</tr>
					</thead>
					<tbody>
						<template v-for="i in shown" :key="i.id">
							<tr :class="i.status" @click="expanded = expanded === i.id ? null : i.id">
								<td>{{ i.id }}</td>
								<td class="title">
									<icon list="fas" :name="expanded === i.id ? 'chevron-down' : 'chevron-right'" />
									{{ i.title }}
									<span v-if="i.track?.hopping" class="tag hop">Hopping</span>
								</td>
								<td>{{ bandOf(i) }}</td>
								<td>{{ i.track?.peak_dbm != null ? `${i.track.peak_dbm.toFixed(1)} dBm` : '—' }}</td>
								<td @click.stop>
									<select
										class="tag sev-select"
										:class="i.severity"
										:value="i.severity"
										title="Change severity"
										@change="changeSeverity(i, $event)"
									>
										<option v-for="s in SEVERITIES" :key="s" :value="s">{{ s }}</option>
									</select>
								</td>
								<td>{{ when(i.timestamp) }}</td>
								<td><span class="tag" :class="'st-' + i.status">{{ i.status }}</span></td>
								<td class="tools" @click.stop>
									<RouterLink v-if="waterfallLink(i)" :to="waterfallLink(i)" class="icon-btn" title="View in waterfall">
										<icon list="fas" name="water" />
									</RouterLink>
									<RouterLink v-if="recordLink(i)" :to="recordLink(i)" class="icon-btn" title="Record this band">
										<icon list="fas" name="circle-dot" />
									</RouterLink>
									<button v-if="i.status === 'active'" class="isr-btn sm" @click="act(i, 'acknowledged')">Acknowledge</button>
									<button v-if="i.status !== 'closed'" class="isr-btn sm" @click="act(i, 'closed')">Close</button>
									<button v-else class="isr-btn sm" @click="act(i, 'active')">Reopen</button>
								</td>
							</tr>
							<tr v-if="expanded === i.id" class="detail">
								<td></td>
								<td colspan="7">
									<pre>{{ i.description }}</pre>
									<p v-if="guessFor(i)" class="muted"><icon list="fas" name="lightbulb" /> Looks like: <b>{{ guessFor(i).name }}</b> ({{ guessFor(i).confidence }}, {{ guessFor(i).why }})</p>
									<div v-if="i.snapshot" class="snap">
										<TracePlot :traces="[{ trace: i.snapshot, label: 'At breach', color: '#21b1f3' }]"
											:lines="i.limit ? [{ points: i.limit, color: '#ef4444', label: 'Limit' }] : []"
											:markers="i.source?.worst_mhz ? [{ mhz: i.source.worst_mhz, color: '#fbbf24', label: 'Worst' }] : []" :height="180" />
									</div>
									<p class="muted">
										Site: {{ i.location }} · analyzer {{ i.analyzer_host }}
										<template v-if="i.acknowledged_at"> · acknowledged {{ when(i.acknowledged_at) }} by {{ i.acknowledged_by }}</template>
										<template v-if="i.closed_at"> · closed {{ when(i.closed_at) }} by {{ i.closed_by }}</template>
										<template v-if="i.severity_changed_at"> · severity set {{ when(i.severity_changed_at) }} by {{ i.severity_changed_by }}</template>
									</p>
								</td>
							</tr>
						</template>
					</tbody>
				</table>
				<p v-else-if="store.loading" class="empty">Loading…</p>
				<p v-else class="empty">
					{{ filter === 'closed' ? 'No closed incidents.' : 'No incidents. A signal that stays above the learned baseline long enough is registered here.' }}
				</p>
			</div>
		</div>
	</DashboardContent>
</template>

<style scoped>
.snap { max-width: 760px; margin: 0.4rem 0; }
.incidents-page {
	width: 100%;
	display: flex;
	flex-direction: column;
	gap: 1rem;
	min-height: 0;
}

.banner {
	display: flex;
	gap: 0.6rem;
	align-items: center;
	padding: 0.6rem 0.9rem;
	border-radius: 8px;
	font-size: 0.95rem;
}

.banner.bad {
	background: rgba(255, 47, 32, 0.12);
	border: 1px solid rgba(255, 47, 32, 0.4);
	color: #ffb3ad;
}

.metrics {
	display: flex;
	flex-wrap: wrap;
	gap: 1rem;
	align-items: stretch;
}

.actions {
	margin-left: auto;
	display: flex;
	gap: 0.5rem;
	align-items: center;
	flex-wrap: wrap;
}

.seg {
	display: inline-flex;
	border: 1px solid #5a5a5a;
	border-radius: 8px;
	overflow: hidden;
}

.seg button {
	background: rgba(64, 64, 64, 0.8);
	color: #ddd;
	border: none;
	padding: 6px 14px;
	font-weight: 600;
	cursor: pointer;
}

.seg button.on {
	background: #142431;
	color: #21b1f3;
}

.panel {
	background: var(--color-bg-elevated);
	border: 1px solid var(--color-border-subtle);
	border-radius: 10px;
	padding: 0.75rem;
	overflow: auto;
}

table {
	width: 100%;
	border-collapse: collapse;
	font-size: 0.95rem;
	color: var(--color-text-primary);
}

th {
	text-align: left;
	font-size: 0.8rem;
	text-transform: uppercase;
	letter-spacing: 0.5px;
	color: var(--color-text-muted);
	padding: 0.4rem 0.6rem;
	border-bottom: 1px solid var(--color-border-subtle);
}

td {
	padding: 0.5rem 0.6rem;
	border-bottom: 1px solid var(--color-border-subtle);
	vertical-align: middle;
}

tbody tr:not(.detail) {
	cursor: pointer;
}

tbody tr:not(.detail):hover {
	background: rgba(33, 177, 243, 0.05);
}

tr.closed td {
	color: var(--color-text-muted);
}

td.title {
	font-weight: 600;
}

td.tools {
	white-space: nowrap;
	text-align: right;
}

td.tools > * {
	margin-left: 0.35rem;
}

tr.detail pre {
	white-space: pre-wrap;
	font-family: inherit;
	margin: 0 0 0.4rem;
	color: var(--color-text-secondary);
}

.muted {
	color: var(--color-text-muted);
	font-size: 0.85rem;
	margin: 0;
}

.empty {
	color: var(--color-text-muted);
	margin: 1rem 0.5rem;
}

.tag {
	display: inline-block;
	padding: 1px 8px;
	border-radius: 10px;
	font-size: 0.75rem;
	font-weight: 700;
	text-transform: uppercase;
	letter-spacing: 0.5px;
	background: rgba(255, 255, 255, 0.08);
	color: #ddd;
}

.sev-select {
	border: 1px solid transparent;
	cursor: pointer;
	font-family: inherit;
	padding-right: 4px;
}
.sev-select:hover,
.sev-select:focus {
	border-color: rgba(255, 255, 255, 0.25);
	outline: none;
}
.sev-select option {
	background: #2a2a2a;
	color: #ddd;
	text-transform: uppercase;
}
.tag.hop { background: rgba(33, 177, 243, 0.15); color: #21b1f3; margin-left: 0.4rem; }
.tag.low { background: rgba(238, 255, 0, 0.15); color: #eeff00; }
.tag.medium { background: rgba(245, 158, 11, 0.15); color: #f59e0b; }
.tag.high, .tag.critical { background: rgba(255, 47, 32, 0.15); color: #ff6a5e; }
.tag.st-active { background: rgba(255, 47, 32, 0.2); color: #ff6a5e; }
.tag.st-acknowledged { background: rgba(245, 158, 11, 0.15); color: #f59e0b; }
.tag.st-closed { background: rgba(76, 175, 80, 0.15); color: #81c784; }

.isr-btn {
	padding: 8px 18px;
	color: #fff;
	border: 1px solid #5a5a5a;
	border-radius: 8px;
	font-weight: 600;
	cursor: pointer;
	background: rgba(64, 64, 64, 0.8);
}

.isr-btn.sm {
	padding: 4px 12px;
	font-size: 0.85rem;
}

.isr-btn:hover:not(:disabled) {
	border-color: var(--color-accent);
}

.isr-btn:disabled {
	opacity: 0.5;
	cursor: not-allowed;
}

.icon-btn {
	color: var(--color-text-muted);
	padding: 0.25rem 0.4rem;
}

.icon-btn:hover {
	color: #21b1f3;
}
</style>
