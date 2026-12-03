// Tests for utils/constellationAnalysis.js (MER/EVM, modulation detection, diagnosis).
import { describe, it, expect } from 'vitest'
import {
	analyseConstellation, detectModulation, diagnose, ebN0, idealConstellation, parseModcod, requiredEsN0,
} from '@/utils/constellationAnalysis'

// Deterministic Gaussian noise (mulberry32 + Box-Muller).
function rng(seed) {
	let a = seed >>> 0
	const u = () => {
		a = (a + 0x6d2b79f5) >>> 0
		let t = a
		t = Math.imul(t ^ (t >>> 15), t | 1)
		t ^= t + Math.imul(t ^ (t >>> 7), t | 61)
		return ((t ^ (t >>> 14)) >>> 0) / 4294967296
	}
	return () => Math.sqrt(-2 * Math.log(u() || 1e-12)) * Math.cos(2 * Math.PI * u())
}

/** Symbols of `order` at `merDb`, scaled/rotated like the unit might, with optional impairments. */
function synth(order, merDb, { n = 4096, rate = null, scale = 0.37, rot = 0.05, seed = 1, phaseNoiseDeg = 0, compress = 0, offset = 0, skewDeg = 0 } = {}) {
	const ideal = idealConstellation(order, rate)
	const g = rng(seed)
	const sigma = Math.sqrt(10 ** (-merDb / 10) / 2)
	const out = new Float32Array(n * 2)
	const outerR = ideal.rings[ideal.rings.length - 1].radius
	for (let k = 0; k < n; k++) {
		let [i, q] = ideal.points[Math.floor(Math.abs(g() * 1e6)) % ideal.points.length]
		const r = Math.hypot(i, q)
		if (compress && r >= outerR - 1e-9) { i *= 1 - compress; q *= 1 - compress }
		const ph = (phaseNoiseDeg * Math.PI / 180) * g()
		;[i, q] = [i * Math.cos(ph) - q * Math.sin(ph), i * Math.sin(ph) + q * Math.cos(ph)]
		i += sigma * g() + offset
		q += sigma * g()
		if (skewDeg) q += i * Math.sin(skewDeg * Math.PI / 180)
		const c = Math.cos(rot)
		const s = Math.sin(rot)
		out[2 * k] = (i * c - q * s) * scale
		out[2 * k + 1] = (i * s + q * c) * scale
	}
	return out
}

describe('MODCOD parsing and thresholds', () => {
	it('parses codings', () => {
		expect(parseModcod('DVB-S2 16APSK-3/4')).toMatchObject({ standard: 'DVB-S2', order: 16, bits: 4, rateText: '3/4' })
		expect(parseModcod('DVB-S QPSK-7/8')).toMatchObject({ order: 4, modulation: 'QPSK' })
		expect(parseModcod('nonsense')).toBeNull()
	})
	it('knows the QEF thresholds', () => {
		expect(requiredEsN0('DVB-S2 8PSK-3/4')).toBeCloseTo(7.91)
		// DVB-S 3/4: 5.5 dB Eb/N0 + 10log10(2 * 0.75 * 188/204)
		expect(requiredEsN0('DVB-S QPSK-3/4')).toBeCloseTo(5.5 + 10 * Math.log10(1.5 * 188 / 204), 3)
		expect(requiredEsN0('DSS QPSK-6/7')).toBeNull()
		expect(ebN0(10, 'DVB-S2 QPSK-1/2')).toBeCloseTo(10)
	})
	it('builds unit-power ideal constellations', () => {
		for (const o of [4, 8, 16, 32]) {
			const c = idealConstellation(o, o === 16 ? '3/4' : null)
			expect(c.points).toHaveLength(o)
			const p = c.points.reduce((s, [i, q]) => s + i * i + q * q, 0) / o
			expect(p).toBeCloseTo(1, 6)
		}
		const c16 = idealConstellation(16, '2/3')
		expect(c16.rings[1].radius / c16.rings[0].radius).toBeCloseTo(3.15)
	})
})

describe('constellation analysis', () => {
	it('measures MER of a scaled, rotated QPSK carrier', () => {
		const a = analyseConstellation(synth(4, 15), idealConstellation(4))
		expect(a.mer_db).toBeGreaterThan(14.3)
		expect(a.mer_db).toBeLessThan(15.7)
		expect(a.evm_rms_pct).toBeCloseTo(100 * 10 ** (-a.mer_db / 20), 6)
		expect(a.resolved).toBe(true)
		expect(Math.abs(a.tangential_vs_radial_db)).toBeLessThan(1.5)
	})
	it('measures 16APSK and 32APSK', () => {
		const a16 = analyseConstellation(synth(16, 22, { rate: '3/4' }), idealConstellation(16, '3/4'))
		expect(a16.mer_db).toBeGreaterThan(21)
		const a32 = analyseConstellation(synth(32, 25, { rate: '4/5' }), idealConstellation(32, '4/5'))
		expect(a32.mer_db).toBeGreaterThan(24)
		expect(a32.rings).toHaveLength(3)
	})
	it('does not resolve plain noise', () => {
		const g = rng(9)
		const iq = Float32Array.from({ length: 8192 }, () => g())
		const a = analyseConstellation(iq, idealConstellation(4))
		expect(a.mer_db).toBeLessThan(7)
		expect(a.resolved).toBe(false)
		expect(diagnose(a)[0].tone).toBe('bad')
	})
	it('separates phase noise from additive noise', () => {
		const a = analyseConstellation(synth(8, 30, { phaseNoiseDeg: 3 }), idealConstellation(8))
		expect(a.tangential_vs_radial_db).toBeGreaterThan(3)
		expect(diagnose(a).some((d) => /phase noise/.test(d.text))).toBe(true)
	})
	it('sees APSK outer-ring compression', () => {
		const a = analyseConstellation(synth(16, 28, { rate: '3/4', compress: 0.08 }), idealConstellation(16, '3/4'))
		expect(a.rings[1].ratio_error_pct).toBeLessThan(-5)
		expect(diagnose(a).some((d) => /compressed/.test(d.text))).toBe(true)
	})
	it('measures origin offset and quadrature skew', () => {
		const a = analyseConstellation(synth(4, 25, { offset: 0.15, rot: 0 }), idealConstellation(4))
		expect(a.origin_offset_dbc).toBeGreaterThan(-20)
		const b = analyseConstellation(synth(4, 25, { skewDeg: 5, rot: 0 }), idealConstellation(4))
		expect(Math.abs(b.quadrature_error_deg)).toBeGreaterThan(3)
	})
	it('maps the ideal points back onto the raw plot', () => {
		const iq = synth(4, 30, { scale: 2, rot: 0.1 })
		const a = analyseConstellation(iq, idealConstellation(4))
		const r = Math.hypot(...a.ideal_raw[0])
		expect(r).toBeCloseTo(2, 1)
	})
})

describe('modulation detection', () => {
	it('picks the right order', () => {
		expect(detectModulation(synth(4, 16)).order).toBe(4)
		expect(detectModulation(synth(8, 20)).order).toBe(8)
		expect(detectModulation(synth(16, 24, { rate: '3/4' })).order).toBe(16)
		expect(detectModulation(synth(32, 26, { rate: '4/5' })).order).toBe(32)
		// QPSK at a modest MER: higher orders fit it a little better, but leave points empty
		for (const mer of [10, 13, 14, 20]) expect(detectModulation(synth(4, mer, { seed: mer })).order).toBe(4)
		for (const mer of [14, 18]) expect(detectModulation(synth(8, mer, { seed: mer })).order).toBe(8)
	})
	it('flags a settings mismatch', () => {
		const iq = synth(8, 20)
		const a = analyseConstellation(iq, idealConstellation(4))
		const d = diagnose(a, { configuredOrder: 4, detected: detectModulation(iq) })
		expect(d.some((x) => /look like 8PSK/.test(x.text)) || !a.resolved).toBe(true)
	})
})
