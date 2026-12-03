// Tests for utils/identify.js (signal identification) and utils/compare.js (trace compare).
import { describe, it, expect } from 'vitest'
import { identifySignal, signalWidth, formatBw } from '@/utils/identify'
import { resampleTo, biggestChanges, overlaps } from '@/utils/compare'

describe('identifySignal', () => {
	it('names an FM station', () => {
		const [g] = identifySignal({ centerMhz: 98.1, bwMhz: 0.2 })
		expect(g.name).toMatch(/FM broadcast/)
		expect(g.confidence).toBe('likely')
	})
	it('recognises a 10 MHz LTE carrier', () => {
		const [g] = identifySignal({ centerMhz: 739, bwMhz: 9.0 })
		expect(g.name).toMatch(/LTE/)
		expect(g.why).toMatch(/10 MHz LTE/)
	})
	it('prefers Bluetooth for a hopping 1 MHz signal at 2.4 GHz', () => {
		const [g] = identifySignal({ centerMhz: 2440, bwMhz: 1, hopping: true })
		expect(g.name).toMatch(/Bluetooth/)
	})
	it('picks Wi-Fi by width at 2.4 GHz', () => {
		expect(identifySignal({ centerMhz: 2437, bwMhz: 20 })[0].name).toMatch(/Wi-Fi/)
	})
	it('drops rules whose bandwidth does not fit', () => {
		expect(identifySignal({ centerMhz: 98.1, bwMhz: 5 })).toEqual([])
	})
	it('still offers band-only guesses without a width', () => {
		const g = identifySignal({ centerMhz: 1090 })
		expect(g[0].name).toMatch(/ADS-B/)
		expect(g[0].confidence).toBe('possible')
	})
	it('formats widths', () => {
		expect(formatBw(0.0125)).toBe('13 kHz')
		expect(formatBw(5)).toBe('5.0 MHz')
		expect(formatBw(20)).toBe('20 MHz')
	})
})

describe('signalWidth', () => {
	it('measures the run within 10 dB of the peak', () => {
		const q = new Uint8Array(100).fill(10)
		for (let c = 40; c <= 49; c++) q[c] = 80
		const w = signalWidth({ startMhz: 900, stepMhz: 0.1, n: 100 }, q, 45)
		expect(w.bwMhz).toBeCloseTo(1.0, 5)
		expect(w.lo).toBeCloseTo(903.95, 5)
	})
})

describe('compare', () => {
	const row = { startMhz: 900, stepMhz: 1, n: 10, q: new Uint8Array([10, 10, 10, 50, 50, 10, 10, 10, 10, 10]) }
	it('resamples a reference by frequency', () => {
		const ref = { startMhz: 899, stepMhz: 0.5, n: 30, q: new Uint8Array(30).map((_, i) => i) }
		const r = resampleTo(ref, row)
		expect(r[0]).toBe(2)       // 900 MHz is index 2 of the reference
		expect(r[9]).toBe(20)
		expect(overlaps(ref, row)).toBe(true)
		expect(overlaps({ startMhz: 2000, stepMhz: 1, n: 5 }, row)).toBe(false)
	})
	it('finds new and vanished signals', () => {
		const refQ = new Uint8Array([10, 10, 10, 10, 10, 10, 10, 60, 10, 10])
		const ch = biggestChanges(row, refQ, { thresholdDb: 6 })
		const kinds = ch.map((c) => c.kind).sort()
		expect(kinds).toEqual(['gone', 'new'])
		const n = ch.find((c) => c.kind === 'new')
		expect(n.deltaDb).toBeCloseTo(30)
		expect(n.lo).toBeCloseTo(902.5)
		expect(n.hi).toBeCloseTo(904.5)
	})
})
