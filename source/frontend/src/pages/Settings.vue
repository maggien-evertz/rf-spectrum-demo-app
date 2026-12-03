<script setup>
// Settings for the whole app, one section per tab. Two kinds of setting:
//   shared   saved on the server (spectrum.json, rftest_defaults.json) for
//            all users, via spectrumStore and rfTestStore; each block has Save.
//   browser  saved in this browser only (prefsStore, localStorage); applied
//            immediately.
// Reset-all posts to /api/settings/reset.
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { storeToRefs } from 'pinia'
import DashboardContent from '@/components/dashboard/DashboardContent.vue'
import SpectrumSettings from '@/components/spectrum/SpectrumSettings.vue'
import { useSpectrumStore } from '@/stores/spectrumStore'
import { useRfTestStore } from '@/stores/rfTestStore'
import { playAlertSound } from '@/stores/incidentsStore'
import { usePrefsStore } from '@/stores/prefsStore'
import { PALETTES, paletteGradient } from '@/utils/waterfall'

const route = useRoute()
const router = useRouter()
const spec = useSpectrumStore()
const rft = useRfTestStore()
const prefsStore = usePrefsStore()
const { waterfall: wfp, app: appp, incidents: incp } = storeToRefs(prefsStore)

const SECTIONS = [
	{ id: 'spectrum', label: 'RF Spectrum', icon: 'wave-square' },
	{ id: 'waterfall', label: 'Waterfall', icon: 'water' },
	{ id: 'rftest', label: 'Equipment Test', icon: 'tower-broadcast' },
	{ id: 'incidents', label: 'Incidents', icon: 'bell' },
	{ id: 'app', label: 'App', icon: 'display' },
]
const section = computed(() => (SECTIONS.some((s) => s.id === route.query.section) ? route.query.section : 'spectrum'))
function go(id) {
	router.replace({ query: { ...route.query, section: id } })
}

// A slow poll is enough here to load the config and notice the monitor going offline.
onMounted(() => spec.startPolling(2000))
onBeforeUnmount(() => spec.stopPolling())

// ------------------------------------------------------- shared: live view

const live = ref(null)
const liveMsg = ref('')
const liveErr = ref('')
function seedLive() {
	const d = spec.config?.display
	if (d) live.value = { averages: d.averages, smooth_sweeps: d.smooth_sweeps }
}
watch(() => !!spec.config, (has) => { if (has && !live.value) seedLive() }, { immediate: true })

async function saveLive() {
	liveMsg.value = liveErr.value = ''
	try {
		await spec.saveConfig({ display: { ...live.value } })
		liveMsg.value = 'Saved. The live view changes within a few seconds.'
	} catch (e) {
		liveErr.value = e.message
	}
}
function defaultLive() {
	live.value = { averages: 1, smooth_sweeps: 4 }
}

const legend = computed(() => paletteGradient(wfp.value.palette))

// -------------------------------------------- shared: equipment test defaults

const TEST_FIELDS = [
	{ key: 'tolerance', label: 'Frequency tolerance', type: 'number', step: 'any', unitKey: 'tolerance_unit' },
	{ key: 'channel_bw_khz', label: 'Channel bandwidth (kHz)', type: 'number', step: 'any' },
	{ key: 'freq_method', label: 'Measure frequency at', type: 'select',
		options: [['center', 'Centre of occupied bandwidth'], ['peak', 'Peak']] },
	{ key: 'path_loss_db', label: 'Attenuator + cable (dB)', type: 'number', step: 'any' },
	{ key: 'max_power_variation_db', label: 'Max power variation (dB)', type: 'number', step: 'any', nullable: true },
	{ key: 'min_presence_pct', label: 'Carrier present (% of sweeps)', type: 'number', step: 'any' },
	{ key: 'max_spurious_dbc', label: 'Max in-span spurious (dBc)', type: 'number', step: 'any', nullable: true },
	{ key: 'harmonic_count', label: 'Harmonics to check', type: 'select',
		options: [[0, 'None'], [1, '2nd'], [2, '2nd – 3rd'], [3, '2nd – 4th'], [4, '2nd – 5th']] },
	{ key: 'max_harmonic_dbc', label: 'Max harmonic (dBc)', type: 'number', step: 'any' },
	{ key: 'min_hop_channels', label: 'Hopping: min. channels', type: 'number', step: '1', nullable: true },
	{ key: 'background_s', label: 'Background (s)', type: 'number', step: 'any' },
	{ key: 'duration_s', label: 'Measure for (s)', type: 'number', step: 'any' },
	{ key: 'wait_timeout_s', label: 'Wait for key-up (s)', type: 'number', step: 'any' },
]
const LOCATE_FIELDS = [
	{ key: 'threshold_db', label: 'Locate: new signal at least (dB above background)' },
	{ key: 'wait_timeout_s', label: 'Locate: wait for key-up (s)' },
	{ key: 'background_s', label: 'Locate: background (s)' },
]

const testDoc = ref(null)		// server answer, for the built-in values
const testDraft = ref(null)
const locateDraft = ref(null)
const testMsg = ref('')
const testErr = ref('')

async function loadTestDefaults() {
	testErr.value = ''
	try {
		const doc = await rft.fetchDefaultsDoc()
		testDoc.value = doc
		testDraft.value = Object.fromEntries(doc.editable.test.map((k) => [k, doc.defaults[k]]))
		locateDraft.value = Object.fromEntries(doc.editable.locate.map((k) => [k, doc.locate_defaults[k]]))
	} catch (e) {
		testErr.value = `Couldn't load the test defaults: ${e.message}`
	}
}
watch(section, (s) => { if (s === 'rftest' && !testDoc.value) loadTestDefaults() }, { immediate: true })

const clean = (o) => Object.fromEntries(Object.entries(o).map(([k, v]) => [k, v === '' || v === undefined ? null : v]))

async function saveTestDefaults() {
	testMsg.value = testErr.value = ''
	try {
		await rft.saveDefaults({ test: clean(testDraft.value), locate: clean(locateDraft.value) })
		await loadTestDefaults()
		testMsg.value = 'Saved. New tests start from these values (use "Clear form" on the Equipment Test page to pick them up).'
	} catch (e) {
		testErr.value = e.message
	}
}
async function resetTestDefaults() {
	if (!window.confirm('Put every equipment test default back to the built-in value?')) return
	testMsg.value = testErr.value = ''
	try {
		await rft.saveDefaults({})
		await loadTestDefaults()
		testMsg.value = 'Back to the built-in defaults.'
	} catch (e) {
		testErr.value = e.message
	}
}
function builtin(key, group = 'test') {
	const v = testDoc.value?.builtin?.[group]?.[key]
	return v == null ? 'off' : v
}

// ------------------------------------------------------- reset everything

const resetKey = ref(0)       // Remounts the RF Spectrum form so it re-reads the config
const resetting = ref(false)
const resetMsg = ref('')
const resetErr = ref('')
async function resetAll() {
	const ok = window.confirm(
		'Reset ALL settings to their defaults?\n\n'
		+ '• RF Spectrum: sweep, detection, CFAR, ignored ranges, live view, incident severity and site name (shared)\n'
		+ '• Equipment Test defaults (shared)\n'
		+ '• Waterfall display, incident refresh and sound, clock and units (this browser)\n\n'
		+ 'The analyzer connection (IP address, username, password) is kept. '
		+ 'If the sweep points or averages change, the baseline is relearned (about 5 minutes).\n\n'
		+ 'This cannot be undone.')
	if (!ok) return
	resetting.value = true
	resetMsg.value = resetErr.value = ''
	try {
		const res = await fetch('/api/settings/reset', { method: 'POST', cache: 'no-store' })
		let data = {}
		try { data = await res.json() } catch { /* HTML error page */ }
		if (!res.ok || !data.success) throw new Error(data.message || `HTTP ${res.status}`)
		for (const g of ['waterfall', 'incidents', 'app']) prefsStore.reset(g)
		await spec.fetchStatus()
		live.value = null
		inc.value = null
		seedLive()
		if (spec.config) inc.value = { priority: spec.config.alert.priority, site: spec.config.location.name }
		testDoc.value = null
		if (section.value === 'rftest') await loadTestDefaults()
		resetKey.value += 1
		resetMsg.value = 'All settings are back to their defaults.'
	} catch (e) {
		resetErr.value = `Reset failed: ${e.message}`
	} finally {
		resetting.value = false
	}
}

// ------------------------------------------------------ shared: incidents

const inc = ref(null)
const incMsg = ref('')
const incErr = ref('')
watch(() => !!spec.config, (has) => {
	if (has && !inc.value) inc.value = { priority: spec.config.alert.priority, site: spec.config.location.name }
}, { immediate: true })

async function saveIncidents() {
	incMsg.value = incErr.value = ''
	try {
		await spec.saveConfig({ alert: { priority: inc.value.priority }, location: { name: inc.value.site } })
		incMsg.value = 'Saved. Applies to incidents registered from now on.'
	} catch (e) {
		incErr.value = e.message
	}
}
</script>

<template>
	<DashboardContent title="Settings">
		<div class="settings-page">
			<nav class="sections">
				<button v-for="s in SECTIONS" :key="s.id" :class="{ on: section === s.id }" @click="go(s.id)">
					<icon list="fas" :name="s.icon" /> <span>{{ s.label }}</span>
				</button>
				<div class="reset-all">
					<button class="isr-btn sm danger" :disabled="resetting" title="Put every setting back to its default (the analyzer connection is kept)" @click="resetAll">
						<icon list="fas" name="rotate-left" /> {{ resetting ? 'Resetting…' : 'Reset All to Defaults' }}
					</button>
					<p v-if="resetMsg" class="ok">{{ resetMsg }}</p>
					<p v-if="resetErr" class="error">{{ resetErr }}</p>
				</div>
			</nav>

			<div class="content">
				<p v-if="spec.errored" class="banner bad">
					<icon list="fas" name="circle-exclamation" /> Can't reach the app's server: {{ spec.errorMessage }}
				</p>

				<!-- ----------------------------------------------- RF Spectrum -->
				<template v-if="section === 'spectrum'">
					<div class="card">
						<h2>RF Spectrum <span class="scope shared">shared</span></h2>
						<p class="hint">Analyzer connection, sweep and detection. Saved on this PC's server for everyone using the app.</p>
						<SpectrumSettings v-if="spec.config" :key="resetKey" inline />
						<p v-else class="hint">Loading…</p>
					</div>
				</template>

				<!-- ------------------------------------------------- Waterfall -->
				<template v-else-if="section === 'waterfall'">
					<div class="card">
						<h2>Display <span class="scope">this browser</span></h2>
						<div class="row">
							<label>Colour palette
								<select v-model="wfp.palette">
									<option v-for="(p, k) in PALETTES" :key="k" :value="k">{{ p.label }}</option>
								</select>
							</label>
							<div class="scale">
								<label>Colour scale bottom (dBm) <input v-model.number="wfp.dbMin" type="number" /></label>
								<div class="legend" :style="{ background: legend }"></div>
								<label>Top (dBm) <input v-model.number="wfp.dbMax" type="number" /></label>
							</div>
						</div>
						<p class="hint">The colour scale can also be fitted to the signals with "Auto" on the Waterfall page.</p>
						<div class="checks">
							<label class="check"><input v-model="wfp.showSpectrum" type="checkbox" /> Spectrum trace above the waterfall</label>
							<label class="check" :class="{ dim: !wfp.showSpectrum }"><input v-model="wfp.showMaxHold" type="checkbox" :disabled="!wfp.showSpectrum" /> Max hold (on the spectrum trace)</label>
							<label class="check"><input v-model="wfp.showBandPlan" type="checkbox" /> Band plan labels (FM, TV, Wi-Fi…)</label>
							<label class="check"><input v-model="wfp.showAnomalies" type="checkbox" /> Anomalies</label>
							<label class="check"><input v-model="wfp.showIgnored" type="checkbox" /> Ignored ranges</label>
						</div>
						<div class="btns">
							<button class="isr-btn sm" @click="prefsStore.reset('waterfall')">Reset display</button>
						</div>
					</div>

					<div class="card">
						<h2>Live view smoothing <span class="scope shared">shared</span></h2>
						<p class="hint">
							How the spectrum trace and full-span waterfall are produced. Anomaly detection always uses the
							full RF Spectrum sweep settings, so these never change what raises an incident.
						</p>
						<template v-if="live">
							<div class="row">
								<label>Smoothing (sweeps averaged per update)
									<input v-model.number="live.smooth_sweeps" type="number" min="1" max="10" step="1" />
								</label>
								<label>Averages for the fast display sweeps
									<input v-model.number="live.averages" type="number" min="1" max="255" step="1" />
								</label>
							</div>
							<p class="hint">
								More smoothing = quieter picture, but a new signal takes longer to appear (4 ≈ 1 s; 1 = off).
								More averages = quieter, but slower updates (1 is fastest; 2–5 sweep about half as fast).
							</p>
							<div class="btns">
								<span v-if="liveErr" class="error">{{ liveErr }}</span>
								<span v-else-if="liveMsg" class="ok">{{ liveMsg }}</span>
								<button class="isr-btn sm" @click="defaultLive">Defaults (4, 1)</button>
								<button class="isr-btn sm" @click="seedLive">Revert</button>
								<button class="isr-btn sm primary" :disabled="spec.saving" @click="saveLive">Save</button>
							</div>
						</template>
						<p v-else class="hint">Loading…</p>
					</div>
				</template>

				<!-- -------------------------------------------- Equipment Test -->
				<template v-else-if="section === 'rftest'">
					<div class="card">
						<h2>Defaults for a new test <span class="scope shared">shared</span></h2>
						<p class="hint">
							What a new test starts with. Frequency and power limits are set per test or preset. Presets keep
							their own values; the built-in value is shown under each field.
						</p>
						<template v-if="testDraft">
							<div class="grid">
								<label v-for="f in TEST_FIELDS" :key="f.key">
									{{ f.label }}
									<span v-if="f.unitKey" class="inline">
										<input v-model.number="testDraft[f.key]" type="number" :step="f.step" />
										<select v-model="testDraft[f.unitKey]">
											<option value="hz">Hz</option>
											<option value="khz">kHz</option>
											<option value="ppm">ppm</option>
										</select>
									</span>
									<select v-else-if="f.type === 'select'" v-model="testDraft[f.key]">
										<option v-for="[v, t] in f.options" :key="v" :value="v">{{ t }}</option>
									</select>
									<input v-else v-model.number="testDraft[f.key]" type="number" :step="f.step" :placeholder="f.nullable ? 'Off' : ''" />
									<small>Built-in: {{ builtin(f.key) }}<template v-if="f.unitKey"> {{ builtin(f.unitKey) }}</template></small>
								</label>
								<label v-for="f in LOCATE_FIELDS" :key="'loc-' + f.key">
									{{ f.label }}
									<input v-model.number="locateDraft[f.key]" type="number" step="any" />
									<small>Built-in: {{ builtin(f.key, 'locate') }}</small>
								</label>
							</div>
							<div class="btns">
								<span v-if="testErr" class="error">{{ testErr }}</span>
								<span v-else-if="testMsg" class="ok">{{ testMsg }}</span>
								<button class="isr-btn sm" @click="resetTestDefaults">Reset to built-in</button>
								<button class="isr-btn sm" @click="loadTestDefaults">Revert</button>
								<button class="isr-btn sm primary" @click="saveTestDefaults">Save</button>
							</div>
						</template>
						<p v-else-if="testErr" class="error">{{ testErr }}</p>
						<p v-else class="hint">Loading…</p>
					</div>
					<div class="card">
						<h2>Presets</h2>
						<p class="hint">
							Presets are created, updated and deleted on the Equipment Test page, under Preset.
							<RouterLink to="/rf-test">Open Equipment Test</RouterLink>
						</p>
					</div>
				</template>

				<!-- ------------------------------------------------- Incidents -->
				<template v-else-if="section === 'incidents'">
					<div class="card">
						<h2>New incidents <span class="scope shared">shared</span></h2>
						<template v-if="inc">
							<div class="row">
								<label>Default severity
									<select v-model="inc.priority">
										<option v-for="p in ['Low', 'Medium', 'High', 'Critical']" :key="p">{{ p }}</option>
									</select>
								</label>
								<label>Site name <input v-model="inc.site" maxlength="120" /></label>
							</div>
							<p class="hint">Each incident's severity can still be changed on the Incidents page.</p>
							<div class="btns">
								<span v-if="incErr" class="error">{{ incErr }}</span>
								<span v-else-if="incMsg" class="ok">{{ incMsg }}</span>
								<button class="isr-btn sm primary" :disabled="spec.saving" @click="saveIncidents">Save</button>
							</div>
						</template>
						<p v-else class="hint">Loading…</p>
					</div>

					<div class="card">
						<h2>Notifications <span class="scope">this browser</span></h2>
						<div class="row">
							<label>Check for new incidents every
								<select v-model.number="incp.refreshS">
									<option :value="1">1 second</option>
									<option :value="3">3 seconds</option>
									<option :value="5">5 seconds</option>
									<option :value="10">10 seconds</option>
									<option :value="30">30 seconds</option>
								</select>
							</label>
							<div></div>
						</div>
						<label class="check"><input v-model="incp.sound" type="checkbox" /> Play a sound when a new incident is registered</label>
						<p class="hint">
							Browsers only play sound after you have clicked somewhere in the app since opening it.
						</p>
						<div class="btns">
							<button class="isr-btn sm" @click="playAlertSound"><icon list="fas" name="volume-high" /> Test sound</button>
							<button class="isr-btn sm" @click="prefsStore.reset('incidents')">Reset</button>
						</div>
					</div>
				</template>

				<!-- ------------------------------------------------------- App -->
				<template v-else-if="section === 'app'">
					<div class="card">
						<h2>Units and time <span class="scope">this browser</span></h2>
						<div class="row">
							<label>Clock
								<select v-model="appp.clock">
									<option value="24h">24-hour (14:30)</option>
									<option value="12h">12-hour (2:30 PM)</option>
								</select>
							</label>
							<label>Frequencies in lists
								<select v-model="appp.freqUnits">
									<option value="mhz">Always MHz (2441.500 MHz)</option>
									<option value="auto">GHz from 1 GHz up (2.4415 GHz)</option>
								</select>
							</label>
						</div>
						<p class="hint">
							Example: {{ prefsStore.formatTime(new Date()) }} · {{ prefsStore.formatFreq(2441.5) }}.
							Frequency units apply to the anomaly and incident lists; frequency entry boxes and the
							waterfall axis stay in MHz.
						</p>
						<div class="btns">
							<button class="isr-btn sm" @click="prefsStore.reset('app')">Reset</button>
						</div>
					</div>
				</template>
			</div>
		</div>
	</DashboardContent>
</template>

<style scoped>
.settings-page {
	display: flex;
	gap: 1rem;
	width: 100%;
	min-height: 0;
	flex: 1;
	overflow: hidden;
}

.reset-all {
	margin-top: 1.2rem;
	padding-top: 0.8rem;
	border-top: 1px solid #383838;
	display: flex;
	flex-direction: column;
	gap: 0.4rem;
}
.reset-all p { margin: 0; font-size: 0.8rem; }
.isr-btn.danger { background: rgba(255, 47, 32, 0.25); border-color: rgba(255, 47, 32, 0.6); justify-content: center; }
.isr-btn.danger:hover:not(:disabled) { background: rgba(255, 47, 32, 0.4); }
.sections {
	display: flex;
	flex-direction: column;
	gap: 0.25rem;
	min-width: 190px;
}

.sections button {
	display: flex;
	align-items: center;
	gap: 0.6rem;
	padding: 0.55rem 0.8rem;
	border-radius: 8px;
	border: 1px solid transparent;
	background: none;
	color: var(--color-text-secondary);
	font-weight: 600;
	text-align: left;
	cursor: pointer;
}

.sections button:hover {
	background: rgba(33, 177, 243, 0.05);
}

.sections button.on {
	background: #142431;
	color: #21b1f3;
	border-color: #21b1f328;
}

.content {
	flex: 1;
	min-width: 0;
	overflow-y: auto;
	display: flex;
	flex-direction: column;
	gap: 1rem;
	padding-bottom: 1rem;
}

.card {
	background: linear-gradient(180deg, rgb(25, 25, 25) 0%, rgb(20, 20, 20) 100%);
	border: 2px solid #383838;
	border-radius: 0;
	padding: 0.75rem;
	display: flex;
	flex-direction: column;
	gap: 0.6rem;
	max-width: 900px;
}

h2 {
	margin: -0.75rem -0.75rem 0.15rem;
	padding: 0.5rem 0.75rem;
	border-bottom: 1px solid #383838;
	font-size: 0.95rem;
	font-weight: 600;
	text-transform: uppercase;
	letter-spacing: 0.5px;
	color: var(--color-text-muted);
	display: flex;
	align-items: center;
	gap: 0.5rem;
}

.scope {
	font-size: 0.7rem;
	font-weight: 700;
	text-transform: uppercase;
	letter-spacing: 0.5px;
	padding: 1px 8px;
	border-radius: 10px;
	background: rgba(255, 255, 255, 0.08);
	color: var(--color-text-muted);
}

.scope.shared {
	background: rgba(33, 177, 243, 0.15);
	color: #21b1f3;
}

.row {
	display: grid;
	grid-template-columns: 1fr 1fr;
	gap: 0.75rem;
}

.grid {
	display: grid;
	grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
	gap: 0.75rem;
}

label {
	display: flex;
	flex-direction: column;
	gap: 0.25rem;
	font-size: 0.85rem;
	color: var(--color-text-secondary);
}

label small {
	color: var(--color-text-muted);
	font-size: 0.75rem;
}

label.check {
	flex-direction: row;
	align-items: center;
	gap: 0.5rem;
	font-size: 0.95rem;
}

label.dim {
	opacity: 0.55;
}

.checks {
	display: flex;
	flex-direction: column;
	gap: 0.4rem;
}

.inline {
	display: flex;
	gap: 0.4rem;
}

.inline select {
	width: 5.5rem;
}

.scale {
	display: flex;
	align-items: flex-end;
	gap: 0.5rem;
}

.legend {
	flex: 1;
	min-width: 60px;
	height: 0.9rem;
	border-radius: 4px;
	margin-bottom: 0.55rem;
}

input:not([type='checkbox']), select {
	background: var(--color-bg-sunken);
	color: var(--color-text-primary);
	border: 1px solid var(--color-border);
	border-radius: 6px;
	padding: 0.35rem 0.5rem;
	font-size: 0.95rem;
	width: 100%;
}

input:focus, select:focus {
	outline: 2px solid var(--color-focus-ring);
	outline-offset: 0;
}

.hint {
	font-size: 0.85rem;
	color: var(--color-text-muted);
	margin: 0;
}

.hint a {
	color: #21b1f3;
}

.btns {
	display: flex;
	gap: 0.5rem;
	align-items: center;
	justify-content: flex-end;
	flex-wrap: wrap;
}

.ok {
	color: #81c784;
	font-size: 0.85rem;
	margin-right: auto;
}

.error {
	color: #ff6a5e;
	font-size: 0.85rem;
	margin-right: auto;
}

.banner {
	display: flex;
	gap: 0.6rem;
	align-items: center;
	padding: 0.6rem 0.9rem;
	border-radius: 8px;
	margin: 0;
}

.banner.bad {
	background: rgba(255, 47, 32, 0.12);
	border: 1px solid rgba(255, 47, 32, 0.4);
	color: #ffb3ad;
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

.isr-btn.sm {
	padding: 4px 12px;
	font-size: 0.85rem;
}

.isr-btn.primary {
	background: #1677b3;
	border-color: #1f8fd6;
}

.isr-btn:hover:not(:disabled) {
	border-color: var(--color-accent);
}

.isr-btn:disabled {
	opacity: 0.5;
	cursor: not-allowed;
}

@media (max-width: 856px) {
	.settings-page {
		flex-direction: column;
		overflow-y: auto;
	}

	.sections {
		flex-direction: row;
		flex-wrap: wrap;
		min-width: 0;
	}

	.content {
		overflow: visible;
	}

	.row {
		grid-template-columns: 1fr;
	}
}
</style>
