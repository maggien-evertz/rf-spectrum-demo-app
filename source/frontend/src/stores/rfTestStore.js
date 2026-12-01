import { ref, computed } from 'vue'
import { defineStore } from 'pinia'
import { ACTIVE_PHASES } from '@/utils/rfTest'

const BASE = '/api/rftest'
const FAST_MS = 700
const SLOW_MS = 2500

// The RF Equipment Test page's window onto a test running inside
// spectrum_monitor.py. Polls quickly only while a test is live (the operator
// is watching prompts like "key up now"), slowly otherwise -- and, like every
// poller in this app, schedules from the tail of the previous request.
export const useRfTestStore = defineStore('rfTest', () => {
	const monitorOnline = ref(false)
	const analyzerError = ref(null)
	const test = ref(null)
	const limits = ref(null)
	const reference = ref(null)
	const defaults = ref(null)
	const locateDefaults = ref(null)
	const pendingResults = ref(0)
	const profiles = ref([])
	const results = ref([])
	const loading = ref(false)
	const errored = ref(false)
	const errorMessage = ref('')
	const starting = ref(false)
	const rejected = ref(null)       // { test_id, message } of the last start the monitor refused

	let timer = null
	let polling = false
	let generation = 0
	let lastDoneId = null

	const running = computed(() => ACTIVE_PHASES.includes(test.value?.phase))

	async function request(path, { method = 'GET', body } = {}) {
		const res = await fetch(`${BASE}/${path}`, {
			method,
			credentials: 'include',
			cache: 'no-store',
			headers: body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
			body: body !== undefined ? JSON.stringify(body) : undefined,
		})
		let data = {}
		try {
			data = await res.json()
		} catch {
			// an HTML error page; fall through to the status check
		}
		if (!res.ok || !data.success) {
			const err = new Error(data.message || `HTTP ${res.status}`)
			err.status = res.status
			err.errors = data.errors
			throw err
		}
		return data
	}

	async function fetchStatus() {
		try {
			const data = await request('status')
			monitorOnline.value = !!data.monitor_online
			analyzerError.value = data.analyzer_error || null
			test.value = data.test || null
			rejected.value = data.rejected || null
			limits.value = data.limits
			reference.value = data.reference
			defaults.value = data.defaults
			locateDefaults.value = data.locate_defaults
			pendingResults.value = data.pending_results || 0
			errored.value = false
			errorMessage.value = ''
			// A test that just finished has been (or is about to be) stored.
			const t = data.test
			if (t?.mode === 'test' && t.phase === 'done' && t.id !== lastDoneId) {
				lastDoneId = t.id
				fetchResults()
			}
		} catch (err) {
			errored.value = true
			errorMessage.value = err.message || String(err)
		}
	}

	function scheduleNext(gen) {
		if (gen !== generation || !polling) return
		timer = setTimeout(async () => {
			await fetchStatus()
			scheduleNext(gen)
		}, running.value || starting.value ? FAST_MS : SLOW_MS)
	}

	async function startPolling() {
		if (polling) return
		polling = true
		const gen = generation
		loading.value = true
		await Promise.all([fetchStatus(), fetchProfiles(), fetchResults()])
		lastDoneId = test.value?.phase === 'done' ? test.value.id : null
		loading.value = false
		scheduleNext(gen)
	}

	function stopPolling() {
		polling = false
		generation++
		if (timer !== null) {
			clearTimeout(timer)
			timer = null
		}
	}

	/** Server-side dry run of the start checks: {errors, warnings, span_khz, tolerance_hz}. */
	async function validate(params) {
		return request('validate', { method: 'POST', body: { params } })
	}

	/** Resolves to {test_id, warnings}; throws with the server's message on refusal. */
	async function start({ mode = 'test', params, equipment, profileId }) {
		starting.value = true
		try {
			const data = await request('start', {
				method: 'POST',
				body: { mode, params, equipment, profile_id: profileId || undefined },
			})
			// The monitor picks the command up between sweeps; poll until it
			// shows, and say so when it refuses or never answers -- a silent
			// return here is a Start button that "does nothing".
			for (let i = 0; i < 24; i++) {
				await new Promise((r) => setTimeout(r, 250))
				await fetchStatus()
				if (test.value?.id === data.test_id) return data
				if (rejected.value?.test_id === data.test_id) {
					throw new Error(`The spectrum monitor refused the test: ${rejected.value.message}`)
				}
			}
			throw new Error('The spectrum monitor has not picked up the test after 6 s. Check that '
				+ 'the app is still running (its START.bat window is open), or close it and start it again.')
		} finally {
			starting.value = false
		}
	}

	async function cancel() {
		await request('cancel', { method: 'POST', body: { test_id: test.value?.id } })
		await fetchStatus()
	}

	async function fetchProfiles() {
		try {
			profiles.value = (await request('profiles')).profiles
		} catch (err) {
			errorMessage.value = err.message
		}
	}

	async function saveProfile(profile) {
		const data = await request('profiles', { method: 'POST', body: profile })
		await fetchProfiles()
		return data.profile
	}

	async function deleteProfile(id) {
		await request(`profiles/${encodeURIComponent(id)}`, { method: 'DELETE' })
		await fetchProfiles()
	}

	async function fetchResults() {
		try {
			results.value = (await request('results')).results
		} catch (err) {
			errorMessage.value = err.message
		}
	}

	async function fetchResult(id) {
		return (await request(`results/${encodeURIComponent(id)}`)).result
	}

	async function deleteResult(id) {
		await request(`results/${encodeURIComponent(id)}`, { method: 'DELETE' })
		results.value = results.value.filter((r) => r.id !== id)
	}

	// Site defaults for a new test (Settings page). {defaults, locate_defaults,
	// builtin: {test, locate}, editable: {test: [keys], locate: [keys]}}
	async function fetchDefaultsDoc() {
		return request('defaults')
	}

	/** {test: {...}, locate: {...}} replaces the saved defaults; {} resets them. */
	async function saveDefaults(doc) {
		const data = await request('defaults', { method: 'POST', body: doc })
		defaults.value = data.defaults
		locateDefaults.value = data.locate_defaults
		return data
	}

	return {
		monitorOnline, analyzerError, test, running, limits, reference, defaults, locateDefaults,
		pendingResults, profiles, results, loading, errored, errorMessage, starting, rejected,
		fetchStatus, startPolling, stopPolling, validate, start, cancel,
		fetchProfiles, saveProfile, deleteProfile, fetchResults, fetchResult, deleteResult,
		fetchDefaultsDoc, saveDefaults,
	}
})
