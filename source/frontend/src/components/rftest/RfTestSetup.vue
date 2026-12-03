<script setup>
// Test setup form (test, locate sweep, presets). Edits a local draft; every
// change is dry-run (debounced 350 ms) through the server's validator, so the
// errors and warnings shown are the ones Start enforces. Uses rfTestStore
// (validate, start, preset save/delete). Emits 'started'. The page calls its
// exposed load() with a locate result or a "test again" request.
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRfTestStore } from '@/stores/rfTestStore'
import {
	BANDWIDTH_PRESETS, dbmToWatts, formatWatts, inputSafety, toleranceHz, wattsToDbm,
} from '@/utils/rfTest'

const emit = defineEmits(['started'])
const store = useRfTestStore()

const draft = ref(null)
const equipment = ref({ name: '', serial: '', notes: '' })
const profileId = ref('')
const presetName = ref('')
const showLimits = ref(false)
const showTiming = ref(false)
const showLocate = ref(false)
const locate = ref({ low_mhz: 5, high_mhz: 6730 })
const check = ref({ errors: [], warnings: [], span_khz: null, tolerance_hz: null })
const message = ref('')
const messageTone = ref('bad')
const busy = ref(false)

// The form (preset, values, equipment, locate range) is saved per browser.
const SETUP_KEY = 'rfdemo.rftest.setup'
function loadSaved() {
	try {
		const saved = JSON.parse(localStorage.getItem(SETUP_KEY) || 'null')
		return saved && typeof saved === 'object' ? saved : null
	} catch {
		return null	// private window / storage blocked / bad JSON
	}
}

function seed() {
	if (draft.value || !store.defaults) return
	draft.value = { ...store.defaults, frequency_mhz: null }
	if (store.locateDefaults) locate.value = { low_mhz: store.locateDefaults.low_mhz, high_mhz: store.locateDefaults.high_mhz }
	const saved = loadSaved()
	if (saved) {
		if (saved.draft && typeof saved.draft === 'object') draft.value = { ...draft.value, ...saved.draft }
		if (saved.equipment && typeof saved.equipment === 'object') equipment.value = { ...equipment.value, ...saved.equipment }
		if (saved.locate && typeof saved.locate === 'object') locate.value = { ...locate.value, ...saved.locate }
		if (typeof saved.profileId === 'string') profileId.value = saved.profileId
		if (typeof saved.presetName === 'string') presetName.value = saved.presetName
	}
}
watch(() => store.defaults, seed, { immediate: true })

watch([draft, equipment, locate, profileId, presetName], () => {
	if (!draft.value) return
	try {
		localStorage.setItem(SETUP_KEY, JSON.stringify({
			draft: draft.value, equipment: equipment.value, locate: locate.value,
			profileId: profileId.value, presetName: presetName.value,
		}))
	} catch { /* private window */ }
}, { deep: true })

// A saved preset deleted since (here or in another browser) falls back to
// "None"; the saved values stay in the form.
function dropStaleProfile() {
	const list = store.profiles
	if (profileId.value && list.length && !list.some((p) => p.id === profileId.value)) profileId.value = ''
}
watch(() => store.profiles, dropStaleProfile)
watch(() => store.defaults, dropStaleProfile, { immediate: true })	// after seed() restored it

/** '' from an emptied number input means "not set". */
function clean(params) {
	const out = {}
	for (const [k, v] of Object.entries(params)) out[k] = v === '' || v === undefined ? null : v
	return out
}

const params = computed(() => (draft.value ? clean(draft.value) : null))
const safety = computed(() => inputSafety(params.value, store.limits))
const tolHz = computed(() => (params.value ? toleranceHz(params.value) : null))
const hopping = computed(() => draft.value?.signal_type === 'hopping')
// What the test is aimed at: one frequency, or a hopper's two band edges.
const hasTarget = computed(() => {
	const p = params.value
	if (!p) return false
	return hopping.value ? p.band_low_mhz != null && p.band_high_mhz != null : p.frequency_mhz != null
})

// A carrier's channel bandwidth is almost always far too wide for ONE hop (a
// 20 MHz value failed a good RFID reader), so hopping starts from 500 kHz, the
// 902-928 MHz RFID hop width.
function onSignalType() {
	if (hopping.value && !(draft.value.channel_bw_khz > 0 && draft.value.channel_bw_khz <= 2000)) {
		draft.value.channel_bw_khz = 500
	}
}

let timer = null
let seq = 0
watch(params, (p) => {
	clearTimeout(timer)
	if (!p || (p.signal_type === 'hopping' ? p.band_low_mhz == null || p.band_high_mhz == null : !p.frequency_mhz)) {
		check.value = { errors: [], warnings: [], span_khz: null, tolerance_hz: null }
		return
	}
	timer = setTimeout(async () => {
		const mine = ++seq
		try {
			const res = await store.validate(p)
			if (mine === seq) check.value = res
		} catch {
			// Advisory only; Start re-checks on the server.
		}
	}, 350)
}, { deep: true })
onBeforeUnmount(() => clearTimeout(timer))

const canStart = computed(() => store.monitorOnline && !store.running && !store.starting && !busy.value
	&& hasTarget.value && !check.value.errors.length && safety.value.tone !== 'bad')

// ---------------------------------------------------------------- presets

const selectedProfile = computed(() => store.profiles.find((p) => p.id === profileId.value) || null)

function loadProfile() {
	const prof = selectedProfile.value
	if (!prof) return
	draft.value = { ...store.defaults, ...prof.params }
	presetName.value = prof.name
	if (prof.equipment_name) equipment.value = { ...equipment.value, name: prof.equipment_name }
	message.value = ''
}

async function savePreset(asNew) {
	message.value = ''
	const name = presetName.value.trim()
	if (!name) {
		say('Give the preset a name first.')
		return
	}
	try {
		const saved = await store.saveProfile({
			id: asNew ? undefined : profileId.value || undefined,
			name,
			equipment_name: equipment.value.name,
			params: params.value,
		})
		profileId.value = saved.id
		say(`Preset "${saved.name}" saved.`, 'ok')
	} catch (e) {
		say(e.message)
	}
}

/** Back to a blank ad hoc test on the current site defaults. */
function clearForm() {
	if (!store.defaults) return
	draft.value = { ...store.defaults, frequency_mhz: null }
	equipment.value = { name: '', serial: '', notes: '' }
	if (store.locateDefaults) locate.value = { low_mhz: store.locateDefaults.low_mhz, high_mhz: store.locateDefaults.high_mhz }
	profileId.value = ''
	presetName.value = ''
	message.value = ''
}

async function deletePreset() {
	const prof = selectedProfile.value
	if (!prof || !window.confirm(`Delete the preset "${prof.name}"?`)) return
	try {
		await store.deleteProfile(prof.id)
		profileId.value = ''
		say(`Preset "${prof.name}" deleted.`, 'ok')
	} catch (e) {
		say(e.message)
	}
}

// ------------------------------------------------------------------ power

const watts = computed({
	get: () => {
		const w = dbmToWatts(params.value?.power_max_dbm)
		return w == null ? '' : Number(w.toPrecision(3))
	},
	set: (w) => {
		const dbm = wattsToDbm(Number(w))
		if (dbm != null) draft.value.power_max_dbm = Number(dbm.toFixed(1))
	},
})

// ------------------------------------------------------------------- run

function say(text, tone = 'bad') {
	message.value = text
	messageTone.value = tone
}

async function startTest() {
	message.value = ''
	busy.value = true
	try {
		const res = await store.start({ mode: 'test', params: params.value, equipment: equipment.value, profileId: profileId.value })
		emit('started', res)
	} catch (e) {
		say(e.message)
	} finally {
		busy.value = false
	}
}

async function startLocate() {
	message.value = ''
	busy.value = true
	try {
		await store.start({ mode: 'locate', params: { ...store.locateDefaults, ...clean(locate.value) } })
		emit('started')
	} catch (e) {
		say(e.message)
	} finally {
		busy.value = false
	}
}

/** Called by the page: a locate result, or "test again" from a result. */
function load({ params: p, equipment: eq, profile } = {}) {
	if (p) draft.value = { ...store.defaults, ...draft.value, ...p }
	if (eq) equipment.value = { name: eq.name || '', serial: eq.serial || '', notes: '' }
	if (profile?.id && store.profiles.some((x) => x.id === profile.id)) {
		profileId.value = profile.id
		presetName.value = profile.name
	}
	message.value = ''
}
defineExpose({ load })
</script>

<template>
	<div v-if="draft" class="setup">
		<section>
			<h3>Preset</h3>
			<div class="row2">
				<select v-model="profileId" @change="loadProfile">
					<option value="">— None (ad hoc) —</option>
					<option v-for="p in store.profiles" :key="p.id" :value="p.id">{{ p.name }}</option>
				</select>
				<input v-model="presetName" placeholder="Preset name" maxlength="120" />
			</div>
			<div class="btns">
				<button class="isr-btn sm" :disabled="!presetName.trim() || !hasTarget" @click="savePreset(!profileId)">
					<icon list="fas" name="floppy-disk" /> {{ profileId ? 'Update preset' : 'Save as preset' }}
				</button>
				<button v-if="profileId" class="isr-btn sm" :disabled="!presetName.trim()" @click="savePreset(true)">Save as new</button>
				<button v-if="profileId" class="isr-btn sm danger" @click="deletePreset"><icon list="fas" name="trash" /></button>
				<button class="isr-btn sm" title="Start over from the site defaults (Settings › Equipment Test)" @click="clearForm">
					<icon list="fas" name="eraser" /> Clear form
				</button>
			</div>
		</section>

		<section>
			<h3>Equipment under test</h3>
			<div class="row2">
				<label>Name / model <input v-model="equipment.name" maxlength="120" placeholder="e.g. Handheld radio" /></label>
				<label>Serial / asset tag <input v-model="equipment.serial" maxlength="120" /></label>
			</div>
			<label>Notes <input v-model="equipment.notes" maxlength="2000" placeholder="Optional" /></label>
		</section>

		<section>
			<h3>Signal</h3>
			<label>Signal type
				<select v-model="draft.signal_type" @change="onSignalType">
					<option value="carrier">Single carrier — one assigned frequency</option>
					<option value="hopping">Frequency hopping — RFID, LoRa, FHSS links</option>
				</select>
			</label>
			<template v-if="hopping">
				<div class="row3">
					<label>Band from (MHz) <input v-model.number="draft.band_low_mhz" type="number" step="any" placeholder="e.g. 902" /></label>
					<label>Band to (MHz) <input v-model.number="draft.band_high_mhz" type="number" step="any" placeholder="e.g. 928" /></label>
					<label>Min. channels <input v-model.number="draft.min_hop_channels" type="number" min="1" step="1" placeholder="Off" /></label>
				</div>
				<p class="hint">Passes when every hop stays inside the band and it really hops (at least the minimum number of distinct channels during the test).</p>
			</template>
			<label v-else>Assigned frequency (MHz)
				<div class="inline">
					<input v-model.number="draft.frequency_mhz" type="number" step="any" min="5" max="6730" placeholder="e.g. 462.5625" />
					<button class="isr-btn sm" title="Find an unknown transmitter's frequency" @click="showLocate = !showLocate">
						<icon list="fas" name="magnifying-glass" /> Locate
					</button>
				</div>
			</label>
			<div v-if="showLocate" class="locate">
				<p class="hint">Learns the band with the transmitter off, then reports the first new signal that appears when you key up.</p>
				<div class="row2">
					<label>From (MHz) <input v-model.number="locate.low_mhz" type="number" step="any" /></label>
					<label>To (MHz) <input v-model.number="locate.high_mhz" type="number" step="any" /></label>
				</div>
				<button class="isr-btn sm" :disabled="!store.monitorOnline || store.running || busy" @click="startLocate">
					<icon list="fas" name="satellite-dish" /> Start locate
				</button>
			</div>
			<div class="row2">
				<label>{{ hopping ? 'Allowed past band edges' : 'Tolerance' }}
					<div class="inline">
						<input v-model.number="draft.tolerance" type="number" step="any" min="0" />
						<select v-model="draft.tolerance_unit" class="unit">
							<option value="hz">Hz</option>
							<option value="khz">kHz</option>
							<option value="ppm">ppm</option>
						</select>
					</div>
				</label>
				<label>{{ hopping ? 'Hop channel width (kHz)' : 'Channel bandwidth (kHz)' }}
					<input v-model.number="draft.channel_bw_khz" type="number" step="any" min="0.1" list="rf-bw-presets" />
					<datalist id="rf-bw-presets">
						<option v-for="b in BANDWIDTH_PRESETS" :key="b.khz" :value="b.khz">{{ b.label }}</option>
					</datalist>
				</label>
			</div>
			<label v-if="!hopping">Measure frequency at
				<select v-model="draft.freq_method">
					<option value="center">Centre of occupied bandwidth (modulated or unmodulated)</option>
					<option value="peak">Strongest point (unmodulated carrier)</option>
				</select>
			</label>
			<p v-if="hopping" class="hint">
				Channel width is ONE hop (≈500 kHz for 902–928 MHz RFID), not the whole band.
				<span v-if="tolHz != null">Hops may stray ±{{ tolHz.toFixed(0) }} Hz past the edges.</span>
			</p>
			<p v-else class="hint">
				For the most accurate frequency reading, key the transmitter <b>without audio / modulation</b>.
				<span v-if="tolHz != null">Tolerance = ±{{ tolHz.toFixed(0) }} Hz.</span>
			</p>
		</section>

		<section>
			<h3>Power &amp; connection</h3>
			<div class="row3">
				<label>Attenuator + cable (dB) <input v-model.number="draft.path_loss_db" type="number" step="any" min="0" /></label>
				<label>Min power (dBm) <input v-model.number="draft.power_min_dbm" type="number" step="any" placeholder="None" /></label>
				<label>Max power (dBm) <input v-model.number="draft.power_max_dbm" type="number" step="any" placeholder="None" /></label>
			</div>
			<label class="watts">Max power in watts
				<input v-model.lazy="watts" type="number" step="any" min="0" placeholder="e.g. 5" />
				<span class="hint">{{ params.power_min_dbm != null ? `min ${formatWatts(dbmToWatts(params.power_min_dbm))}` : '' }}</span>
			</label>
			<div class="safety" :class="safety.tone">
				<icon list="fas" :name="safety.tone === 'ok' ? 'shield-halved' : 'triangle-exclamation'" />
				<span>{{ safety.message }}</span>
			</div>
			<p class="hint">Never connect a transmitter straight to the analyzer: it is damaged above +10 dBm. Use a power-rated attenuator, or test over the air with an antenna at a distance.</p>
		</section>

		<section>
			<button class="toggle" @click="showLimits = !showLimits">
				<icon list="fas" :name="showLimits ? 'chevron-down' : 'chevron-right'" /> Pass/fail limits
			</button>
			<template v-if="showLimits">
				<div class="row2">
					<label>Max occupied BW (kHz) <input v-model.number="draft.max_obw_khz" type="number" step="any" placeholder="Off" /></label>
					<label>Max power variation (dB) <input v-model.number="draft.max_power_variation_db" type="number" step="any" placeholder="Off" /></label>
				</div>
				<div class="row2">
					<label>Carrier present (% of sweeps) <input v-model.number="draft.min_presence_pct" type="number" min="0" max="100" /></label>
					<label>Max in-span spurious (dBc) <input v-model.number="draft.max_spurious_dbc" type="number" step="any" max="0" placeholder="Off" /></label>
				</div>
				<div class="row2">
					<label>Harmonics to check
						<select v-model.number="draft.harmonic_count">
							<option :value="0">None</option>
							<option :value="1">2nd</option>
							<option :value="2">2nd – 3rd</option>
							<option :value="3">2nd – 4th</option>
							<option :value="4">2nd – 5th</option>
						</select>
					</label>
					<label>Max harmonic (dBc) <input v-model.number="draft.max_harmonic_dbc" type="number" step="any" max="0" /></label>
				</div>
			</template>
		</section>

		<section>
			<button class="toggle" @click="showTiming = !showTiming">
				<icon list="fas" :name="showTiming ? 'chevron-down' : 'chevron-right'" /> Timing &amp; span
			</button>
			<template v-if="showTiming">
				<div class="row3">
					<label>Background (s) <input v-model.number="draft.background_s" type="number" min="0" max="60" step="any" /></label>
					<label>Measure for (s) <input v-model.number="draft.duration_s" type="number" min="1" max="600" step="any" /></label>
					<label>Wait for key-up (s) <input v-model.number="draft.wait_timeout_s" type="number" min="5" max="1800" step="any" /></label>
				</div>
				<label>Span (kHz) <input v-model.number="draft.span_khz" type="number" step="any" min="1" :placeholder="check.span_khz ? `Auto (${check.span_khz})` : 'Auto'" /></label>
				<p class="hint">Background 0 s skips the transmitter-off capture — only for a source that can't be switched off.</p>
			</template>
		</section>

		<ul v-if="check.errors.length || check.warnings.length" class="checks">
			<li v-for="e in check.errors" :key="e" class="bad"><icon list="fas" name="circle-xmark" /> {{ e }}</li>
			<li v-for="w in check.warnings" :key="w" class="warn"><icon list="fas" name="triangle-exclamation" /> {{ w }}</li>
		</ul>

		<div class="start">
			<button class="isr-btn btn-primary" :disabled="!canStart" @click="startTest">
				<icon list="fas" name="play" /> {{ busy || store.starting ? 'Starting…' : 'Start test' }}
			</button>
			<span v-if="!store.monitorOnline" class="hint">The spectrum monitor service isn't running.</span>
			<span v-else-if="store.running" class="hint">A test is in progress.</span>
			<span v-else-if="!hasTarget" class="hint">{{ hopping ? 'Enter the band edges.' : 'Enter the assigned frequency.' }}</span>
		</div>
		<p v-if="message" class="message" :class="messageTone">{{ message }}</p>
	</div>
	<p v-else class="hint pad">Loading…</p>
</template>

<style scoped>
.setup {
	display: flex;
	flex-direction: column;
	gap: 0.9rem;
	padding: 0.75rem;
}

section {
	display: flex;
	flex-direction: column;
	gap: 0.45rem;
}

h3 {
	font-size: 0.8rem;
	text-transform: uppercase;
	letter-spacing: 0.5px;
	color: var(--color-text-muted);
	margin: 0;
}

.row2 { display: grid; grid-template-columns: 1fr 1fr; gap: 0.45rem; }
.row3 { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 0.45rem; }

label {
	display: flex;
	flex-direction: column;
	gap: 0.2rem;
	font-size: 0.82rem;
	color: var(--color-text-secondary);
}

.inline { display: flex; gap: 0.35rem; }
.inline input { flex: 1; min-width: 0; }
.unit { width: 5.5rem !important; flex: none; }

input, select {
	background: var(--color-bg-sunken);
	color: var(--color-text-primary);
	border: 1px solid var(--color-border);
	border-radius: 6px;
	padding: 0.32rem 0.5rem;
	font-size: 0.95rem;
	width: 100%;
	min-width: 0;
}
input:focus, select:focus { outline: 2px solid var(--color-focus-ring); outline-offset: 0; }

.watts { flex-direction: row; align-items: center; gap: 0.5rem; }
.watts input { width: 7rem; }

.hint {
	font-size: 0.8rem;
	color: var(--color-text-muted);
	margin: 0;
}
.pad { padding: 1rem; }

.btns { display: flex; gap: 0.35rem; flex-wrap: wrap; }

.locate {
	display: flex;
	flex-direction: column;
	gap: 0.4rem;
	padding: 0.5rem;
	border: 1px dashed #4a4a4a;
	border-radius: 6px;
}

.safety {
	display: flex;
	gap: 0.5rem;
	align-items: flex-start;
	padding: 0.45rem 0.6rem;
	border: 1px solid currentColor;
	border-radius: 6px;
	font-size: 0.85rem;
}
.safety span { color: var(--color-text-secondary); }
.ok { color: var(--color-success); }
.warn { color: var(--color-warning); }
.bad { color: var(--color-error); }

.toggle {
	background: none;
	border: none;
	padding: 0;
	color: var(--color-text-muted);
	font-size: 0.8rem;
	text-transform: uppercase;
	letter-spacing: 0.5px;
	cursor: pointer;
	text-align: left;
	display: flex;
	gap: 0.4rem;
	align-items: center;
}
.toggle:hover { color: var(--color-text-primary); }

.checks {
	list-style: none;
	margin: 0;
	padding: 0;
	display: flex;
	flex-direction: column;
	gap: 0.3rem;
	font-size: 0.83rem;
}

.start { display: flex; align-items: center; gap: 0.6rem; flex-wrap: wrap; }
.message { margin: 0; font-size: 0.88rem; }

.isr-btn {
	padding: 7px 16px;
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
.isr-btn.sm { padding: 4px 10px; font-size: 0.85rem; }
.isr-btn:hover:not(:disabled) { border-color: var(--color-accent); }
.isr-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.isr-btn.btn-primary { border-color: transparent; background: var(--color-action); }
.isr-btn.btn-primary:hover:not(:disabled) { background: var(--color-action-hover); }
.isr-btn.danger:hover:not(:disabled) { border-color: var(--color-error); color: var(--color-error); }
</style>
