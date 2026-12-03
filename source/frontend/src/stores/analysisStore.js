// API layer for the Analysis page's tools (/api/analysis/*). Panels keep their
// own state; nothing is polled app-wide.
import { defineStore } from 'pinia'

async function request(path, { method = 'GET', body } = {}) {
	const res = await fetch(path, {
		method,
		cache: 'no-store',
		headers: body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
		body: body !== undefined ? JSON.stringify(body) : undefined,
	})
	let data = {}
	try {
		data = await res.json()
	} catch {
		// HTML error page; reported below
	}
	if (!res.ok || !data.success) {
		const err = new Error(data.message || `HTTP ${res.status}`)
		err.status = res.status
		throw err
	}
	return data
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

export const useAnalysisStore = defineStore('analysis', () => {
	/**
	 * Run a one-off measurement in the monitor and wait for it. It runs between
	 * monitoring sweeps (a second or two, longer during a test).
	 * `onStatus` receives 'queued' / 'running'.
	 */
	async function runJob(kind, params, { onStatus, timeoutMs = 60000 } = {}) {
		const { id } = await request('/api/analysis/job', { method: 'POST', body: { kind, params } })
		const end = Date.now() + timeoutMs
		while (Date.now() < end) {
			await sleep(400)
			const r = await request(`/api/analysis/job/${id}`)
			if (r.status === 'done') return r.result
			if (r.status === 'error') throw new Error(r.error || 'Measurement failed')
			onStatus?.(r.status)
		}
		throw new Error('The monitor did not answer in time (is an equipment test running?)')
	}

	const getLab = () => request('/api/analysis/lab')
	const setLab = (params) => request('/api/analysis/lab', { method: 'POST', body: { params } })
	const keepLab = () => request('/api/analysis/lab', { method: 'POST', body: { keepalive: true } })
	const stopLab = () => request('/api/analysis/lab', { method: 'DELETE' })

	const getOccupancy = (mode = 'baseline') => request(`/api/analysis/occupancy?mode=${mode}`)
	const getMasks = () => request('/api/analysis/masks')
	const saveMasks = (masks) => request('/api/analysis/masks', { method: 'POST', body: { masks } })
	const getCarriers = () => request('/api/analysis/carriers')
	const saveCarriers = (carriers) => request('/api/analysis/carriers', { method: 'POST', body: { carriers } })
	const getHealth = () => request('/api/analysis/health')
	const getBlindScan = () => request('/api/analysis/blindscan')
	const startBlindScan = (params) => request('/api/analysis/blindscan', { method: 'POST', body: { action: 'start', params } })
	const stopBlindScan = () => request('/api/analysis/blindscan', { method: 'POST', body: { action: 'stop' } })
	const getReport = (from, to) => request(`/api/report?${new URLSearchParams({ from, to })}`)

	return { runJob, getLab, setLab, keepLab, stopLab, getOccupancy, getMasks, saveMasks, getCarriers, saveCarriers, getHealth, getBlindScan, startBlindScan, stopBlindScan, getReport }
})
