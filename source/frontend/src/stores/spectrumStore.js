import { ref, computed } from 'vue'
import { defineStore } from 'pinia'

const BASE = '/api/spectrum'

// The RF spectrum page's window onto spectrum_monitor.py. The monitor writes a
// state file each sweep and the server just hands it over, so polling here is
// cheap -- but it still follows the app-wide rule of scheduling the next poll
// from the tail of the last one, never setInterval (see CLAUDE.md invariant 5).
export const useSpectrumStore = defineStore('spectrum', () => {
	const state = ref(null)
	const config = ref(null)
	const monitorOnline = ref(false)
	const loading = ref(false)
	const errored = ref(false)
	const errorMessage = ref('')
	const saving = ref(false)

	let timer = null
	let polling = false
	let generation = 0

	const status = computed(() => {
		if (!monitorOnline.value) return 'offline'
		return state.value?.status || 'offline'
	})

	async function fetchStatus() {
		try {
			// `since`: the server leaves the ~70 KB state out when the monitor
			// hasn't written a newer one -- most polls, at several per second.
			const since = state.value?.updated_epoch
			const qs = since != null ? `?since=${encodeURIComponent(since)}` : ''
			const res = await fetch(`${BASE}/status${qs}`, { credentials: 'include', cache: 'no-store' })
			if (!res.ok) throw new Error(`HTTP ${res.status}`)
			const data = await res.json()
			if (!data.success) throw new Error(data.message || 'Request failed')
			if (!data.unchanged) state.value = data.state
			config.value = data.config
			monitorOnline.value = !!data.monitor_online
			errored.value = false
			errorMessage.value = ''
		} catch (err) {
			errored.value = true
			errorMessage.value = err.message || String(err)
		}
	}

	function scheduleNext(ms, gen) {
		if (gen !== generation || !polling) return
		timer = setTimeout(async () => {
			await fetchStatus()
			scheduleNext(ms, gen)
		}, ms)
	}

	async function startPolling(ms = 2000) {
		if (polling) return
		polling = true
		const gen = generation
		loading.value = true
		await fetchStatus()
		loading.value = false
		scheduleNext(ms, gen)
	}

	function stopPolling() {
		polling = false
		generation++
		if (timer !== null) {
			clearTimeout(timer)
			timer = null
		}
	}

	async function post(path, body) {
		const res = await fetch(`${BASE}/${path}`, {
			method: 'POST',
			credentials: 'include',
			headers: { 'Content-Type': 'application/json' },
			body: JSON.stringify(body ?? {}),
		})
		let data = {}
		try {
			data = await res.json()
		} catch {
			// a 413/500 answers with an HTML page; fall through to the status check
		}
		if (!res.ok || !data.success) {
			throw new Error(data.message || `HTTP ${res.status}`)
		}
		return data
	}

	/** Partial update; resolves to the saved (password-free) config. */
	async function saveConfig(update) {
		saving.value = true
		try {
			const data = await post('config', update)
			config.value = data.config
			return data.config
		} finally {
			saving.value = false
		}
	}

	async function clearHistory() {
		await post('history/clear')
	}

	async function requestBaseline() {
		await post('baseline')
		await fetchStatus()
	}

	/** The analyzer's own IPv4 settings, read from the unit itself. */
	async function fetchNetwork() {
		const res = await fetch(`${BASE}/network`, { credentials: 'include', cache: 'no-store' })
		let data = {}
		try {
			data = await res.json()
		} catch {
			// HTML error page; fall through
		}
		if (!res.ok || !data.success) throw new Error(data.message || `HTTP ${res.status}`)
		return data.network
	}

	/** Changes the unit's IP (restarting it if needed) and points this app at the new address. */
	async function setNetwork({ address, netmask, gateway }) {
		const data = await post('network', { address, netmask, gateway })
		if (data.config) config.value = data.config
		return data
	}

	return {
		state, config, monitorOnline, status, loading, errored, errorMessage, saving,
		fetchStatus, startPolling, stopPolling, saveConfig, requestBaseline, clearHistory,
		fetchNetwork, setNetwork,
	}
})
