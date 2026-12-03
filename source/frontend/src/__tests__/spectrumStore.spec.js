// Tests for the spectrum store's polling and merging of chart lines.
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'
import { useSpectrumStore } from '@/stores/spectrumStore'

function jsonResponse(body, status = 200) {
	return Promise.resolve({ ok: status < 400, status, json: () => Promise.resolve(body) })
}

const STATUS = {
	success: true,
	monitor_online: true,
	state: { status: 'monitoring', active: [], pending: [] },
	config: { host: '192.168.10.25', has_password: true },
}

describe('spectrumStore', () => {
	beforeEach(() => {
		setActivePinia(createPinia())
		vi.useFakeTimers()
	})
	afterEach(() => {
		vi.useRealTimers()
		vi.unstubAllGlobals()
	})

	it('polls from the tail of the previous request and stops cleanly', async () => {
		const fetchMock = vi.fn(() => jsonResponse(STATUS))
		vi.stubGlobal('fetch', fetchMock)
		const store = useSpectrumStore()

		await store.startPolling(2000)
		expect(fetchMock).toHaveBeenCalledTimes(1)
		expect(store.status).toBe('monitoring')

		await vi.advanceTimersByTimeAsync(2000)
		expect(fetchMock).toHaveBeenCalledTimes(2)

		store.stopPolling()
		await vi.advanceTimersByTimeAsync(10000)
		expect(fetchMock).toHaveBeenCalledTimes(2)
	})

	it('asks only for a newer state and keeps its own on an unchanged reply', async () => {
		const urls = []
		let reply = { ...STATUS, state: { ...STATUS.state, updated_epoch: 1795465314.627 } }
		vi.stubGlobal('fetch', vi.fn((url) => {
			urls.push(url)
			return jsonResponse(reply)
		}))
		const store = useSpectrumStore()
		await store.fetchStatus()
		expect(urls[0]).toBe('/api/spectrum/status')
		reply = { success: true, monitor_online: true, unchanged: true, config: STATUS.config }
		await store.fetchStatus()
		expect(urls[1]).toBe('/api/spectrum/status?since=1795465314.627')
		expect(store.state.updated_epoch).toBe(1795465314.627)
		expect(store.status).toBe('monitoring')
	})

	it('merges chart lines that arrive only when they change', async () => {
		const urls = []
		const trace = { start_mhz: 1.5, step_mhz: 4.5, bins: 8001, current: [-90, -91], lines: { base_rev: 3, cfar_rev: 7, has_base: true, has_cfar: true } }
		let reply = {
			...STATUS, state: { ...STATUS.state, updated_epoch: 1, trace },
			lines: { base: { rev: 3, grid: [1.5, 4.5, 8001], baseline: [-95, -95], threshold: [-80, -80] }, cfar: { rev: 7, grid: [1.5, 4.5, 8001], cfar: [-85, -85] } },
		}
		vi.stubGlobal('fetch', vi.fn((url) => { urls.push(url); return jsonResponse(reply) }))
		const store = useSpectrumStore()
		await store.fetchStatus()
		expect(store.state.trace.baseline).toEqual([-95, -95])
		expect(store.state.trace.threshold).toEqual([-80, -80])
		expect(store.state.trace.cfar).toEqual([-85, -85])
		// next poll: new state, lines unchanged -> not resent, still merged
		reply = { ...STATUS, state: { ...STATUS.state, updated_epoch: 2, trace: { ...trace, current: [-89, -90] } } }
		await store.fetchStatus()
		expect(urls[1]).toBe('/api/spectrum/status?since=1&base_rev=3&cfar_rev=7')
		expect(store.state.trace.current).toEqual([-89, -90])
		expect(store.state.trace.baseline).toEqual([-95, -95])
		// relearning: the state says there is no baseline -> not shown even though a copy is held
		reply = { ...STATUS, state: { ...STATUS.state, updated_epoch: 3, trace: { ...trace, lines: { ...trace.lines, has_base: false } } } }
		await store.fetchStatus()
		expect(store.state.trace.baseline).toBeNull()
		expect(store.state.trace.cfar).toEqual([-85, -85])
	})

	it('reports offline when the monitor process is not running', async () => {
		vi.stubGlobal('fetch', vi.fn(() => jsonResponse({ ...STATUS, monitor_online: false })))
		const store = useSpectrumStore()
		await store.fetchStatus()
		expect(store.status).toBe('offline')
	})

	it('flags a failed status request without throwing', async () => {
		vi.stubGlobal('fetch', vi.fn(() => jsonResponse({}, 500)))
		const store = useSpectrumStore()
		await store.fetchStatus()
		expect(store.errored).toBe(true)
		expect(store.errorMessage).toContain('500')
	})

	it('surfaces the server validation message on a rejected save', async () => {
		vi.stubGlobal('fetch', vi.fn(() => jsonResponse(
			{ success: false, message: 'detection.min_hit_ratio must be between 0.05 and 1.0' }, 400)))
		const store = useSpectrumStore()
		await expect(store.saveConfig({ detection: { min_hit_ratio: 2 } }))
			.rejects.toThrow('min_hit_ratio')
		expect(store.saving).toBe(false)
	})

	it('sends saves as JSON with the session cookie', async () => {
		const fetchMock = vi.fn(() => jsonResponse({ success: true, config: { host: 'x' } }))
		vi.stubGlobal('fetch', fetchMock)
		const store = useSpectrumStore()
		await store.saveConfig({ host: 'x' })
		const [url, init] = fetchMock.mock.calls[0]
		expect(url).toBe('/api/spectrum/config')
		expect(init.credentials).toBe('include')
		expect(JSON.parse(init.body)).toEqual({ host: 'x' })
		expect(store.config.host).toBe('x')
	})
})
