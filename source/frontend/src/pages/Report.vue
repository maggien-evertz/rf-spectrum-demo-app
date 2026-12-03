<script setup>
// Shift report: everything in a chosen period on one printable page (browser
// Print -> Save as PDF). Data comes from analysisStore (/api). The period is
// saved in localStorage (rfdemo.report.period).
import { computed, onMounted, ref, watch } from 'vue'
import DashboardContent from '@/components/dashboard/DashboardContent.vue'
import { useAnalysisStore } from '@/stores/analysisStore'
import { usePrefsStore } from '@/stores/prefsStore'
import { formatBytes, formatDuration } from '@/utils/recording'
import { identifySignal } from '@/utils/identify'
import { bandAt } from '@/utils/waterfall'
import '@/assets/styles/tools.css'

const api = useAnalysisStore()
const prefs = usePrefsStore()

const PERIODS = [{ h: 8, label: 'Last 8 hours' }, { h: 12, label: 'Last 12 hours' }, { h: 24, label: 'Last 24 hours' }, { h: 168, label: 'Last 7 days' }]
const REP_KEY = 'rfdemo.report.period'
const repSaved = (() => { try { return JSON.parse(localStorage.getItem(REP_KEY) || '{}') || {} } catch { return {} } })()
const hours = ref([8, 12, 24, 168].includes(repSaved.hours) ? repSaved.hours : 12)
const custom = ref(repSaved.custom === true)
function localInput(d) { const p = (n) => String(n).padStart(2, '0'); return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}` }
const from = ref(repSaved.custom && repSaved.from ? repSaved.from : localInput(new Date(Date.now() - 12 * 3600e3)))
const to = ref(repSaved.custom && repSaved.to ? repSaved.to : localInput(new Date()))
watch([hours, custom, from, to], ([h, c, f, t]) => {
	try { localStorage.setItem(REP_KEY, JSON.stringify({ hours: h, custom: c, from: f, to: t })) } catch { /* not remembered */ }
})
const rep = ref(null)
const busy = ref(false)
const error = ref('')
const generated = ref(null)

async function generate() {
	busy.value = true
	error.value = ''
	try {
		const t1 = custom.value ? new Date(to.value) : new Date()
		const t0 = custom.value ? new Date(from.value) : new Date(t1.getTime() - hours.value * 3600e3)
		rep.value = await api.getReport(t0.toISOString(), t1.toISOString())
		generated.value = new Date()
	} catch (e) {
		error.value = e.message
	} finally {
		busy.value = false
	}
}
onMounted(generate)

const sevOrder = ['critical', 'high', 'medium', 'low']
const summary = computed(() => {
	const r = rep.value
	if (!r) return null
	const bySev = Object.fromEntries(sevOrder.map((s) => [s, r.incidents.filter((i) => i.severity === s).length]))
	return {
		incidents: r.incidents.length, open: r.incidents.filter((i) => i.status !== 'closed').length, bySev,
		tests: r.tests.length, testsFailed: r.tests.filter((t) => t.verdict === 'fail').length,
		recordings: r.recordings.length,
		maskBreaches: r.events.filter((e) => e.type === 'mask_breach').length,
		carrierAlarms: r.events.filter((e) => e.type === 'carrier_alarm').length,
		anomalies: r.events.filter((e) => e.type === 'confirmed').length,
	}
})
const eventText = (e) => ({
	confirmed: () => `Anomaly at ${e.track?.center_mhz} MHz, ${e.track?.peak_dbm} dBm`,
	cleared: () => `Anomaly at ${e.track?.center_mhz} MHz cleared`,
	baseline_started: () => `Baseline relearn started (${e.reason})`,
	baseline_learned: () => `Baseline learned, floor ${e.noise_floor_dbm} dBm`,
	equipment_test: () => `Equipment test ${e.verdict?.toUpperCase()}: ${e.equipment || ''} ${e.frequency_mhz} MHz`,
	mask_breach: () => `Mask "${e.mask}" exceeded at ${e.worst_mhz} MHz (+${e.margin_db} dB)`,
	mask_cleared: () => `Mask "${e.mask}" back within limit`,
	carrier_alarm: () => `Carrier "${e.carrier}": ${e.why}`,
	carrier_ok: () => `Carrier "${e.carrier}" back to normal`,
}[e.type] || (() => e.type))()
function guess(lo, hi) {
	const g = identifySignal({ centerMhz: (lo + hi) / 2, bwMhz: hi - lo })[0]
	return g ? g.name : bandAt((lo + hi) / 2)?.name || ''
}
function print() { window.print() }
</script>

<template>
	<DashboardContent title="Shift Report">
		<div class="tools report-page">
			<div class="card no-print controls">
				<div class="seg">
					<button v-for="p in PERIODS" :key="p.h" :class="{ on: !custom && hours === p.h }" @click="custom = false; hours = p.h; generate()">{{ p.label }}</button>
					<button :class="{ on: custom }" @click="custom = true">Custom</button>
				</div>
				<template v-if="custom">
					<label class="inl">From <input v-model="from" type="datetime-local" /></label>
					<label class="inl">To <input v-model="to" type="datetime-local" /></label>
					<button class="isr-btn sm" @click="generate">Show</button>
				</template>
				<span v-if="error" class="error">{{ error }}</span>
				<button class="isr-btn primary right" :disabled="!rep" @click="print"><icon list="fas" name="print" /> Print / save as PDF</button>
			</div>

			<div v-if="rep && summary" class="sheet">
				<header>
					<div>
						<h1>RF Spectrum shift report</h1>
						<p>{{ rep.site }} · analyzer {{ rep.analyzer }}</p>
					</div>
					<div class="period">
						<b>{{ prefs.formatTime(rep.from) }}</b> to <b>{{ prefs.formatTime(rep.to) }}</b>
						<small>Generated {{ prefs.formatTime(generated) }}</small>
					</div>
				</header>

				<section class="stats">
					<div class="stat"><small>Incidents</small><b>{{ summary.incidents }}</b><span>{{ summary.open }} still open</span></div>
					<div class="stat"><small>By severity</small><b class="sev">{{ sevOrder.map((s) => summary.bySev[s]).join(' / ') }}</b><span>Crit / High / Med / Low</span></div>
					<div class="stat"><small>Anomalies detected</small><b>{{ summary.anomalies }}</b></div>
					<div class="stat"><small>Mask breaches</small><b>{{ summary.maskBreaches }}</b></div>
					<div class="stat"><small>Carrier alarms</small><b>{{ summary.carrierAlarms }}</b></div>
					<div class="stat"><small>Equipment tests</small><b>{{ summary.tests }}</b><span>{{ summary.testsFailed }} failed</span></div>
					<div class="stat"><small>Recordings</small><b>{{ summary.recordings }}</b></div>
					<div class="stat"><small>Monitor</small><b class="cap">{{ rep.monitor.status || '—' }}</b><span v-if="rep.monitor.baseline">Floor {{ rep.monitor.baseline.noise_floor_dbm }} dBm</span></div>
				</section>

				<section>
					<h2>Incidents</h2>
					<table v-if="rep.incidents.length">
						<thead><tr><th>#</th><th>Time</th><th>Severity</th><th>What</th><th>Status</th><th>Looks like</th></tr></thead>
						<tbody>
							<tr v-for="i in rep.incidents" :key="i.id">
								<td>{{ i.id }}</td><td>{{ prefs.formatTime(i.timestamp) }}</td><td class="cap">{{ i.severity }}</td><td>{{ i.title }}</td><td class="cap">{{ i.status }}</td>
								<td class="muted">{{ i.track?.low_mhz != null ? guess(i.track.low_mhz, i.track.high_mhz) : '' }}</td>
							</tr>
						</tbody>
					</table>
					<p v-else class="none">No incidents in this period.</p>
				</section>

				<section v-if="rep.carriers.length">
					<h2>Carrier watch</h2>
					<table>
						<thead><tr><th>Carrier</th><th>Frequency</th><th class="num">Checks</th><th class="num">OK</th><th class="num">Min SNR</th><th class="num">Avg SNR</th></tr></thead>
						<tbody>
							<tr v-for="c in rep.carriers" :key="c.name">
								<td>{{ c.name }}</td><td>{{ c.frequency_mhz }} MHz</td><td class="num">{{ c.checks }}</td>
								<td class="num">{{ c.checks ? Math.round((c.ok / c.checks) * 100) + '%' : '—' }}</td>
								<td class="num">{{ c.snr_min != null ? c.snr_min.toFixed(1) + ' dB' : '—' }}</td>
								<td class="num">{{ c.snr_avg != null ? c.snr_avg.toFixed(1) + ' dB' : '—' }}</td>
							</tr>
						</tbody>
					</table>
				</section>

				<section v-if="rep.masks.length">
					<h2>Limit masks</h2>
					<table>
						<thead><tr><th>Mask</th><th>Band</th><th>Now</th><th>Last breach</th></tr></thead>
						<tbody>
							<tr v-for="m in rep.masks" :key="m.name">
								<td>{{ m.name }}</td><td>{{ m.low_mhz }}–{{ m.high_mhz }} MHz</td>
								<td>{{ m.status === 'ok' ? 'OK' : m.status ? m.status.charAt(0).toUpperCase() + m.status.slice(1) : '—' }}</td>
								<td>{{ m.last_breach_at ? prefs.formatTime(m.last_breach_at) : 'Never' }}</td>
							</tr>
						</tbody>
					</table>
				</section>

				<section>
					<h2>Busiest bands</h2>
					<table v-if="rep.occupancy?.busiest?.length">
						<thead><tr><th>Band</th><th class="num">Busy (avg)</th><th>Usual occupant</th></tr></thead>
						<tbody>
							<tr v-for="b in rep.occupancy.busiest" :key="b.low_mhz">
								<td>{{ b.low_mhz.toFixed(1) }}–{{ b.high_mhz.toFixed(1) }} MHz</td><td class="num">{{ Math.round(b.mean * 100) }}%</td>
								<td class="muted">{{ guess(b.low_mhz, b.high_mhz) }}</td>
							</tr>
						</tbody>
					</table>
					<p v-else class="none">No occupancy data for these dates yet.</p>
					<p v-if="rep.occupancy" class="muted">From {{ rep.occupancy.sweeps.toLocaleString() }} monitoring sweeps on the dates covered (whole days).</p>
				</section>

				<section v-if="rep.tests.length">
					<h2>Equipment tests</h2>
					<table>
						<thead><tr><th>Time</th><th>Equipment</th><th>Frequency</th><th>Result</th></tr></thead>
						<tbody>
							<tr v-for="t in rep.tests" :key="t.id">
								<td>{{ prefs.formatTime(t.started_at) }}</td><td>{{ t.equipment || t.equipment_name || '—' }}</td>
								<td>{{ t.frequency_mhz }} MHz</td><td>{{ t.verdict?.toUpperCase() }}</td>
							</tr>
						</tbody>
					</table>
				</section>

				<section v-if="rep.recordings.length">
					<h2>Recordings</h2>
					<table>
						<thead><tr><th>Name</th><th>Band</th><th>Started</th><th>Length</th><th>Size</th></tr></thead>
						<tbody>
							<tr v-for="r in rep.recordings" :key="r.id">
								<td>{{ r.name }}</td><td>{{ r.low_mhz }}–{{ r.high_mhz }} MHz</td>
								<td>{{ prefs.formatTime(new Date(r.started_epoch * 1000)) }}</td><td>{{ formatDuration(r.duration_s) }}</td><td>{{ formatBytes(r.bytes) }}</td>
							</tr>
						</tbody>
					</table>
				</section>

				<section v-if="rep.health">
					<h2>Analyzer health</h2>
					<p>{{ rep.health.unit.model }} (serial {{ rep.health.unit.serial }}, software {{ rep.health.unit.software }}), up {{ formatDuration(rep.health.uptime_s) }},
						reference {{ rep.health.clock.source }}. {{ rep.health.problems.length ? 'Problems: ' + rep.health.problems.join('; ') : 'No problems reported.' }}</p>
					<p class="muted">{{ rep.health.temperatures.map((t) => `${t.name} ${t.value} °C`).join(' · ') }}</p>
				</section>

				<section v-if="rep.events.length">
					<h2>Event log</h2>
					<table class="log">
						<tbody>
							<tr v-for="(e, k) in rep.events" :key="k"><td>{{ prefs.formatTime(e.at) }}</td><td>{{ eventText(e) }}</td></tr>
						</tbody>
					</table>
				</section>
			</div>
			<p v-else-if="busy" class="hint">Building the report…</p>
		</div>
	</DashboardContent>
</template>

<style scoped>
.report-page { display: flex; flex-direction: column; gap: 1rem; flex: 1; min-height: 0; overflow-y: auto; padding-bottom: 2rem; }
.controls { flex-direction: row; flex-wrap: wrap; align-items: center; gap: 0.6rem; }
.controls .right { margin-left: auto; }
.inl { flex-direction: row; align-items: center; gap: 0.4rem; }
.inl input { width: auto; }
.sheet { background: linear-gradient(180deg, rgb(25, 25, 25) 0%, rgb(20, 20, 20) 100%); border: 2px solid #383838; border-radius: 0; padding: 1.5rem 1.75rem; max-width: 1100px; display: flex; flex-direction: column; gap: 1.25rem; }
header { display: flex; justify-content: space-between; align-items: flex-end; border-bottom: 2px solid #21b1f3; padding-bottom: 0.75rem; gap: 1rem; flex-wrap: wrap; }
h1 { margin: 0; font-size: 1.5rem; color: var(--color-text-primary); }
header p { margin: 0.2rem 0 0; color: var(--color-text-muted); }
.period { text-align: right; color: var(--color-text-secondary); }
.period small { display: block; color: var(--color-text-muted); }
section h2 { margin-bottom: 0.4rem; padding-bottom: 0.3rem; font-size: 0.9rem; text-transform: uppercase; letter-spacing: 0.5px; color: var(--color-text-muted); border-bottom: 1px solid #383838; }
section p { margin: 0.2rem 0; color: var(--color-text-secondary); font-size: 0.9rem; }
.stats { display: grid; grid-template-columns: repeat(4, 1fr); gap: 0.6rem; }
.sev { font-size: 1.05rem !important; }
.none { color: var(--color-text-muted) !important; font-style: italic; }
.muted { color: var(--color-text-muted) !important; font-size: 0.85rem; }
.cap { text-transform: capitalize; }
.log td:first-child { white-space: nowrap; width: 1%; }
@media (max-width: 800px) { .stats { grid-template-columns: repeat(2, 1fr); } }
</style>

<style>
/* Print: sheet only, black on white, all rows. */
@media print {
	.side-menu, .no-print, .dashboard-header, header.dash-header { display: none !important; }
	html, body, #app, .dashboard-layout, main, .wrapper, .dashboard-container, .report-page {
		height: auto !important; overflow: visible !important; background: #fff !important; display: block !important;
		margin: 0 !important; padding: 0 !important; width: auto !important;
	}
	.report-page .sheet { background: #fff !important; border: none !important; color: #000 !important; max-width: none; padding: 0 !important; }
	.report-page .sheet * { color: #000 !important; background: transparent !important; border-color: #bbb !important; }
	.report-page .sheet header { border-bottom-color: #000 !important; }
	.report-page .sheet section { break-inside: avoid; }
	.report-page .sheet th { position: static !important; }
	.report-page .stat { border: 1px solid #bbb !important; }
}
</style>
