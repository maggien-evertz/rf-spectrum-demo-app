// Tests for utils/rfTest.js (formatting, input safety, CSV, report) and the RF test store.
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'
import {
	dbmToWatts, escapeHtml, formatFreqError, formatHz, inputSafety, reportHtml, resultsCsvRows,
	secondsUntil, spectrumSvg, toleranceHz, wattsToDbm,
} from '@/utils/rfTest'
import { useRfTestStore } from '@/stores/rfTestStore'

const LIMITS = { max_operating_input_dbm: 5, max_safe_input_dbm: 10, accurate_input_dbm: [-68, -8] }

describe('rfTest utils', () => {
	it('converts power units both ways', () => {
		expect(dbmToWatts(30)).toBeCloseTo(1)
		expect(dbmToWatts(37)).toBeCloseTo(5.01, 2)
		expect(wattsToDbm(5)).toBeCloseTo(36.99, 2)
		expect(wattsToDbm(0)).toBeNull()
	})

	it('flags an attenuator too small for the transmitter', () => {
		const bad = inputSafety({ power_max_dbm: 37, path_loss_db: 20 }, LIMITS)
		expect(bad.tone).toBe('bad')
		expect(bad.message).toMatch(/at least 42 dB/)
		expect(inputSafety({ power_max_dbm: 37, path_loss_db: 50 }, LIMITS).tone).toBe('ok')
		expect(inputSafety({ power_max_dbm: 37, path_loss_db: 40 }, LIMITS).tone).toBe('warn')
		expect(inputSafety({ power_max_dbm: '', path_loss_db: 40 }, LIMITS).level).toBeNull()
	})

	it('resolves tolerance in Hz for every unit', () => {
		expect(toleranceHz({ tolerance: 2.5, tolerance_unit: 'khz' })).toBe(2500)
		expect(toleranceHz({ tolerance: 2, tolerance_unit: 'ppm', frequency_mhz: 450 })).toBe(900)
		expect(toleranceHz({ tolerance: 50, tolerance_unit: 'hz' })).toBe(50)
	})

	it('formats signed frequency errors', () => {
		expect(formatHz(-1234)).toBe('−1234 Hz')
		expect(formatHz(25000)).toBe('+25.00 kHz')
		expect(formatFreqError(300, 0.648)).toBe('+300 Hz (+0.65 ppm)')
	})

	it('counts down to a phase end without going negative', () => {
		expect(secondsUntil('2026-01-01T00:00:10Z', Date.parse('2026-01-01T00:00:07.5Z'))).toBe(3)
		expect(secondsUntil('2026-01-01T00:00:10Z', Date.parse('2026-01-01T00:01:00Z'))).toBe(0)
	})

	it('guards operator text in the CSV against formula injection', () => {
		const rows = resultsCsvRows([{ started_at: 'x', verdict: 'fail', equipment_name: '=HYPERLINK("x")', serial: '-5', freq_error_hz: -40, failed_checks: ['Output power'] }])
		const col = (name) => rows[0].indexOf(name)
		expect(rows[0][0]).toBe('Started (UTC)')
		expect(rows[1][col('Equipment')].startsWith('"\'=')).toBe(true)
		expect(rows[1][col('Serial')]).toBe("'-5")
		expect(rows[1][col('Error (Hz)')]).toBe('-40')
	})

	it('escapes everything the report interpolates', () => {
		expect(escapeHtml('<img src=x onerror=1>')).toBe('&lt;img src=x onerror=1&gt;')
		const html = reportHtml({
			id: 'rft_00000001', verdict: 'pass', summary: 'ok', started_at: '2026-01-01T00:00:00Z',
			finished_at: '2026-01-01T00:00:10Z', equipment: { name: '<script>alert(1)</script>' },
			params: { frequency_mhz: 100, tolerance: 1, tolerance_unit: 'khz' }, checks: [], measurements: {},
		})
		expect(html).not.toContain('<script>alert')
		expect(html).toContain('&lt;script&gt;')
	})

	it('handles frequency-hopping results in tolerance, CSV and the report', () => {
		const p = { signal_type: 'hopping', band_low_mhz: 902, band_high_mhz: 928, tolerance: 1, tolerance_unit: 'ppm', channel_bw_khz: 500 }
		expect(toleranceHz(p)).toBeCloseTo(915)
		const rows = resultsCsvRows([{ verdict: 'pass', signal_type: 'hopping', band_low_mhz: 902, band_high_mhz: 928, channels_seen: 23 }])
		const header = rows[0]
		expect(rows[1][header.indexOf('Channels seen')]).toBe('23')
		expect(rows[1][header.indexOf('Signal type')]).toBe('hopping')
		const html = reportHtml({
			id: 'rft_00000002', verdict: 'pass', summary: 'ok', started_at: '2026-01-01T00:00:00Z', finished_at: '2026-01-01T00:00:10Z',
			equipment: { name: 'RFID' }, params: p, checks: [],
			measurements: { band_edge_low_mhz: 902.1, band_edge_high_mhz: 927.9, channels_seen: 23 },
			spectrum: { start_mhz: 898, step_mhz: 0.1, average: [-100, -40, -100], maxhold: [-95, -35, -95] },
		})
		expect(html).toContain('Frequency hopping, band 902–928 MHz')
		expect(html).toContain('Distinct channels')
		expect(html).not.toContain('Frequency error')
	})

	it('draws a spectrum SVG only when there is data', () => {
		expect(spectrumSvg(null)).toBe('')
		const svg = spectrumSvg({ start_mhz: 100, step_mhz: 0.001, average: [-100, -50, -100], maxhold: [-95, -45, -95] }, { targetMhz: 100.001, toleranceHz: 500 })
		expect(svg).toContain('<svg')
		expect(svg.match(/<path/g)).toHaveLength(2)
	})
})

function jsonResponse(body, status = 200) {
	return Promise.resolve({ ok: status < 400, status, json: () => Promise.resolve(body) })
}

const STATUS = (test = null) => ({
	success: true, monitor_online: true, test, limits: LIMITS, defaults: { tolerance: 2.5 }, pending_results: 0,
})

describe('rfTestStore', () => {
	beforeEach(() => {
		setActivePinia(createPinia())
		vi.useFakeTimers()
	})
	afterEach(() => {
		vi.useRealTimers()
		vi.unstubAllGlobals()
	})

	function routedFetch(statusBody) {
		return vi.fn((url) => {
			if (url.endsWith('/status')) return jsonResponse(statusBody())
			if (url.endsWith('/profiles')) return jsonResponse({ success: true, profiles: [] })
			if (url.endsWith('/results')) return jsonResponse({ success: true, results: [{ id: 'rft_1' }] })
			return jsonResponse({ success: false, message: 'unexpected' }, 404)
		})
	}

	it('polls fast while a test runs and slowly when idle', async () => {
		let test = { id: 'rft_a', mode: 'test', phase: 'measuring' }
		const fetchMock = routedFetch(() => STATUS(test))
		vi.stubGlobal('fetch', fetchMock)
		const store = useRfTestStore()
		await store.startPolling()
		const statusCalls = () => fetchMock.mock.calls.filter(([u]) => u.endsWith('/status')).length
		expect(store.running).toBe(true)
		await vi.advanceTimersByTimeAsync(700)
		expect(statusCalls()).toBe(2)

		test = { id: 'rft_a', mode: 'test', phase: 'done' }
		await vi.advanceTimersByTimeAsync(700)
		expect(store.running).toBe(false)
		// a finished test refreshes the history once
		expect(fetchMock.mock.calls.filter(([u]) => u.endsWith('/results')).length).toBe(2)
		await vi.advanceTimersByTimeAsync(1000)
		expect(statusCalls()).toBe(3)
		await vi.advanceTimersByTimeAsync(1500)
		expect(statusCalls()).toBe(4)
		store.stopPolling()
	})

	it('surfaces a refused start with the server message', async () => {
		vi.stubGlobal('fetch', vi.fn(() => jsonResponse({ success: false, message: 'Use at least 42 dB of attenuation.' }, 400)))
		const store = useRfTestStore()
		await expect(store.start({ params: { frequency_mhz: 450 } })).rejects.toThrow('42 dB')
		expect(store.starting).toBe(false)
	})

	it('waits for the monitor to pick up a started test', async () => {
		let calls = 0
		vi.stubGlobal('fetch', vi.fn((url, init) => {
			if (url.endsWith('/start')) {
				expect(JSON.parse(init.body).params.frequency_mhz).toBe(450)
				return jsonResponse({ success: true, test_id: 'rft_b', warnings: [] }, 202)
			}
			calls++
			return jsonResponse(STATUS(calls >= 2 ? { id: 'rft_b', mode: 'test', phase: 'background' } : null))
		}))
		const store = useRfTestStore()
		const p = store.start({ params: { frequency_mhz: 450 } })
		await vi.advanceTimersByTimeAsync(1000)
		await p
		expect(store.test.id).toBe('rft_b')
		expect(calls).toBe(2)
	})

	it('reports a start the monitor refused instead of doing nothing', async () => {
		vi.stubGlobal('fetch', vi.fn((url) => {
			if (url.endsWith('/start')) return jsonResponse({ success: true, test_id: 'rft_c', warnings: [] }, 202)
			return jsonResponse({ ...STATUS(null), rejected: { test_id: 'rft_c', message: 'Hop channel width 20000 kHz is more than half the band.' } })
		}))
		const store = useRfTestStore()
		const p = store.start({ params: { frequency_mhz: 915 } }).catch((e) => e)
		await vi.advanceTimersByTimeAsync(500)
		expect((await p).message).toMatch(/refused the test: Hop channel width/)
	})

	it('says so when the monitor never picks the test up', async () => {
		vi.stubGlobal('fetch', vi.fn((url) => (url.endsWith('/start')
			? jsonResponse({ success: true, test_id: 'rft_d', warnings: [] }, 202)
			: jsonResponse(STATUS(null)))))
		const store = useRfTestStore()
		const p = store.start({ params: { frequency_mhz: 915 } }).catch((e) => e)
		await vi.advanceTimersByTimeAsync(7000)
		expect((await p).message).toMatch(/has not picked up/)
		expect(store.starting).toBe(false)
	})
})
