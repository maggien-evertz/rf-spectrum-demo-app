import { ref, computed } from 'vue'
import { defineStore } from 'pinia'
import { usePrefsStore } from '@/stores/prefsStore'

const BASE = '/api/incidents'

/** A short two-tone alert, generated (no sound file to ship). Browsers only
 *  allow audio after the user has clicked somewhere on the page. */
let audioCtx = null
export function playAlertSound() {
	try {
		audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)()
		if (audioCtx.state === 'suspended') audioCtx.resume()
		const t0 = audioCtx.currentTime
		for (const [i, f] of [880, 1320].entries()) {
			const osc = audioCtx.createOscillator()
			const gain = audioCtx.createGain()
			osc.type = 'sine'
			osc.frequency.value = f
			const t = t0 + i * 0.18
			gain.gain.setValueAtTime(0.0001, t)
			gain.gain.exponentialRampToValueAtTime(0.25, t + 0.02)
			gain.gain.exponentialRampToValueAtTime(0.0001, t + 0.16)
			osc.connect(gain).connect(audioCtx.destination)
			osc.start(t)
			osc.stop(t + 0.17)
		}
	} catch {
		// no audio available
	}
}

// Registered RF anomalies, kept by server.py in data\incidents.json. Polled
// from the tail of the previous request (never setInterval), so a slow link
// can't stack requests behind each other. The interval and the new-incident
// sound are per-browser settings (prefsStore).
export const useIncidentsStore = defineStore('incidents', () => {
	const prefs = usePrefsStore()
	const incidents = ref([])
	let knownIds = null		// ids seen so far; null until the first load
	const loading = ref(true)
	const errored = ref(false)
	const errorMessage = ref('')

	let timer = null
	let generation = 0

	const activeCount = computed(() => incidents.value.filter((i) => i.status === 'active').length)

	async function request(url, options = {}) {
		const res = await fetch(url, { credentials: 'include', cache: 'no-store', ...options })
		let data = {}
		try {
			data = await res.json()
		} catch {
			// HTML error page; fall through to the status check
		}
		if (!res.ok || !data.success) throw new Error(data.message || `HTTP ${res.status}`)
		return data
	}

	async function fetchIncidents() {
		try {
			const data = await request(BASE)
			// Only incidents that appear while the app is open beep, not the
			// ones already there when it loads.
			const ids = new Set(data.incidents.map((i) => i.id))
			if (knownIds && prefs.incidents.sound
				&& data.incidents.some((i) => !knownIds.has(i.id) && i.status === 'active')) playAlertSound()
			knownIds = ids
			incidents.value = data.incidents
			errored.value = false
			errorMessage.value = ''
		} catch (e) {
			errored.value = true
			errorMessage.value = e.message
		} finally {
			loading.value = false
		}
	}

	function startPolling() {
		if (timer !== null) return
		const gen = ++generation
		const tick = async () => {
			await fetchIncidents()
			const ms = Math.max(1, Number(prefs.incidents.refreshS) || 3) * 1000
			if (gen === generation) timer = setTimeout(tick, ms)
		}
		timer = setTimeout(tick, 0)
	}

	function stopPolling() {
		generation++
		if (timer !== null) {
			clearTimeout(timer)
			timer = null
		}
	}

	async function update(id, changes) {
		const data = await request(`${BASE}/${id}`, {
			method: 'POST',
			headers: { 'Content-Type': 'application/json' },
			body: JSON.stringify(changes),
		})
		const i = incidents.value.findIndex((x) => x.id === id)
		if (i >= 0) incidents.value[i] = data.incident
	}

	const setStatus = (id, status) => update(id, { status })
	const setSeverity = (id, severity) => update(id, { severity })

	async function clear(all = false) {
		await request(`${BASE}${all ? '?all=1' : ''}`, { method: 'DELETE' })
		await fetchIncidents()
	}

	return {
		incidents, loading, errored, errorMessage, activeCount,
		fetchIncidents, startPolling, stopPolling, setStatus, setSeverity, clear,
	}
})
