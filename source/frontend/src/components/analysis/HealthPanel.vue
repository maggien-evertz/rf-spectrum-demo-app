<script setup>
// Health tab of the Analysis Tools page: the analyzer's temperatures, supply
// voltages, reference clock, time sync and licence. The monitor reads them once
// a minute (getStatus); this panel fetches analysisStore.getHealth every 15 s.
// No props or events.
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useAnalysisStore } from '@/stores/analysisStore'
import { usePrefsStore } from '@/stores/prefsStore'
import { formatDuration } from '@/utils/recording'

const api = useAnalysisStore()
const prefs = usePrefsStore()
const doc = ref(null)
const error = ref('')
let timer = null

async function load() {
	try { doc.value = await api.getHealth(); error.value = '' } catch (e) { error.value = e.message }
}
onMounted(() => { load(); timer = setInterval(load, 15000) })
onBeforeUnmount(() => clearInterval(timer))

const h = computed(() => doc.value?.health)
function pct(item) {
	const lo = item.low ?? 0
	const hi = item.high ?? (item.value * 1.5)
	return Math.max(0, Math.min(100, ((item.value - lo) / (hi - lo || 1)) * 100))
}
function cls(st) { return st === 'Good' ? 'ok' : st === 'Info' || !st ? 'idle' : st === 'Warning' ? 'warn' : 'bad' }
const uptime = computed(() => {
	const s = h.value?.uptime_s
	if (s == null) return '—'
	return s >= 86400 ? `${Math.floor(s / 86400)} d ${Math.floor((s % 86400) / 3600)} h` : formatDuration(s)
})
const clockPpm = computed(() => {
	const f = h.value?.clock?.frequency_hz
	return f ? ((f - 1e7) / 1e7) * 1e6 : null
})
</script>

<template>
	<div class="panel">
		<p v-if="error" class="error">{{ error }}</p>
		<p v-else-if="!h" class="hint">{{ doc?.error ? `Cannot read the analyzer's status: ${doc.error}` : 'Waiting for the monitor to read the analyzer status (once a minute)…' }}</p>
		<template v-else>
			<div class="card">
				<h2><icon list="fas" name="heart-pulse" /> Analyzer health
					<small class="sub">{{ h.unit.model }} · serial {{ h.unit.serial }} · software {{ h.unit.software }} · read {{ prefs.formatTime(new Date(doc.updated_epoch * 1000)) }}</small></h2>
				<div v-if="h.problems.length" class="banner bad"><icon list="fas" name="triangle-exclamation" /><span>{{ h.problems.join(' · ') }}</span></div>
				<div v-else class="banner info"><icon list="fas" name="circle-check" /><span>All readings within their limits.</span></div>
				<div class="stats">
					<div class="stat"><small>Up time</small><b>{{ uptime }}</b></div>
					<div class="stat"><small>Reference clock</small><b>{{ h.clock.source || '—' }}</b><span v-if="clockPpm != null">{{ clockPpm >= 0 ? '+' : '' }}{{ clockPpm.toFixed(2) }} ppm</span></div>
					<div class="stat"><small>Time sync (NTP)</small><b>{{ h.time.stratum_status === 'Failed' ? 'Not synced' : `stratum ${h.time.stratum}` }}</b></div>
					<div class="stat"><small>RF inputs (licence)</small><b>{{ h.licence.switch_ports ?? '—' }}</b></div>
					<div class="stat"><small>Web sessions</small><b>{{ h.sessions.web ?? '—' }}</b><span>of {{ h.sessions.max_web }}</span></div>
				</div>
			</div>
			<div class="two">
				<div class="card">
					<h3>Temperatures</h3>
					<div v-for="t in h.temperatures" :key="t.name" class="meter">
						<div class="lbl"><span>{{ t.name }}</span><b :class="cls(t.status)">{{ t.value }} °{{ t.units }}</b></div>
						<div class="track"><div class="fill" :class="cls(t.status)" :style="{ width: pct(t) + '%' }" /></div>
						<small>Limit {{ t.high }} °C</small>
					</div>
				</div>
				<div class="card">
					<h3>Supply voltages</h3>
					<div v-for="v in h.voltages" :key="v.name" class="meter">
						<div class="lbl"><span>{{ v.name }}</span><b :class="cls(v.status)">{{ Number(v.value).toFixed(3) }} V</b></div>
						<div class="track"><div class="fill" :class="cls(v.status)" :style="{ width: pct(v) + '%' }" /></div>
						<small>{{ v.low }} – {{ v.high }} V</small>
					</div>
				</div>
			</div>
			<div class="card">
				<h3>Licence and sessions</h3>
				<table>
					<tbody>
						<tr><td>Catalogue code</td><td>{{ h.licence.catalog }}</td></tr>
						<tr><td>RF switch ports</td><td>{{ h.licence.switch_ports }} <span class="muted">(cross-pol and multi-input features need 2 or more)</span></td></tr>
						<tr><td>Carrier Watch (unit's own)</td><td>{{ h.licence.carrier_watch }} <span class="muted">(this app's Carrier watch uses the demodulator instead)</span></td></tr>
						<tr><td>Turbo demodulation</td><td>{{ h.licence.turbo_demod ? 'yes' : 'no' }}</td></tr>
						<tr><td>Connected</td><td>{{ h.sessions.records.map((r) => `${r.user} @ ${r.ip}`).join(', ') || '—' }}</td></tr>
					</tbody>
				</table>
			</div>
		</template>
	</div>
</template>

<style scoped>
.panel { display: flex; flex-direction: column; gap: 1rem; }
.two { display: grid; grid-template-columns: repeat(auto-fit, minmax(380px, 1fr)); gap: 1rem; }
.meter { display: flex; flex-direction: column; gap: 0.2rem; }
.meter .lbl { display: flex; justify-content: space-between; font-size: 0.88rem; color: var(--color-text-secondary); }
.meter small { color: var(--color-text-muted); font-size: 0.72rem; }
.track { height: 6px; background: rgba(255, 255, 255, 0.08); border-radius: 3px; overflow: hidden; }
.fill { height: 100%; background: #6b7280; }
.fill.ok { background: #10b981; } .fill.warn { background: #f59e0b; } .fill.bad { background: #ef4444; }
b.ok { color: #34d399; } b.warn { color: #fbbf24; } b.bad { color: #f87171; } b.idle { color: var(--color-text-primary); }
.muted { color: var(--color-text-muted); font-size: 0.82rem; }
</style>
