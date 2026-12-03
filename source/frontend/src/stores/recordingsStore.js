// Band recordings (/api/recordings): the library, the running recording and the
// start/stop commands. spectrum_monitor.py does the sweeping, so a recording
// continues with the page closed. The player fetches playback rows itself.
import { ref } from 'vue'
import { defineStore } from 'pinia'

const BASE = '/api/recordings'

async function request(path, { method = 'GET', body } = {}) {
	const res = await fetch(`${BASE}${path}`, {
		method,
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

export const useRecordingsStore = defineStore('recordings', () => {
	const recordings = ref([])
	const active = ref(null)
	const rejected = ref(null)
	const last = ref(null)
	const monitorOnline = ref(true)
	const equipmentTest = ref(null)
	const diskFree = ref(null)
	const limits = ref(null)
	const defaults = ref(null)
	const loading = ref(true)
	const error = ref('')

	let timer = null
	let users = 0

	async function fetchList() {
		try {
			const data = await request('')
			recordings.value = data.recordings
			active.value = data.active
			rejected.value = data.rejected
			last.value = data.last
			monitorOnline.value = data.monitor_online
			equipmentTest.value = data.equipment_test
			diskFree.value = data.disk_free_bytes
			limits.value = data.limits
			defaults.value = data.defaults
			error.value = ''
		} catch (e) {
			error.value = e.message
		} finally {
			loading.value = false
		}
	}

	function startPolling(ms = 1000) {
		users++
		if (timer) return
		fetchList()
		timer = setInterval(fetchList, ms)
	}

	function stopPolling() {
		users = Math.max(0, users - 1)
		if (!users && timer) {
			clearInterval(timer)
			timer = null
		}
	}

	/** Returns {id, command_id}; the monitor picks it up within a second. */
	async function start(params) {
		const data = await request('/start', { method: 'POST', body: params })
		await fetchList()
		return data
	}

	async function stop(id) {
		await request('/stop', { method: 'POST', body: { id } })
		setTimeout(fetchList, 600)
	}

	async function update(id, changes) {
		const data = await request(`/${id}`, { method: 'POST', body: changes })
		const i = recordings.value.findIndex((r) => r.id === id)
		if (i >= 0) recordings.value[i] = data.recording
		return data.recording
	}

	async function remove(id) {
		await request(`/${id}`, { method: 'DELETE' })
		recordings.value = recordings.value.filter((r) => r.id !== id)
	}

	const fetchTimes = (id, from = 0) => request(`/${id}/times?from=${from}`)
	const fetchRows = (id, from, count) => request(`/${id}/rows?from=${from}&count=${count}`)
	const fetchOverview = (id, bins) => request(`/${id}/overview?bins=${bins}`)
	const csvUrl = (id) => `${BASE}/${id}/export.csv`

	return {
		recordings, active, rejected, last, monitorOnline, equipmentTest, diskFree, limits, defaults, loading, error,
		fetchList, startPolling, stopPolling, start, stop, update, remove,
		fetchTimes, fetchRows, fetchOverview, csvUrl,
	}
})
