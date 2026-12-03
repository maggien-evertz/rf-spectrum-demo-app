<script setup>
// Measure tab of the Analysis Tools page: channel power, occupied bandwidth
// and ACPR of one channel, from a dedicated sweep (manual RBW so the
// integration is exact). The unit's own ACE band power for the same carrier is
// shown as a cross-check. Prop `initial` {lo, hi} (from a link) starts a
// measurement at once. Uses analysisStore.runJob('measure'); form saved in
// localStorage. No events.
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import TracePlot from './TracePlot.vue'
import { useAnalysisStore } from '@/stores/analysisStore'
import { identifySignal, formatBw } from '@/utils/identify'

const props = defineProps({ initial: { type: Object, default: null } })   // { lo, hi } from a link
const api = useAnalysisStore()

const KEY = 'rfdemo.analysis.measure'
function load() {
	const base = { lo: '', hi: '', adjMode: 'none', adjOffset: '', adjWidth: '', limit: -45, rbwMode: 'auto', rbwKhz: 30,
		detector: 'Normal', attMode: 'auto', attDb: 10, averages: 10, obwPct: 99 }
	try { Object.assign(base, JSON.parse(localStorage.getItem(KEY) || '{}')) } catch { /* defaults */ }
	if (props.initial?.lo != null) { base.lo = String(props.initial.lo); base.hi = String(props.initial.hi) }
	return base
}
const f = ref(load())
watch(f, (v) => { try { localStorage.setItem(KEY, JSON.stringify(v)) } catch { /* not remembered */ } }, { deep: true })
// Band passed in (Waterfall "Measure" or a carrier row): measure it at once.
watch(() => props.initial, (v) => {
	if (v?.lo == null) return
	f.value.lo = String(v.lo)
	f.value.hi = String(v.hi)
	if (!busy.value) run()
})
onMounted(() => { if (props.initial?.lo != null) run() })

const width = computed(() => Number(f.value.hi) - Number(f.value.lo))
const result = ref(null)
const busy = ref(false)
const status = ref('')
const error = ref('')
const repeat = ref(false)
let stopped = false

function params() {
	const v = f.value
	const p = { low_mhz: Number(v.lo), high_mhz: Number(v.hi), obw_pct: Number(v.obwPct),
		settings: { detector: v.detector, averages: Number(v.averages),
			rbw_khz: v.rbwMode === 'manual' ? Number(v.rbwKhz) : null,
			attenuation_db: v.attMode === 'manual' ? Number(v.attDb) : null } }
	if (v.adjMode !== 'none') {
		const w = v.adjMode === 'same' ? width.value : Number(v.adjWidth)
		const off = v.adjMode === 'same' ? width.value : Number(v.adjOffset)
		Object.assign(p, { adjacent_offset_mhz: off, adjacent_width_mhz: w, acpr_limit_dbc: v.limit === '' ? null : Number(v.limit) })
	}
	return p
}

async function run() {
	error.value = ''
	busy.value = true
	stopped = false
	try {
		do {
			status.value = 'Measuring…'
			result.value = await api.runJob('measure', params(), { onStatus: (s) => { status.value = s === 'queued' ? 'Waiting for the analyzer…' : 'Measuring…' } })
			status.value = ''
		} while (repeat.value && !stopped)
	} catch (e) {
		error.value = e.message
		status.value = ''
	} finally {
		busy.value = false
	}
}
function stop() { stopped = true; repeat.value = false }
onBeforeUnmount(() => { stopped = true })

function onSelect(sel) {
	f.value.lo = sel.lo.toFixed(4)
	f.value.hi = sel.hi.toFixed(4)
}

const r = computed(() => result.value)
const regions = computed(() => {
	const x = r.value
	if (!x) return []
	const out = [{ lo: x.params.low_mhz, hi: x.params.high_mhz, color: '#21b1f3', label: 'Channel', alpha: 0.12 }]
	if (x.obw_low_mhz != null) out.push({ lo: x.obw_low_mhz, hi: x.obw_high_mhz, color: '#10b981', label: `${x.params.obw_pct}% OBW`, alpha: 0.14 })
	for (const a of x.acpr || []) out.push({ lo: a.low_mhz, hi: a.high_mhz, color: a.pass === false ? '#ef4444' : '#f59e0b', label: a.side === 'lower' ? 'Lower' : 'Upper', alpha: 0.12 })
	return out
})
const guess = computed(() => {
	const x = r.value
	if (!x || x.obw_mhz == null) return []
	return identifySignal({ centerMhz: (x.obw_low_mhz + x.obw_high_mhz) / 2, bwMhz: x.obw_mhz })
})
const fmt = (v, d = 1) => (v == null ? '—' : Number(v).toFixed(d))
</script>

<template>
	<div class="panel">
		<div class="card">
			<h2><icon list="fas" name="ruler-horizontal" /> Channel power, occupied bandwidth &amp; ACPR</h2>
			<p class="hint">Measures one channel with its own sweep. Drag across the plot to pick a channel, or come here from a Waterfall selection.</p>
			<div class="grid">
				<label>Channel from (MHz)<input v-model="f.lo" type="number" step="any" /></label>
				<label>to (MHz)<input v-model="f.hi" type="number" step="any" /></label>
				<label>Adjacent channels
					<select v-model="f.adjMode">
						<option value="none">Don't measure</option>
						<option value="same">Same width, either side</option>
						<option value="custom">Custom offset / width</option>
					</select>
				</label>
				<template v-if="f.adjMode === 'custom'">
					<label>Offset (MHz)<input v-model="f.adjOffset" type="number" step="any" /><small>Centre to centre</small></label>
					<label>Width (MHz)<input v-model="f.adjWidth" type="number" step="any" /></label>
				</template>
				<label v-if="f.adjMode !== 'none'">ACPR limit (dBc)<input v-model="f.limit" type="number" step="any" /><small>Pass if adjacent ≤ this</small></label>
				<label>Occupied bandwidth<select v-model.number="f.obwPct"><option :value="99">99 %</option><option :value="95">95 %</option><option :value="90">90 %</option></select></label>
			</div>
			<h3>Analyzer settings</h3>
			<div class="grid">
				<label>RBW
					<select v-model="f.rbwMode"><option value="auto">Auto (tied to span)</option><option value="manual">Manual</option></select>
				</label>
				<label v-if="f.rbwMode === 'manual'">RBW (kHz)<input v-model="f.rbwKhz" type="number" step="any" min="0.001" max="15000" /></label>
				<label>Detector<select v-model="f.detector"><option>Normal</option><option>Peak</option></select><small>Normal for power measurements</small></label>
				<label>Attenuation
					<select v-model="f.attMode"><option value="auto">Auto</option><option value="manual">Manual</option></select>
				</label>
				<label v-if="f.attMode === 'manual'">Attenuation (dB)<input v-model="f.attDb" type="number" min="0" max="45" /></label>
				<label>Averages<input v-model="f.averages" type="number" min="1" max="256" /></label>
			</div>
			<div class="btns">
				<span v-if="error" class="error">{{ error }}</span>
				<span v-else-if="status" class="hint">{{ status }}</span>
				<label class="check"><input v-model="repeat" type="checkbox" /> Repeat</label>
				<button v-if="busy && repeat" class="isr-btn" @click="stop"><icon list="fas" name="stop" /> Stop</button>
				<button class="isr-btn primary" :disabled="busy || !(width > 0)" @click="run"><icon list="fas" name="play" /> Measure</button>
			</div>
		</div>

		<div v-if="r" class="card">
			<div class="stats">
				<div class="stat"><small>Channel power</small><b>{{ fmt(r.channel_power_dbm, 2) }}</b><span>dBm</span></div>
				<div class="stat"><small>{{ r.params.obw_pct }}% occupied BW</small><b>{{ formatBw(r.obw_mhz) }}</b></div>
				<div class="stat"><small>Peak</small><b>{{ fmt(r.peak_dbm) }}</b><span>dBm @ {{ r.peak_mhz.toFixed(4) }}</span></div>
				<div class="stat"><small>Noise floor</small><b>{{ fmt(r.noise_floor_dbm) }}</b><span>dBm / RBW</span></div>
				<div class="stat"><small>Peak to floor</small><b>{{ fmt(r.peak_to_floor_db) }}</b><span>dB</span></div>
				<div v-if="r.ace" class="stat" title="The analyzer's own Automatic Carrier Extraction band power for the carrier it found in this channel"><small>Analyzer band power (ACE)</small><b>{{ fmt(r.ace.band_power_dbm, 2) }}</b><span>dBm, {{ formatBw(r.ace.span_mhz) }}</span></div>
			</div>
			<table v-if="r.acpr" class="acpr">
				<thead><tr><th>Adjacent channel</th><th>Range (MHz)</th><th class="num">Power (dBm)</th><th class="num">ACPR (dBc)</th><th>Result</th></tr></thead>
				<tbody>
					<tr v-for="a in r.acpr" :key="a.side">
						<td class="cap">{{ a.side }}</td><td>{{ a.low_mhz.toFixed(3) }} – {{ a.high_mhz.toFixed(3) }}</td>
						<td class="num">{{ fmt(a.power_dbm, 2) }}</td><td class="num">{{ fmt(a.dbc, 1) }}</td>
						<td><span v-if="a.pass === null" class="pill idle">no limit</span><span v-else class="pill" :class="a.pass ? 'ok' : 'bad'">{{ a.pass ? 'pass' : 'fail' }}</span></td>
					</tr>
				</tbody>
			</table>
			<TracePlot :traces="[{ trace: r.trace, color: '#21b1f3', label: 'Sweep' }]" :regions="regions"
				:markers="[{ mhz: r.peak_mhz, color: '#fbbf24', label: 'Peak' }]" :height="300" selectable @select="onSelect" />
			<p class="hint">
				RBW {{ r.used.rbw_khz != null ? r.used.rbw_khz.toFixed(r.used.rbw_khz < 1 ? 3 : 1) : '—' }} kHz ({{ r.used.rbw_mode }}),
				{{ r.used.detector }} detector, attenuation {{ r.used.auto_attenuation ? 'auto' : '' }} {{ r.used.attenuation_db }} dB,
				{{ r.used.averages }} averages, bins {{ r.bin_khz }} kHz apart · {{ r.duration_ms }} ms.
				Channel power integrates every bin in the channel, scaled by bin spacing ÷ RBW.
				<template v-if="r.ace"> The ACE figure is the analyzer's own calculation over the carrier edges it detected, so expect a dB or two of difference.</template>
			</p>
			<p v-if="guess.length" class="hint">
				<icon list="fas" name="lightbulb" /> Looks like: <b>{{ guess[0].name }}</b> ({{ guess[0].confidence }}: {{ guess[0].why }})<template v-if="guess[1]">; or {{ guess[1].name }}</template>.
			</p>
		</div>
	</div>
</template>

<style scoped>
.panel { display: flex; flex-direction: column; gap: 1rem; }
.acpr { max-width: 700px; }
.cap { text-transform: capitalize; }
</style>
