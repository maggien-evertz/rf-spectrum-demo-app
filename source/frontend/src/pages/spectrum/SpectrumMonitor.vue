<script setup>
// RF Spectrum page: live spectrum chart, detected signals and incident lists, and
// monitor status. spectrumStore polls the monitor API; prefsStore holds display
// options. localStorage: rfdemo.spectrum.view (CFAR line, lower-panel list).
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import DashboardContent from '@/components/dashboard/DashboardContent.vue'
import Metric from '@/components/Metric.vue'
import SpectrumChart from '@/components/spectrum/SpectrumChart.vue'
import { useSpectrumStore } from '@/stores/spectrumStore'
import { usePrefsStore } from '@/stores/prefsStore'

const store = useSpectrumStore()
const prefs = usePrefsStore()
const actionError = ref('')
const relearning = ref(false)
const now = ref(Date.now())
let clock = null

onMounted(() => {
	// The monitor sweeps back to back (~0.55 s each) while idle; 0.25 s polling
	// shows each sweep almost as it lands. Polls with nothing new return a tiny
	// `unchanged` reply (spectrumStore `since`).
	store.startPolling(250)
	clock = setInterval(() => { now.value = Date.now() }, 1000)
})
onBeforeUnmount(() => {
	store.stopPolling()
	clearInterval(clock)
})

const s = computed(() => store.state)

const STATUS = {
	monitoring: { label: 'Monitoring', tone: 'ok' },
	learning: { label: 'Learning baseline', tone: 'info' },
	connecting: { label: 'Connecting to analyzer', tone: 'info' },
	error: { label: 'Analyzer unreachable', tone: 'bad' },
	disabled: { label: 'Disabled', tone: 'muted' },
	stopped: { label: 'Monitor stopped', tone: 'bad' },
	offline: { label: 'Monitor offline', tone: 'bad' },
}
const statusInfo = computed(() => STATUS[store.status] || STATUS.offline)

const active = computed(() => s.value?.active || [])
const cfar = computed(() => s.value?.cfar || null)
const cfarSignals = computed(() => cfar.value?.signals || [])

// View choices: CFAR line on the chart, list shown in the lower panel.
const VIEW_KEY = 'rfdemo.spectrum.view'
const view = ref({ showCfar: true, list: 'anomalies', zoom: null })
try { Object.assign(view.value, JSON.parse(localStorage.getItem(VIEW_KEY) || '{}')) } catch { /* defaults */ }
watch(view, (v) => { try { localStorage.setItem(VIEW_KEY, JSON.stringify(v)) } catch { /* not remembered */ } }, { deep: true })
// Chart zoom (frequency span in MHz). Drag on the chart, or the buttons below.
const fullSpan = computed(() => {
	const t = s.value?.trace
	return t ? { lo: t.start_mhz, hi: t.stop_mhz, step: t.step_mhz || 0.001 } : null
})
const zoomed = computed(() => !!view.value.zoom)
function zoomBy(factor) {
	const f = fullSpan.value
	if (!f) return
	const z = view.value.zoom || f
	const span = Math.min(f.hi - f.lo, Math.max(8 * f.step, (z.hi - z.lo) * factor))
	let lo = (z.lo + z.hi) / 2 - span / 2
	lo = Math.min(Math.max(lo, f.lo), f.hi - span)
	const hi = lo + span
	view.value.zoom = lo <= f.lo && hi >= f.hi ? null : { lo, hi }
}
function resetZoom() {
	view.value.zoom = null
}
const zoomLabel = computed(() => {
	const z = view.value.zoom
	if (!z) return ''
	const d = z.hi - z.lo > 10 ? 1 : 3
	return `${z.lo.toFixed(d)} – ${z.hi.toFixed(d)} MHz`
})
function bandLink(x) {
	const pad = Math.max(1, (x.high_mhz - x.low_mhz) * 0.5)
	return { path: '/waterfall', query: { lo: (x.low_mhz - pad).toFixed(3), hi: (x.high_mhz + pad).toFixed(3) } }
}
const pending = computed(() => s.value?.pending || [])
const history = computed(() => [...(s.value?.history || [])].reverse().slice(0, 100))

const learningPct = computed(() => {
	const l = s.value?.learning
	return l ? Math.min(100, Math.round((100 * l.collected) / l.target)) : null
})

const learningEta = computed(() => {
	const l = s.value?.learning
	const interval = store.config?.scan?.interval_s
	if (!l || !interval) return ''
	return formatDuration((l.target - l.collected) * interval * 1000)
})

function formatDuration(ms) {
	const sec = Math.max(0, Math.round(ms / 1000))
	if (sec < 60) return `${sec}s`
	const m = Math.floor(sec / 60)
	if (m < 60) return `${m}m ${String(sec % 60).padStart(2, '0')}s`
	return `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, '0')}m`
}

function ago(iso) {
	if (!iso) return '—'
	return `${formatDuration(now.value - new Date(iso).getTime())} ago`
}

function clockTime(iso) {
	return prefs.formatTime(iso)
}

// A hopper has no single frequency; name the band it moves across.
function freq(t) {
	return t.hopping ? prefs.formatBand(t.low_mhz, t.high_mhz) : prefs.formatFreq(t.center_mhz)
}

// Waterfall deep link with context on either side of the signal.
function waterfallLink(t) {
	const pad = Math.max(1, (t.high_mhz - t.low_mhz) * 0.5)
	return { path: '/waterfall', query: { lo: (t.low_mhz - pad).toFixed(3), hi: (t.high_mhz + pad).toFixed(3) } }
}

function progressTitle(t) {
	const base = `${t.hits}/${t.window} sweeps, consistent for ${Math.round(t.consistent_for_s)} of ${t.required_s} s`
	return t.in_grace ? `${base} — briefly below the hit ratio; holding progress during the dropout grace` : base
}

function progress(t) {
	const hitPart = Math.min(1, t.hits / t.hits_needed)
	const timePart = t.required_s > 0 ? Math.min(1, t.consistent_for_s / t.required_s) : 1
	return Math.round(100 * Math.min(hitPart, timePart))
}

const EVENT_TEXT = {
	confirmed: (e) => (e.track.alert_suppressed
		? `Anomaly re-registered at ${freq(e.track)} (incident suppressed: cooldown)`
		: `Anomaly registered at ${freq(e.track)}, ${e.track.peak_dbm} dBm (+${e.track.excess_db} dB)${e.alert_id ? ` — incident #${e.alert_id}` : ''}`),
	cleared: (e) => `Anomaly at ${freq(e.track)} cleared`,
	baseline_started: (e) => `Learning a new baseline (${e.reason})`,
	baseline_learned: (e) => `Baseline learned from ${e.sweeps} sweeps, noise floor ${e.noise_floor_dbm} dBm`,
	equipment_test: (e) => `Equipment test ${e.verdict.toUpperCase()}: ${e.equipment || 'transmitter'} at ${e.frequency_mhz} MHz`,
	mask_breach: (e) => `Limit mask "${e.mask}" exceeded at ${Number(e.worst_mhz).toFixed(3)} MHz (${e.margin_db > 0 ? '+' : ''}${e.margin_db} dB)`,
	mask_cleared: (e) => `Limit mask "${e.mask}" back within its limit`,
	carrier_alarm: (e) => `Carrier "${e.carrier}": ${e.why}`,
	carrier_ok: (e) => `Carrier "${e.carrier}" back to normal`,
}

// During an equipment test its bands are ignored by detection, so the radio
// under test raises no unauthorized-signal incident; show that.
const testInProgress = computed(() => {
	const t = s.value?.equipment_test
	return t && t.ignore_ranges_mhz?.length ? t : null
})
function eventText(e) {
	return (EVENT_TEXT[e.type] || ((x) => x.type))(e)
}

const clearing = ref(false)
async function clearLog() {
	if (!window.confirm('Clear the event log? This cannot be undone.')) return
	clearing.value = true
	actionError.value = ''
	try {
		await store.clearHistory()
		// The monitor empties it on its next step (under a second).
		setTimeout(() => { clearing.value = false }, 1500)
	} catch (e) {
		actionError.value = e.message
		clearing.value = false
	}
}

async function relearn() {
	const ok = window.confirm(
		'Relearn the baseline now?\n\nMonitoring pauses while the analyzer collects new reference sweeps. '
		+ 'Make sure no unauthorized transmitters are on the air, or they will be learned as normal.',
	)
	if (!ok) return
	actionError.value = ''
	relearning.value = true
	try {
		await store.requestBaseline()
	} catch (e) {
		actionError.value = e.message
	} finally {
		relearning.value = false
	}
}
</script>

<template>
	<DashboardContent title="RF Spectrum Monitor">
		<template #toolbar>
			<span class="status-pill" :class="statusInfo.tone">
				<span class="dot"></span>{{ statusInfo.label }}
			</span>
		</template>

		<div class="spectrum-page">
			<div v-if="!store.monitorOnline && !store.loading" class="banner bad">
				<icon list="fas" name="circle-exclamation" />
				<span>
					The spectrum monitor service isn't running, so nothing is being swept.
					Close this app and start it again with <code>START.bat</code>.
				</span>
			</div>
			<div v-else-if="s?.status === 'error'" class="banner bad">
				<icon list="fas" name="plug-circle-xmark" />
				<span>{{ s.error }}</span>
			</div>
			<div v-if="testInProgress" class="banner info">
				<icon list="fas" name="tower-broadcast" />
				<span>
					Equipment test {{ testInProgress.active ? 'in progress' : 'just finished' }} — anomaly detection is ignoring
					{{ testInProgress.ignore_ranges_mhz.map(([lo, hi]) => `${lo.toFixed(3)}–${hi.toFixed(3)} MHz`).join(', ') }}.
					<RouterLink to="/rf-test">Open Equipment Test</RouterLink>
				</span>
			</div>
			<div v-if="actionError" class="banner bad">
				<icon list="fas" name="circle-exclamation" /><span>{{ actionError }}</span>
			</div>

			<div class="metrics">
				<Metric title="Analyzer" iconList="fas" iconName="satellite-dish" :value="store.config?.host || '—'">
					<template #subtitle>
						{{ s?.trace ? `${s.trace.start_mhz.toFixed(1)}–${s.trace.stop_mhz.toFixed(0)} MHz · ${s.trace.bins} bins` : 'no sweep yet' }}
					</template>
				</Metric>
				<Metric title="Baseline" iconList="fas" iconName="chart-area">
					<template #value>
						<span v-if="learningPct !== null">{{ learningPct }}%</span>
						<span v-else-if="s?.baseline">{{ s.baseline.noise_floor_dbm }} dBm</span>
						<span v-else>—</span>
					</template>
					<template #subtitle>
						<span v-if="learningPct !== null">Learning · ~{{ learningEta }} left</span>
						<span v-else-if="s?.baseline">Noise floor · learned {{ ago(s.baseline.created_at) }}</span>
						<span v-else>Not learned</span>
					</template>
				</Metric>
				<Metric title="Signals (CFAR)" iconList="fas" iconName="signal" :value="cfar ? cfar.count : '—'">
					<template #subtitle>{{ cfar ? `${cfar.baseline_compared ? `${cfar.new} New · ` : ''}${cfar.occupied_pct}% of Span Occupied` : 'CFAR Off or No Sweep' }}</template>
				</Metric>
				<Metric title="Registered" iconList="fas" iconName="triangle-exclamation" :value="active.length">
					<template #subtitle>Persistent anomalies</template>
				</Metric>
				<Metric title="Watching" iconList="fas" iconName="eye" :value="pending.length">
					<template #subtitle>Candidates not yet persistent</template>
				</Metric>
				<Metric title="Last sweep" iconList="fas" iconName="clock" :value="s?.trace ? ago(s.trace.at) : '—'">
					<template #subtitle>{{ s?.analyzer?.sweep_ms != null ? `${s.analyzer.sweep_ms} ms per sweep` : '' }}</template>
				</Metric>
				<div class="actions">
					<button class="isr-btn" :disabled="relearning || !store.monitorOnline" @click="relearn">
						<icon list="fas" name="rotate" /> Relearn baseline
					</button>
					<RouterLink class="isr-btn" :to="{ path: '/settings', query: { section: 'spectrum' } }">
						<icon list="fas" name="sliders" /> Settings
					</RouterLink>
				</div>
			</div>

			<div class="panel chart-panel">
				<div v-if="learningPct !== null" class="learning-bar" :style="{ width: learningPct + '%' }"></div>
				<div class="chart-tools">
					<span v-if="zoomed" class="zoom-label">{{ zoomLabel }}</span>
					<RouterLink v-if="zoomed" class="zoom-btn" :to="{ path: '/waterfall', query: { lo: view.zoom.lo.toFixed(3), hi: view.zoom.hi.toFixed(3) } }" title="Open this range in the Waterfall at full resolution">
						<icon list="fas" name="water" />
					</RouterLink>
					<button class="zoom-btn" :disabled="!fullSpan" title="Zoom In (or drag across the chart)" @click="zoomBy(0.5)">
						<icon list="fas" name="magnifying-glass-plus" />
					</button>
					<button class="zoom-btn" :disabled="!zoomed" title="Zoom Out" @click="zoomBy(2)">
						<icon list="fas" name="magnifying-glass-minus" />
					</button>
					<button class="zoom-btn reset" :disabled="!zoomed" title="Show the full band" @click="resetZoom">
						<icon list="fas" name="expand" /> Reset Zoom
					</button>
					<label v-if="s?.trace?.cfar" class="cfar-toggle" title="Detection threshold that follows the local noise floor">
						<input v-model="view.showCfar" type="checkbox" /> CFAR Threshold
					</label>
				</div>
				<SpectrumChart :trace="s?.trace" :active="active" :pending="pending" :show-cfar="view.showCfar" :zoom="view.zoom" @zoom="(z) => (view.zoom = z)" />
			</div>

			<div class="lower">
				<div class="panel">
					<h2 class="tabs">
						<button :class="{ on: view.list === 'anomalies' }" @click="view.list = 'anomalies'">Anomalies ({{ active.length + pending.length }})</button>
						<button :class="{ on: view.list === 'cfar' }" @click="view.list = 'cfar'">Signals · CFAR ({{ cfarSignals.length }})</button>
					</h2>
					<div v-if="view.list === 'cfar'" class="scroll">
						<table v-if="cfarSignals.length">
							<thead>
								<tr><th>Frequency</th><th>Width</th><th>Peak</th><th>SNR</th><th>Local Noise</th><th>Status</th></tr>
							</thead>
							<tbody>
								<tr v-for="x in cfarSignals" :key="x.peak_mhz" :class="{ active: x.new }">
									<td>
										{{ x.peak_mhz.toFixed(3) }} MHz
										<RouterLink :to="bandLink(x)" class="wf-link" title="View in waterfall"><icon list="fas" name="water" /></RouterLink>
									</td>
									<td>{{ x.width_mhz.toFixed(2) }} MHz</td>
									<td>{{ x.peak_dbm }} dBm</td>
									<td>{{ x.snr_db }} dB</td>
									<td>{{ x.noise_dbm }} dBm</td>
									<td>
										<span v-if="x.new === true" class="tag bad" title="Above the baseline's alarm threshold">New</span>
										<span v-else-if="x.new === false" class="tag known" title="Within what the baseline learned as normal">Normal</span>
										<span v-else class="muted">—</span>
									</td>
								</tr>
							</tbody>
						</table>
						<p v-else class="empty">{{ cfar ? `No signals ${cfar.margin_db} dB above the local noise.` : 'CFAR is off (Settings) or no sweep yet.' }}</p>
						<p v-if="cfar" class="cfar-note">
							{{ cfar.method === 'os' ? 'Ordered-statistic (greatest-of)' : 'Cell-averaging' }} CFAR, {{ cfar.margin_db }} dB above the local noise.
							Found on the last sweep alone, no baseline needed.{{ cfar.baseline_compared ? ' New = above the baseline\'s alarm threshold.' : '' }}
							{{ cfar.confirm_anomalies ? 'Anomalies must also pass CFAR.' : '' }}
						</p>
					</div>
					<div v-else class="scroll">
						<table v-if="active.length || pending.length">
							<thead>
								<tr>
									<th>Frequency</th><th>Width</th><th>Peak</th><th>Over baseline</th>
									<th>First seen</th><th>State</th>
								</tr>
							</thead>
							<tbody>
								<tr v-for="t in active" :key="'a' + t.id" class="active">
									<td>
										{{ freq(t) }} <span v-if="t.hopping" class="tag hop" title="Lands on a different channel each sweep">Hopping</span>
										<RouterLink :to="waterfallLink(t)" class="wf-link" title="View in waterfall"><icon list="fas" name="water" /></RouterLink>
									</td>
									<td>{{ t.bandwidth_mhz.toFixed(2) }} MHz</td>
									<td>{{ t.last_peak_dbm }} dBm</td>
									<td>+{{ t.excess_db }} dB</td>
									<td>{{ clockTime(t.first_seen) }}</td>
									<td><span class="tag bad">Registered</span></td>
								</tr>
								<tr v-for="t in pending" :key="'p' + t.id">
									<td>
										{{ freq(t) }} <span v-if="t.hopping" class="tag hop" title="Lands on a different channel each sweep">Hopping</span>
										<RouterLink :to="waterfallLink(t)" class="wf-link" title="View in waterfall"><icon list="fas" name="water" /></RouterLink>
									</td>
									<td>{{ t.bandwidth_mhz.toFixed(2) }} MHz</td>
									<td>{{ t.last_peak_dbm }} dBm</td>
									<td>+{{ t.excess_db }} dB</td>
									<td>{{ clockTime(t.first_seen) }}</td>
									<td>
										<div class="progress" :class="{ holding: t.in_grace }" :title="progressTitle(t)">
											<div :style="{ width: progress(t) + '%' }"></div>
										</div>
									</td>
								</tr>
							</tbody>
						</table>
						<p v-else class="empty">
							{{ s?.status === 'monitoring' ? 'Nothing above baseline.' : 'Detection starts once the baseline is learned.' }}
						</p>
					</div>
				</div>
				<div class="panel">
					<h2>Event Log
						<button class="clear-log" :disabled="clearing || !history.length" title="Empty the event log" @click="clearLog">
							<icon list="fas" name="trash-can" /> {{ clearing ? 'Clearing…' : 'Clear' }}
						</button>
					</h2>
					<div class="scroll">
						<ul v-if="history.length" class="log">
							<li v-for="(e, i) in history" :key="i" :class="e.type">
								<time>{{ clockTime(e.at) }}</time>
								<span>{{ eventText(e) }}</span>
							</li>
						</ul>
						<p v-else class="empty">No events yet.</p>
					</div>
				</div>
			</div>

		</div>
	</DashboardContent>
</template>

<style scoped>
.spectrum-page {
	position: relative;
	width: 100%;
	flex: 1;
	min-height: 0;
	display: flex;
	flex-direction: column;
	gap: 0.75rem;
}

.status-pill {
	display: inline-flex;
	align-items: center;
	gap: 0.4rem;
	padding: 0.15rem 0.7rem;
	border-radius: 999px;
	font-size: 0.9rem;
	font-weight: 600;
	border: 1px solid currentColor;
	white-space: nowrap;
}
.status-pill .dot {
	width: 0.55rem;
	height: 0.55rem;
	border-radius: 50%;
	background: currentColor;
}
.ok { color: var(--color-success); }
.info { color: var(--color-accent); }
.bad { color: var(--color-error); }
.muted { color: var(--color-text-muted); }

.banner {
	display: flex;
	align-items: center;
	gap: 0.6rem;
	padding: 0.6rem 0.9rem;
	border: 1px solid currentColor;
	background: rgba(239, 68, 68, 0.08);
	border-radius: 6px;
}
.banner.info { background: rgba(33, 177, 243, 0.08); }
.banner a { color: var(--color-accent); margin-left: 0.3rem; }
.banner span { color: var(--color-text-secondary); }
.log li.equipment_test span { color: var(--color-accent); }
.banner code { color: var(--color-text-primary); }

.metrics {
	display: flex;
	gap: 0.5rem;
	flex-wrap: wrap;
}
.metrics > :deep(.metric) { min-width: 160px; }

.actions {
	display: flex;
	flex-direction: column;
	gap: 0.4rem;
	justify-content: center;
}

.panel {
	position: relative;
	border: 2px solid #383838;
	background: linear-gradient(180deg, rgb(25, 25, 25) 0%, rgb(20, 20, 20) 100%);
	display: flex;
	flex-direction: column;
	min-height: 0;
}

.chart-panel {
	flex: 3 1 0;
	min-height: 260px;
	padding: 0.5rem 0.75rem 0.25rem;
}

.learning-bar {
	position: absolute;
	top: 0;
	left: 0;
	height: 3px;
	background: var(--color-accent);
	transition: width 0.5s ease;
}

.chart-tools {
	position: absolute; top: 0.4rem; right: 0.9rem; z-index: 2; display: flex; align-items: center; gap: 0.35rem;
}
.cfar-toggle {
	display: inline-flex; align-items: center; gap: 0.35rem; margin-left: 0.5rem;
	font-size: 0.8rem; color: #d8b4fe; cursor: pointer;
}
.zoom-label { font-size: 0.78rem; color: var(--color-text-muted); margin-right: 0.2rem; }
.zoom-btn {
	display: inline-flex; align-items: center; gap: 0.3rem; height: 24px; padding: 0 7px;
	background: #1b1b1b; border: 1px solid #3a3a3a; border-radius: 4px; color: #d1d5db;
	font: inherit; font-size: 0.75rem; text-transform: uppercase; letter-spacing: 0.4px; cursor: pointer; text-decoration: none;
}
.zoom-btn:hover:not(:disabled) { border-color: #21b1f3; color: #21b1f3; }
.zoom-btn:disabled { opacity: 0.4; cursor: default; }
.chart-panel { position: relative; }
h2.tabs { display: flex; gap: 0.3rem; padding-top: 0.35rem; padding-bottom: 0.35rem; }
h2.tabs button {
	background: none; border: 1px solid transparent; border-radius: 6px; padding: 2px 10px; cursor: pointer;
	font: inherit; font-size: 0.85rem; letter-spacing: 0.5px; text-transform: uppercase; color: var(--color-text-muted);
}
h2.tabs button.on { background: #142431; color: #21b1f3; border-color: #21b1f328; }
.tag.known { background: rgba(156, 163, 175, 0.15); color: #d1d5db; }
.cfar-note { font-size: 0.78rem; color: var(--color-text-muted); margin: 0.5rem 0.25rem 0; }
.lower {
	flex: 2 1 0;
	min-height: 200px;
	display: grid;
	grid-template-columns: 3fr 2fr;
	gap: 0.75rem;
}

.clear-log {
	margin-left: auto; display: inline-flex; align-items: center; gap: 0.35rem; padding: 2px 10px;
	font-size: 0.78rem; font-weight: 600; text-transform: none; letter-spacing: 0; color: #fff; cursor: pointer;
	background: rgba(64, 64, 64, 0.8); border: 1px solid #5a5a5a; border-radius: 8px;
}
.clear-log:hover:not(:disabled) { border-color: var(--color-accent); }
.clear-log:disabled { opacity: 0.45; cursor: not-allowed; }
.panel h2 {
	display: flex;
	align-items: center;
	margin: 0;
	padding: 0.5rem 0.75rem;
	font-size: 0.95rem;
	text-transform: uppercase;
	letter-spacing: 0.5px;
	color: var(--color-text-muted);
	border-bottom: 1px solid #383838;
}

.scroll {
	flex: 1;
	overflow-y: auto;
	min-height: 0;
}

table {
	width: 100%;
	border-collapse: collapse;
	font-size: 0.95rem;
}
th {
	position: sticky;
	top: 0;
	background: #1b1b1b;
	color: var(--color-text-muted);
	font-weight: 500;
	text-align: left;
	padding: 0.4rem 0.75rem;
}
td {
	padding: 0.45rem 0.75rem;
	border-bottom: 1px solid rgba(133, 133, 133, 0.08);
	color: var(--color-text-secondary);
	white-space: nowrap;
}
tr.active td:first-child {
	color: var(--color-error);
	font-weight: 600;
}

.tag {
	font-size: 0.8rem;
	font-weight: 600;
	padding: 0.1rem 0.5rem;
	border: 1px solid currentColor;
	border-radius: 4px;
}

.progress {
	width: 110px;
	height: 6px;
	background: #333;
	border-radius: 3px;
	overflow: hidden;
}
.progress.holding > div { background: var(--color-text-muted); }
.wf-link { color: var(--color-text-muted); margin-left: 0.4rem; }
.wf-link:hover { color: var(--color-accent); }
.tag.hop { color: var(--color-accent); margin-left: 0.35rem; font-size: 0.72rem; }
.progress > div {
	height: 100%;
	background: var(--color-warning);
}

.log {
	list-style: none;
	margin: 0;
	padding: 0;
}
.log li {
	display: flex;
	gap: 0.75rem;
	padding: 0.4rem 0.75rem;
	border-bottom: 1px solid rgba(133, 133, 133, 0.08);
	font-size: 0.9rem;
	color: var(--color-text-secondary);
}
.log time {
	color: var(--color-text-muted);
	white-space: nowrap;
	font-variant-numeric: tabular-nums;
}
.log li.confirmed span { color: var(--color-error); }
.log li.cleared span { color: var(--color-success); }

.empty {
	margin: 0;
	padding: 1rem 0.75rem;
	color: var(--color-text-muted);
}

.isr-btn {
	text-decoration: none;
	display: inline-flex;
	align-items: center;
	gap: 0.35rem;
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
.isr-btn:disabled { opacity: 0.5; cursor: not-allowed; }

@media (max-width: 1100px) {
	.lower { grid-template-columns: 1fr; }
}
</style>
