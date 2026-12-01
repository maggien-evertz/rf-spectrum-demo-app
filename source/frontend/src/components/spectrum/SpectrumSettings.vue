<script setup>
// Edits spectrum.json through the server. The form works on a local draft that
// is (re)seeded from the store only when the panel opens, so the 2 s status
// poll never overwrites a half-typed value.
import { computed, ref, watch } from 'vue'
import { useSpectrumStore } from '@/stores/spectrumStore'

// inline: shown as a section of the Settings page (always open, no close
// button; incident priority and site name live in its Incidents section).
const props = defineProps({ open: { type: Boolean, default: false }, inline: { type: Boolean, default: false } })
const emit = defineEmits(['close', 'saved'])

const store = useSpectrumStore()

const draft = ref(null)
const ignoreText = ref('')
const error = ref('')
const saved = ref('')

function seed() {
	const c = store.config
	if (!c) return
	draft.value = {
		enabled: c.enabled,
		host: c.host,
		username: c.username,
		password: '',
		location: { ...c.location },
		scan: { ...c.scan, attenuation_db: c.scan.attenuation_db === null ? 'auto' : (c.scan.attenuation_db ?? 0) },
		baseline: { ...c.baseline },
		detection: { ...c.detection, min_hit_ratio: Math.round(c.detection.min_hit_ratio * 100) },
		cfar: { enabled: true, method: 'os', ref_bins: 64, guard_bins: 4, percentile: 25, margin_db: 10, merge_gap_bins: 1, confirm_anomalies: false, ...(c.cfar || {}) },
		alert: { ...c.alert },
		reference: { ...(c.reference || { external: false, accuracy_ppm: 2.6 }) },
	}
	ignoreText.value = (c.ignore_ranges_mhz || []).map(([lo, hi]) => `${lo}-${hi}`).join('\n')
	error.value = ''
}

// Two different addresses: "Connect to" is where this app looks for the unit
// (a fresh install on another site has to be pointed at its own analyzer);
// the box below changes the unit's OWN IP, after which the server points
// "Connect to" at the new address by itself.
const connectBusy = ref(false)

async function connect() {
	const d = draft.value
	error.value = ''
	connectBusy.value = true
	try {
		const update = { host: d.host, username: d.username }
		if (d.password) update.password = d.password
		await store.saveConfig(update)
		d.password = ''
		await loadNetwork()
	} catch (e) {
		error.value = e.message
	} finally {
		connectBusy.value = false
	}
}

const net = ref({ address: '', netmask: '', gateway: '' })
const netCurrent = ref(null)
const netBusy = ref(false)
const netError = ref('')
const netMsg = ref('')

async function loadNetwork() {
	netError.value = ''
	netMsg.value = ''
	netCurrent.value = null
	netBusy.value = true
	try {
		const n = await store.fetchNetwork()
		netCurrent.value = n
		net.value = { address: n.address, netmask: n.netmask, gateway: n.gateway }
	} catch (e) {
		netError.value = `Couldn't read the analyzer's network settings: ${e.message}`
	} finally {
		netBusy.value = false
	}
}

// Seeded when the panel opens (or, inline, as soon as the config arrives).
const active = computed(() => props.open || props.inline)
watch([active, () => !!store.config], ([on, has], old) => {
	if (!on || !has) return
	if (!old?.[0] || !draft.value) {
		seed()
		loadNetwork()
	}
}, { immediate: true })

async function applyNetwork() {
	const n = net.value
	const from = store.config.host
	if (!window.confirm(
		`Change the analyzer's IP address from ${from} to ${n.address}?\n\n` +
		'The analyzer may restart, and monitoring stops for a minute or two. ' +
		`This app will then connect to ${n.address}. If this PC can't reach that ` +
		'address, you will have to change it back from the analyzer\'s front panel or web page.',
	)) return
	netError.value = ''
	netMsg.value = ''
	netBusy.value = true
	try {
		const r = await store.setNetwork(n)
		if (r.unchanged) {
			netMsg.value = 'The analyzer already has these settings.'
		} else {
			draft.value.host = r.host
			netCurrent.value = { ...netCurrent.value, ...n, network_type: 'STATIC_IP' }
			netMsg.value = `Analyzer moved to ${r.host}` +
				(r.restarted ? '; it is restarting and monitoring resumes when it is back.' : '.') +
				(r.note ? ` ${r.note}` : '')
		}
	} catch (e) {
		netError.value = e.message
	} finally {
		netBusy.value = false
	}
}

function parseIgnore(text) {
	const ranges = []
	for (const raw of text.split(/[\n,;]+/)) {
		const line = raw.trim()
		if (!line) continue
		const m = line.match(/^(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)$/)
		if (!m) throw new Error(`"${line}" is not a range like 2400-2483.5`)
		ranges.push([Number(m[1]), Number(m[2])])
	}
	return ranges
}

async function save() {
	error.value = ''
	let ignore
	try {
		ignore = parseIgnore(ignoreText.value)
	} catch (e) {
		error.value = e.message
		return
	}
	const d = draft.value
	const update = {
		enabled: d.enabled,
		host: d.host,
		username: d.username,
		scan: { ...d.scan, attenuation_db: d.scan.attenuation_db === 'auto' ? null : Number(d.scan.attenuation_db) },
		baseline: d.baseline,
		detection: { ...d.detection, min_hit_ratio: Number(d.detection.min_hit_ratio) / 100 },
		cfar: d.cfar,
		reference: d.reference,
		ignore_ranges_mhz: ignore,
	}
	if (!props.inline) {
		update.location = { name: d.location.name }
		update.alert = d.alert
	}
	if (d.password) update.password = d.password
	saved.value = ''
	try {
		await store.saveConfig(update)
		d.password = ''
		saved.value = 'Saved.'
		emit('saved')
		if (!props.inline) emit('close')
	} catch (e) {
		error.value = e.message
	}
}
</script>

<template>
	<aside v-if="active && draft" class="settings" :class="{ inline }">
		<header v-if="!inline">
			<h2>Spectrum monitor settings</h2>
			<button class="icon-btn" aria-label="Close settings" @click="emit('close')">
				<icon list="far" name="times" />
			</button>
		</header>

		<div class="body">
			<section>
				<h3>Analyzer</h3>
				<label class="check">
					<input type="checkbox" v-model="draft.enabled" /> Monitoring enabled
				</label>
				<label>Connect to analyzer at <input v-model.trim="draft.host" placeholder="192.168.10.25" /></label>
				<div class="row">
					<label>Username <input v-model.trim="draft.username" autocomplete="off" /></label>
					<label>Password
						<input v-model="draft.password" type="password" autocomplete="new-password"
							:placeholder="store.config.has_password ? 'Unchanged' : 'Not set'" />
					</label>
				</div>
				<button class="isr-btn connect" type="button" :disabled="connectBusy || !draft.host" @click="connect">
					{{ connectBusy ? 'Connecting…' : 'Connect' }}
				</button>

				<h3 class="sub">Analyzer's own IP address</h3>
				<div class="net-box">
					<p v-if="netBusy && !netCurrent" class="hint">Reading the analyzer's IP address…</p>
					<template v-if="netCurrent">
						<p class="hint">
							Currently {{ netCurrent.address }} / {{ netCurrent.netmask }}
							<template v-if="netCurrent.network_type !== 'STATIC_IP'"> ({{ netCurrent.network_type }}; applying sets a static IP)</template>
						</p>
						<label>Analyzer IP address <input v-model.trim="net.address" placeholder="172.18.52.70" /></label>
						<div class="row">
							<label>Netmask <input v-model.trim="net.netmask" placeholder="255.255.255.0" /></label>
							<label>Gateway <input v-model.trim="net.gateway" placeholder="0.0.0.0 = none" /></label>
						</div>
						<button class="isr-btn" type="button" :disabled="netBusy || !net.address || !net.netmask" @click="applyNetwork">
							{{ netBusy ? 'Applying…' : 'Apply to analyzer' }}
						</button>
					</template>
					<p v-if="netMsg" class="ok">{{ netMsg }}</p>
					<p v-if="netError" class="error">{{ netError }}</p>
				</div>
			</section>

			<section>
				<h3>Frequency reference <span class="hint">Used by equipment tests</span></h3>
				<label class="check">
					<input type="checkbox" v-model="draft.reference.external" /> External 10 MHz reference connected
				</label>
				<label>Reference accuracy (ppm)
					<input v-model.number="draft.reference.accuracy_ppm" type="number" min="0.0001" step="any" />
				</label>
				<p class="hint">Internal reference is ±2.6 ppm. Only tick External when a reference is cabled to the REF input.</p>
			</section>


			<section>
				<h3>Sweep</h3>
				<div class="row">
					<label>Points per sweep <input v-model.number="draft.scan.points" type="number" min="401" max="40001" /></label>
					<label>Averages <input v-model.number="draft.scan.averages" type="number" min="1" max="255" /></label>
				</div>
				<div class="row">
					<label>Interval (s) <input v-model.number="draft.scan.interval_s" type="number" min="0.5" step="0.5" /></label>
					<label>Baseline sweeps <input v-model.number="draft.baseline.sweeps" type="number" min="10" /></label>
				</div>
				<div class="row">
					<label>Input Attenuation
						<select v-model="draft.scan.attenuation_db">
							<option value="auto">Auto (Floor Can Jump)</option>
							<option v-for="v in [0, 5, 10, 15, 20, 25, 30, 35, 40, 45]" :key="v" :value="v">{{ v }} dB{{ v === 0 ? ' (Recommended)' : '' }}</option>
						</select>
					</label>
				</div>
				<p class="hint">
					Changing points, averages or attenuation relearns the baseline. With Auto, the analyzer adds about 10 dB of
					attenuation whenever a strong burst arrives, which lifts the whole trace for a second. A fixed value keeps the
					noise floor steady; raise it only if a very strong nearby transmitter overloads the input.
				</p>
			</section>

			<section>
				<h3>Detection <span class="hint">Stricter = fewer, surer alerts</span></h3>
				<div class="row">
					<label>Must persist for (s) <input v-model.number="draft.detection.min_duration_s" type="number" min="0" /></label>
					<label>Present in (% of sweeps) <input v-model.number="draft.detection.min_hit_ratio" type="number" min="5" max="100" /></label>
				</div>
				<div class="row">
					<label>Rolling window (sweeps) <input v-model.number="draft.detection.window_sweeps" type="number" min="1" /></label>
					<label>Margin over normal (dB) <input v-model.number="draft.detection.margin_db" type="number" min="0" step="0.5" /></label>
				</div>
				<div class="row">
					<label>Noise sigma (k) <input v-model.number="draft.detection.k_sigma" type="number" min="0" step="0.5" /></label>
					<label>Clears after quiet (s) <input v-model.number="draft.detection.clear_after_s" type="number" min="0" /></label>
				</div>
				<div class="row">
					<label>Group hops within (MHz) <input v-model.number="draft.detection.track_merge_mhz" type="number" min="0" step="1" /></label>
					<label>Dropout grace (s) <input v-model.number="draft.detection.dropout_grace_s" type="number" min="0" step="1" /></label>
				</div>
				<p class="hint">
					Signals this close together count as one, so a frequency hopper (e.g. 902–928 MHz telemetry) builds one
					consistent track instead of restarting with every hop. Raise to ~85 for 2.4 GHz hoppers. A dip in
					consistency shorter than the grace pauses the timer instead of resetting it.
				</p>
				<label>Re-alert cooldown, same frequency (s)
					<input v-model.number="draft.detection.realert_cooldown_s" type="number" min="0" />
				</label>
				<label>Ignored ranges (MHz, one per line)
					<textarea v-model="ignoreText" rows="3" placeholder="2400-2483.5"></textarea>
				</label>
			</section>

			<section>
				<h3>CFAR Signal Detection <span class="hint">Threshold that follows the local noise floor</span></h3>
				<label class="check"><input v-model="draft.cfar.enabled" type="checkbox" /> Detect Signals With CFAR</label>
				<div class="row">
					<label>Method
						<select v-model="draft.cfar.method">
							<option value="os">Ordered Statistic, Greatest-Of (Recommended)</option>
							<option value="ca">Cell Averaging</option>
						</select>
					</label>
					<label>Margin Above Local Noise (dB) <input v-model.number="draft.cfar.margin_db" type="number" min="1" max="60" step="0.5" /></label>
				</div>
				<div class="row">
					<label>Reference Bins (Each Side) <input v-model.number="draft.cfar.ref_bins" type="number" min="2" max="1000" step="1" /></label>
					<label>Guard Bins (Each Side) <input v-model.number="draft.cfar.guard_bins" type="number" min="0" max="200" step="1" /></label>
				</div>
				<div class="row">
					<label>Noise Percentile <input v-model.number="draft.cfar.percentile" type="number" min="1" max="99" step="1" :disabled="draft.cfar.method !== 'os'" /></label>
					<label>Merge Gaps Up To (Bins) <input v-model.number="draft.cfar.merge_gap_bins" type="number" min="0" max="50" step="1" /></label>
				</div>
				<label class="check"><input v-model="draft.cfar.confirm_anomalies" type="checkbox" /> Anomalies Must Also Pass CFAR (Fewer False Alarms)</label>
				<p class="hint">
					Each bin is compared with the noise in the bins around it (skipping the guard bins next to it), so the threshold
					rises and falls with the local noise floor. A higher margin gives fewer, stronger detections. Ordered statistic
					ignores strong neighbours and finds the middle of wide carriers; cell averaging is the textbook version for flat
					noise. On a full-span sweep one bin is about 0.84 MHz, so 64 reference bins is about 54 MHz each side.
				</p>
			</section>

			<section v-if="!inline">
				<h3>Incidents</h3>
				<div class="row">
					<label>Priority
						<select v-model="draft.alert.priority">
							<option v-for="p in ['Low', 'Medium', 'High', 'Critical']" :key="p">{{ p }}</option>
						</select>
					</label>
					<label>Site name <input v-model="draft.location.name" /></label>
				</div>
			</section>
		</div>

		<footer>
			<p v-if="error" class="error">{{ error }}</p>
			<p v-else-if="saved && inline" class="ok">{{ saved }}</p>
			<button v-if="inline" class="isr-btn" title="Discard unsaved changes" @click="seed">Revert</button>
			<button v-else class="isr-btn" @click="emit('close')">Cancel</button>
			<button class="isr-btn btn-primary" :disabled="store.saving" @click="save">
				{{ store.saving ? 'Saving…' : 'Save' }}
			</button>
		</footer>
	</aside>
</template>

<style scoped>
.settings {
	position: absolute;
	top: 0;
	right: 0;
	bottom: 0;
	width: min(440px, 100%);
	display: flex;
	flex-direction: column;
	background: var(--color-bg-elevated);
	border-left: 1px solid var(--color-border-subtle);
	box-shadow: -8px 0 24px var(--color-shadow);
	z-index: 5;
}

.settings.inline {
	position: static;
	width: 100%;
	background: transparent;
	border: none;
	box-shadow: none;
}

.settings.inline footer {
	position: sticky;
	bottom: 0;
	background: rgb(20, 20, 20);
}

header, footer {
	display: flex;
	align-items: center;
	gap: 0.5rem;
	padding: 0.75rem 1rem;
	border-bottom: 1px solid var(--color-border-subtle);
}

footer {
	border-bottom: none;
	border-top: 1px solid var(--color-border-subtle);
	justify-content: flex-end;
	flex-wrap: wrap;
}

h2 {
	flex: 1;
	margin: 0;
	font-size: 1.1rem;
	font-weight: 600;
	color: var(--color-text-primary);
}

h3 {
	font-size: 0.85rem;
	text-transform: uppercase;
	letter-spacing: 0.5px;
	color: var(--color-text-muted);
	margin: 0 0 0.5rem;
}

.body {
	flex: 1;
	overflow-y: auto;
	padding: 0.75rem 1rem;
	display: flex;
	flex-direction: column;
	gap: 1rem;
}

section {
	display: flex;
	flex-direction: column;
	gap: 0.5rem;
}

.row {
	display: grid;
	grid-template-columns: 1fr 1fr;
	gap: 0.5rem;
}

label {
	display: flex;
	flex-direction: column;
	gap: 0.25rem;
	font-size: 0.85rem;
	color: var(--color-text-secondary);
}

label.check {
	flex-direction: row;
	align-items: center;
	gap: 0.5rem;
}

input:not([type='checkbox']), select, textarea {
	background: var(--color-bg-sunken);
	color: var(--color-text-primary);
	border: 1px solid var(--color-border);
	border-radius: 6px;
	padding: 0.35rem 0.5rem;
	font-size: 0.95rem;
	width: 100%;
}

input:focus, select:focus, textarea:focus {
	outline: 2px solid var(--color-focus-ring);
	outline-offset: 0;
}

.hint {
	font-size: 0.8rem;
	color: var(--color-text-muted);
	text-transform: none;
	letter-spacing: 0;
	font-weight: 400;
	margin: 0;
}

.error {
	width: 100%;
	margin: 0;
	color: var(--color-error);
	font-size: 0.9rem;
}

.ok {
	margin: 0;
	color: var(--color-success, #4caf50);
	font-size: 0.9rem;
}

.net-box {
	display: flex;
	flex-direction: column;
	gap: 0.5rem;
	padding: 0.6rem;
	border: 1px solid var(--color-border-subtle);
	border-radius: 8px;
	background: var(--color-bg-sunken);
}

.net-box .isr-btn,
.isr-btn.connect {
	align-self: flex-start;
}

h3.sub {
	margin: 0.5rem 0 0;
}

.icon-btn {
	background: transparent;
	border: none;
	color: var(--color-text-muted);
	padding: 0.25rem 0.5rem;
	cursor: pointer;
}

.icon-btn:hover {
	color: var(--color-text-primary);
}

.isr-btn {
	padding: 8px 18px;
	color: #fff;
	border: 1px solid #5a5a5a;
	border-radius: 8px;
	font-weight: 600;
	cursor: pointer;
	background: rgba(64, 64, 64, 0.8);
}

.isr-btn:hover:not(:disabled) {
	border-color: var(--color-accent);
}

.isr-btn:disabled {
	opacity: 0.5;
	cursor: not-allowed;
}

.isr-btn.btn-primary {
	border-color: transparent;
	background: var(--color-action);
}

.isr-btn.btn-primary:hover:not(:disabled) {
	background: var(--color-action-hover);
}

@media (max-width: 600px) {
	.row {
		grid-template-columns: 1fr;
	}
}
</style>
