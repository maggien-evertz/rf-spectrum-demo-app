import { ref, shallowRef } from 'vue'
import { defineStore } from 'pinia'
import { DEFAULT_QUANT, decodeRow, sameGrid } from '@/utils/waterfall'

const BASE = '/api/spectrum'
const KEEPALIVE_MS = 10000

// Waterfall rows from spectrum_monitor.py. Each poll asks only for rows after
// the last one held (`since`), so steady-state traffic is a row or two. Rows
// are decoded once and kept in a shallowRef: the canvas re-renders on the
// array identity changing, and Vue never deep-proxies thousands of bytes.
export const useWaterfallStore = defineStore('waterfall', () => {
	const stream = ref('full')
	const rows = shallowRef([])
	const latestSeq = ref(null)
	const maxRows = ref(480)
	const quant = ref(DEFAULT_QUANT)
	const focus = ref(null)
	const focusState = ref(null)
	const equipmentTest = ref(null)
	const scanIntervalS = ref(2)
	const focusIntervalS = ref(0.5)
	const lastRowAt = ref(null)
	const loading = ref(false)
	const errored = ref(false)
	const errorMessage = ref('')

	let timer = null
	let polling = false
	let generation = 0
	let lastKeepalive = 0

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
			// HTML error page; the status check below reports it
		}
		if (!res.ok || !data.success) throw new Error(data.message || `HTTP ${res.status}`)
		return data
	}

	function merge(incoming, reset) {
		const decoded = incoming.map(decodeRow)
		let next = reset ? decoded : rows.value.concat(decoded)
		const last = next[next.length - 1]
		// Rows on another grid (new focus span) can't share one picture.
		if (last) next = next.filter((r) => sameGrid(r, last))
		if (next.length > maxRows.value) next = next.slice(next.length - maxRows.value)
		rows.value = next
		if (decoded.length) lastRowAt.value = Date.now()
	}

	async function fetchRows(gen = generation) {
		const want = stream.value
		const since = latestSeq.value
		try {
			const qs = new URLSearchParams({ stream: want })
			if (since != null) qs.set('since', String(since))
			const data = await request(`waterfall?${qs}`)
			// A stream switch while this was in flight makes the answer stale.
			if (gen !== generation || want !== stream.value) return
			maxRows.value = data.max_rows || maxRows.value
			quant.value = data.quant || DEFAULT_QUANT
			focus.value = data.focus
			focusState.value = data.focus_state
			equipmentTest.value = data.equipment_test
			scanIntervalS.value = data.scan_interval_s || scanIntervalS.value
			focusIntervalS.value = data.focus_interval_s || focusIntervalS.value
			if (data.reset || data.rows.length) merge(data.rows, data.reset)
			latestSeq.value = data.latest_seq ?? latestSeq.value
			errored.value = false
			errorMessage.value = ''
		} catch (err) {
			errored.value = true
			errorMessage.value = err.message || String(err)
		}
		if (stream.value === 'focus' && focus.value && Date.now() - lastKeepalive > KEEPALIVE_MS) {
			keepalive()
		}
	}

	async function keepalive() {
		lastKeepalive = Date.now()
		try {
			const data = await request('focus', { method: 'POST', body: { keepalive: true } })
			focus.value = data.focus
		} catch {
			// next poll retries
		}
	}

	// Faster than the monitor produces rows (~3/s focus, ~1.5/s full span), so a
	// new row is on screen within ~0.25 s of being written. An empty poll is a
	// few hundred bytes (`since`), and extra viewers never add analyzer load:
	// they only read what the one monitor has already written.
	const POLL_MS = 250
	function intervalMs() {
		return POLL_MS
	}

	function scheduleNext(gen) {
		if (gen !== generation || !polling) return
		timer = setTimeout(async () => {
			await fetchRows(gen)
			scheduleNext(gen)
		}, intervalMs())
	}

	async function startPolling() {
		if (polling) return
		polling = true
		const gen = generation
		loading.value = true
		await fetchRows(gen)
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

	async function setStream(name) {
		if (name === stream.value) return
		const wasPolling = polling
		stopPolling()
		stream.value = name
		rows.value = []
		latestSeq.value = null
		lastRowAt.value = null
		if (wasPolling) await startPolling()
	}

	/** Point the analyzer's focus sweeps at [lo, hi] MHz and switch to that stream. */
	async function requestFocus(lo, hi) {
		const data = await request('focus', { method: 'POST', body: { low_mhz: lo, high_mhz: hi } })
		focus.value = data.focus
		lastKeepalive = Date.now()
		if (stream.value === 'focus') {
			// Same stream, new grid: drop the old span's rows now rather than on the next row.
			rows.value = []
			latestSeq.value = null
		} else {
			await setStream('focus')
		}
		return data.focus
	}

	async function stopFocus() {
		await request('focus', { method: 'DELETE' })
		focus.value = null
	}

	return {
		stream, rows, latestSeq, maxRows, quant, focus, focusState, equipmentTest, scanIntervalS,
		focusIntervalS, lastRowAt, loading, errored, errorMessage,
		fetchRows, startPolling, stopPolling, setStream, requestFocus, stopFocus,
	}
})
