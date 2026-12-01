import { ref, shallowRef } from 'vue'
import { defineStore } from 'pinia'
import { decodeIq, sameSettings } from '@/utils/constellation'

const BASE = '/api/spectrum'
const POLL_MS = 500
const KEEPALIVE_MS = 10000
export const MAX_BATCHES = 8

// The signal analyzer (constellation) running inside spectrum_monitor.py. One
// analysis takes ~4.5 s on the unit, so polling every 0.5 s shows each one
// promptly; `since` keeps the 4096 I/Q points out of every poll but the first
// after a new result. Like the waterfall focus, the request lapses unless this
// page keeps renewing it, so nobody leaves the analyzer tied up by accident.
export const useDemodStore = defineStore('demod', () => {
	const request = ref(null)
	const available = ref(true)
	const capabilities = ref(null)
	const defaults = ref(null)
	const rollOffs = ref(['5', '10', '15', '20', '25', '30', '35'])
	const resultSettings = ref(null)
	const error = ref(null)
	const analysisMs = ref(null)
	const latest = ref(null)
	const series = ref([])
	const equipmentTest = ref(null)
	const batches = shallowRef([])    // [{seq, iq: Float32Array}], newest last
	const draft = ref(null)           // the settings form; a waterfall selection can prefill it
	const loading = ref(false)
	const errored = ref(false)
	const errorMessage = ref('')

	let timer = null
	let polling = false
	let generation = 0
	let lastSeq = null
	let lastKeepalive = 0

	async function call(path, { method = 'GET', body } = {}) {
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
			// HTML error page; the status check below reports it
		}
		if (!res.ok || !data.success) throw new Error(data.message || `HTTP ${res.status}`)
		return data
	}

	async function fetchStatus(gen = generation) {
		try {
			const qs = lastSeq != null ? `?since=${lastSeq}` : ''
			const data = await call(`demod${qs}`)
			if (gen !== generation) return
			request.value = data.request
			available.value = data.available !== false
			capabilities.value = data.capabilities
			defaults.value = data.defaults
			if (data.roll_offs?.length) rollOffs.value = data.roll_offs
			resultSettings.value = data.result_settings
			error.value = data.error
			analysisMs.value = data.analysis_ms
			equipmentTest.value = data.equipment_test
			const current = sameSettings(data.result_settings, data.request?.settings)
			latest.value = current ? data.latest : null
			series.value = current ? data.series || [] : []
			if (current && data.latest?.iq && data.latest.seq !== lastSeq) {
				batches.value = [...batches.value, { seq: data.latest.seq, iq: decodeIq(data.latest.iq) }].slice(-MAX_BATCHES)
				lastSeq = data.latest.seq
			}
			// The form starts from the running analysis (or the defaults); a
			// prefill that arrived before the first poll keeps its fields.
			const base = data.request?.settings || data.defaults
			if (base && (!draft.value || Object.keys(base).some((k) => !(k in draft.value)))) {
				draft.value = { ...base, ...(draft.value || {}) }
			}
			errored.value = false
			errorMessage.value = ''
		} catch (err) {
			errored.value = true
			errorMessage.value = err.message || String(err)
		}
		if (request.value && Date.now() - lastKeepalive > KEEPALIVE_MS) keepalive()
	}

	async function keepalive() {
		lastKeepalive = Date.now()
		try {
			request.value = (await call('demod', { method: 'POST', body: { keepalive: true } })).request
		} catch {
			// next poll retries
		}
	}

	function scheduleNext(gen) {
		if (gen !== generation || !polling) return
		timer = setTimeout(async () => {
			await fetchStatus(gen)
			scheduleNext(gen)
		}, POLL_MS)
	}

	async function startPolling() {
		if (polling) return
		polling = true
		const gen = generation
		loading.value = true
		await fetchStatus(gen)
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

	function clearPoints() {
		batches.value = []
		lastSeq = null
	}

	/** Start (or retune) the analysis; throws with the server's message on refusal. */
	async function start(settings) {
		const data = await call('demod', { method: 'POST', body: { settings } })
		lastKeepalive = Date.now()
		request.value = data.request
		// Points from other settings don't belong in this picture.
		clearPoints()
		latest.value = null
		series.value = []
		return data.request
	}

	async function stop() {
		await call('demod', { method: 'DELETE' })
		request.value = null
	}

	function prefill(patch) {
		draft.value = { ...(draft.value || defaults.value || {}), ...patch }
	}

	return {
		request, available, capabilities, defaults, rollOffs, resultSettings, error, analysisMs, latest, series,
		equipmentTest, batches, draft, loading, errored, errorMessage,
		fetchStatus, startPolling, stopPolling, start, stop, clearPoints, prefill,
	}
})
