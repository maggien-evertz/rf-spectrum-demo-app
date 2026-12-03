// Tests for utils/waterfall.js (row decoding, colour, peaks, ticks) and the waterfall store.
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'
import {
	autoRange, bandAt, buildLut, clampView, colAt, decodeRow, findPeak, maxHold, niceTicks,
	occupancy, paletteColor, toDbm, toQ,
} from '@/utils/waterfall'
import { useWaterfallStore } from '@/stores/waterfallStore'

function encode(bytes) {
	return btoa(String.fromCharCode(...bytes))
}

function row(seq, bytes, { start = 900, step = 0.05 } = {}) {
	return { seq, t: 1000 + seq, start_mhz: start, step_mhz: step, n: bytes.length, d: encode(bytes) }
}

const floorQ = toQ(-100)

describe('waterfall utils', () => {
	it('decodes rows and maps bytes to dBm', () => {
		const r = decodeRow(row(1, [0, 100, 255]))
		expect(Array.from(r.q)).toEqual([0, 100, 255])
		expect(toDbm(r.q[1])).toBeCloseTo(-95)
		expect(toQ(-95)).toBe(100)
		expect(toQ(500)).toBe(255)
	})

	it('builds a colour LUT spanning the palette across dbMin..dbMax', () => {
		const lut = buildLut('grayscale', -100, -50)
		const px = (dbm) => lut[toQ(dbm) * 4]
		expect(px(-120)).toBe(0)
		expect(px(-40)).toBe(255)
		expect(px(-75)).toBeGreaterThan(110)
		expect(px(-75)).toBeLessThan(145)
		expect(paletteColor('nope', 0.5)).toEqual(paletteColor('turbo', 0.5))
	})

	it('auto range puts the floor near the bottom and signals near the top', () => {
		const rows = Array.from({ length: 20 }, (_, i) => {
			const b = new Array(200).fill(floorQ)
			b[50] = toQ(-40)
			return decodeRow(row(i + 1, b))
		})
		const { dbMin, dbMax } = autoRange(rows)
		expect(dbMin).toBeLessThan(-100)
		expect(dbMin).toBeGreaterThan(-110)
		expect(dbMax).toBeGreaterThanOrEqual(-40)
	})

	it('max hold, peak search and occupancy follow a hopping signal', () => {
		const rows = [10, 60, 110, 10].map((c, i) => {
			const b = new Array(200).fill(floorQ)
			b[c] = toQ(-35)
			return decodeRow(row(i + 1, b))
		})
		const held = maxHold(rows)
		expect([10, 60, 110].every((c) => held[c] === toQ(-35))).toBe(true)
		const last = rows[rows.length - 1]
		expect(findPeak(last, held, 902, 908).col).toBe(60)
		expect(occupancy(rows, 10, -90)).toBeCloseTo(0.5)
		expect(colAt(last, 900.5)).toBe(10)
	})

	it('ignores rows on another grid for max hold', () => {
		const a = decodeRow(row(1, [200, 200], { start: 100 }))
		const b = decodeRow(row(2, [10, 10]))
		expect(Array.from(maxHold([a, b]))).toEqual([10, 10])
	})

	it('clamps zoom to the data and keeps a minimum width', () => {
		const ext = { lo: 0, hi: 100 }
		expect(clampView({ lo: -20, hi: 10 }, ext, 1)).toEqual({ lo: 0, hi: 30 })
		expect(clampView({ lo: 50, hi: 50.1 }, ext, 2)).toEqual({ lo: 49.05, hi: 51.05 })
		expect(clampView({ lo: -500, hi: 500 }, ext, 1)).toEqual(ext)
	})

	it('ticks land on round numbers', () => {
		expect(niceTicks(900, 930, 6)).toEqual([900, 905, 910, 915, 920, 925, 930])
		expect(niceTicks(1, 1, 5)).toEqual([])
	})

	it('names the most specific band', () => {
		expect(bandAt(433.9).name).toBe('433 MHz LPD')
		expect(bandAt(915).name).toBe('900 ISM')
		expect(bandAt(3)).toBeNull()
	})
})

function jsonResponse(body, status = 200) {
	return Promise.resolve({ ok: status < 400, status, json: () => Promise.resolve(body) })
}

const base = (extra) => ({
	success: true, stream: 'full', reset: false, max_rows: 480, quant: { offset_dbm: -170, step_db: 0.75 },
	focus: null, focus_state: null, equipment_test: null, scan_interval_s: 2, focus_interval_s: 0.5, ...extra,
})

describe('waterfallStore', () => {
	beforeEach(() => {
		setActivePinia(createPinia())
		vi.useFakeTimers()
	})
	afterEach(() => {
		vi.useRealTimers()
		vi.unstubAllGlobals()
	})

	it('asks only for new rows and appends them', async () => {
		const calls = []
		vi.stubGlobal('fetch', vi.fn((url) => {
			calls.push(url)
			const since = new URL(url, 'http://x').searchParams.get('since')
			if (since === null) return jsonResponse(base({ rows: [row(1, [1]), row(2, [2])], reset: true, latest_seq: 2 }))
			return jsonResponse(base({ rows: [row(3, [3])], latest_seq: 3 }))
		}))
		const store = useWaterfallStore()
		await store.startPolling()
		expect(store.rows.map((r) => r.seq)).toEqual([1, 2])
		await vi.advanceTimersByTimeAsync(250)
		expect(calls[1]).toContain('since=2')
		expect(store.rows.map((r) => r.seq)).toEqual([1, 2, 3])
		store.stopPolling()
	})

	it('replaces its rows on a reset or a grid change', async () => {
		let n = 0
		vi.stubGlobal('fetch', vi.fn(() => {
			n++
			if (n === 1) return jsonResponse(base({ rows: [row(1, [1]), row(2, [2])], reset: true, latest_seq: 2 }))
			return jsonResponse(base({ rows: [row(3, [3], { start: 2400 })], latest_seq: 3 }))
		}))
		const store = useWaterfallStore()
		await store.fetchRows()
		await store.fetchRows()
		expect(store.rows.map((r) => r.seq)).toEqual([3])
	})

	it('focusing switches to the focus stream and renews the request while watched', async () => {
		const focus = { low_mhz: 900, high_mhz: 930, span_mhz: 30 }
		const posts = []
		vi.stubGlobal('fetch', vi.fn((url, init) => {
			if (url.endsWith('/focus')) {
				posts.push(JSON.parse(init.body))
				return jsonResponse({ success: true, focus })
			}
			return jsonResponse(base({ stream: 'focus', rows: [], latest_seq: null, focus }))
		}))
		const store = useWaterfallStore()
		await store.startPolling()
		await store.requestFocus(900, 930)
		expect(store.stream).toBe('focus')
		expect(posts[0]).toEqual({ low_mhz: 900, high_mhz: 930 })
		await vi.advanceTimersByTimeAsync(12000)
		expect(posts.some((p) => p.keepalive)).toBe(true)
		store.stopPolling()
	})
})
