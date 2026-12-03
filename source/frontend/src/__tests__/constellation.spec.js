// Tests for utils/constellation.js and the demod store's polling.
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'
import {
	constellationOrder, decodeIq, estimateSymbolRateMsps, formatFreqError, modcodsFor, plotScale, rmsRadius,
	sameSettings, signalQuality,
} from '@/utils/constellation'
import { MAX_BATCHES, useDemodStore } from '@/stores/demodStore'

const CODINGS = ['DVB-S QPSK-1/2', 'DVB-S QPSK-3/4', 'DSS QPSK-1/2', 'DVB-S2 QPSK-1/2', 'DVB-S2 8PSK-3/5', 'DVB-S2 32APSK-9/10']

describe('constellation utils', () => {
	it('decodes interleaved I/Q', () => {
		const iq = decodeIq([0.5, -0.5, 1, 0])
		expect(iq).toBeInstanceOf(Float32Array)
		expect(Array.from(iq)).toEqual([0.5, -0.5, 1, 0])
		expect(decodeIq(null).length).toBe(0)
	})

	it('scales to the bulk of the points, not one outlier', () => {
		const pts = []
		for (let k = 0; k < 1000; k++) pts.push(k % 2 ? 0.7 : -0.7, 0.7)
		pts.push(50, 50)
		expect(plotScale([Float32Array.from(pts)])).toBeCloseTo(0.7 * 1.15, 2)
		expect(plotScale([])).toBe(1)
	})

	it('finds the RMS ring of a QPSK batch', () => {
		const a = Math.SQRT1_2
		expect(rmsRadius(Float32Array.from([a, a, -a, a, -a, -a, a, -a]))).toBeCloseTo(1)
		expect(rmsRadius(new Float32Array(0))).toBeNull()
	})

	it('lists codings per standard, S2X borrowing S2', () => {
		expect(modcodsFor('DVB-S', CODINGS)).toEqual(['DVB-S QPSK-1/2', 'DVB-S QPSK-3/4'])
		expect(modcodsFor('DVB-S2X', CODINGS)).toEqual(modcodsFor('DVB-S2', CODINGS))
		expect(modcodsFor('DSS', CODINGS)).toEqual(['DSS QPSK-1/2'])
	})

	it('knows each coding\'s constellation size', () => {
		expect(constellationOrder('DVB-S QPSK-1/2')).toBe(4)
		expect(constellationOrder('DVB-S2 8PSK-3/5')).toBe(8)
		expect(constellationOrder('DVB-S2 32APSK-9/10')).toBe(32)
		expect(constellationOrder('')).toBeNull()
	})

	it('estimates symbol rate from a selection width', () => {
		expect(estimateSymbolRateMsps(36, 35)).toBeCloseTo(26.667, 3)
		expect(estimateSymbolRateMsps(0.5, 35)).toBe(1)
		expect(estimateSymbolRateMsps(200, 5, 45)).toBe(45)
		expect(estimateSymbolRateMsps(0)).toBeNull()
	})

	it('compares settings regardless of key order', () => {
		expect(sameSettings({ a: 1, b: 'x' }, { b: 'x', a: 1 })).toBe(true)
		expect(sameSettings({ a: 1 }, { a: 2 })).toBe(false)
		expect(sameSettings({ a: 1 }, null)).toBe(false)
	})

	it('formats signed offsets', () => {
		expect(formatFreqError(-77939)).toBe('−77.94 kHz')
		expect(formatFreqError(4)).toBe('+4 Hz')
		expect(formatFreqError(null)).toBe('—')
	})

	it('does not call noise a carrier just because the unit says lock', () => {
		expect(signalQuality({ lock: true, snr_db: 4.4 }).tone).toBe('warn')
		expect(signalQuality({ lock: false, snr_db: 12 }).tone).toBe('bad')
		const steady = [12, 12.2, 11.9].map((snr_db) => ({ snr_db }))
		expect(signalQuality({ lock: true, snr_db: 12 }, steady).tone).toBe('ok')
		const jumpy = [12, 5, 16].map((snr_db) => ({ snr_db }))
		expect(signalQuality({ lock: true, snr_db: 12 }, jumpy).text).toMatch(/unsteady/)
	})
})

function jsonResponse(body, status = 200) {
	return Promise.resolve({ ok: status < 400, status, json: () => Promise.resolve(body) })
}

const SETTINGS = { frequency_mhz: 1550, modulation_standard: 'DVB-S', modcod: 'DVB-S QPSK-1/2', symbol_rate_msps: 20 }

describe('demodStore', () => {
	beforeEach(() => {
		setActivePinia(createPinia())
		vi.useFakeTimers()
	})
	afterEach(() => {
		vi.useRealTimers()
		vi.unstubAllGlobals()
	})

	it('keeps I/Q batches for the current settings only, and asks for points once', async () => {
		let seq = 1
		let resultSettings = SETTINGS
		const urls = []
		vi.stubGlobal('fetch', vi.fn((url) => {
			urls.push(url)
			const since = Number(new URL(url, 'http://x').searchParams.get('since'))
			return jsonResponse({
				success: true, request: { settings: SETTINGS }, available: true, defaults: SETTINGS,
				capabilities: { modulation_codings: CODINGS }, result_settings: resultSettings,
				latest: { seq, lock: true, snr_db: 9, ...(since === seq ? {} : { iq: [0.1, 0.2, 0.3, 0.4] }) },
				series: [{ seq, snr_db: 9 }],
			})
		}))
		const store = useDemodStore()
		await store.startPolling()
		expect(store.batches).toHaveLength(1)
		expect(store.latest.snr_db).toBe(9)

		await vi.advanceTimersByTimeAsync(1000)
		expect(urls.at(-1)).toContain('since=1')
		expect(store.batches).toHaveLength(1)        // same result: no duplicate batch

		seq = 2
		await vi.advanceTimersByTimeAsync(1000)
		expect(store.batches.map((b) => b.seq)).toEqual([1, 2])

		// A result for other settings is not shown.
		seq = 3
		resultSettings = { ...SETTINGS, frequency_mhz: 999 }
		await vi.advanceTimersByTimeAsync(1000)
		expect(store.latest).toBeNull()
		expect(store.batches.map((b) => b.seq)).toEqual([1, 2])
		store.stopPolling()
	})

	it('caps the number of batches kept', async () => {
		let seq = 0
		vi.stubGlobal('fetch', vi.fn(() => {
			seq++
			return jsonResponse({ success: true, request: { settings: SETTINGS }, result_settings: SETTINGS, latest: { seq, iq: [1, 1] } })
		}))
		const store = useDemodStore()
		await store.startPolling()
		await vi.advanceTimersByTimeAsync(1000 * (MAX_BATCHES + 3))
		expect(store.batches).toHaveLength(MAX_BATCHES)
		store.stopPolling()
	})

	it('start clears old points and surfaces a refusal', async () => {
		vi.stubGlobal('fetch', vi.fn((url, init) => {
			const body = JSON.parse(init.body)
			if (body.settings.frequency_mhz > 6730) return jsonResponse({ success: false, message: 'Frequency must be between 1.5 and 6730 MHz' }, 400)
			return jsonResponse({ success: true, request: { settings: body.settings } })
		}))
		const store = useDemodStore()
		store.batches = [{ seq: 1, iq: new Float32Array(2) }]
		await store.start(SETTINGS)
		expect(store.batches).toEqual([])
		expect(store.request.settings.frequency_mhz).toBe(1550)
		await expect(store.start({ ...SETTINGS, frequency_mhz: 9000 })).rejects.toThrow('6730 MHz')
	})

	it('keeps a prefill and fills in the rest from the defaults', async () => {
		vi.stubGlobal('fetch', vi.fn(() => jsonResponse({ success: true, request: null, defaults: SETTINGS })))
		const store = useDemodStore()
		store.prefill({ frequency_mhz: 1210.5 })
		await store.fetchStatus()
		expect(store.draft).toEqual({ ...SETTINGS, frequency_mhz: 1210.5 })
	})
})
