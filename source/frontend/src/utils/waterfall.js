// Pure helpers for the spectrum waterfall: row decoding, colour maps, auto
// range, peak search, axis ticks and the band-plan overlay. No DOM, no fetch.

export const DEFAULT_QUANT = { offset_dbm: -170, step_db: 0.75 }

/** A server row ({seq, t, start_mhz, step_mhz, n, d: base64 uint8}) -> view row. */
export function decodeRow(row) {
	const bin = atob(row.d)
	const q = new Uint8Array(bin.length)
	for (let i = 0; i < bin.length; i++) q[i] = bin.charCodeAt(i)
	return { seq: row.seq, t: row.t, startMhz: row.start_mhz, stepMhz: row.step_mhz, n: row.n, q }
}

export function toDbm(qv, quant = DEFAULT_QUANT) {
	return quant.offset_dbm + qv * quant.step_db
}

export function toQ(dbm, quant = DEFAULT_QUANT) {
	return Math.max(0, Math.min(255, Math.round((dbm - quant.offset_dbm) / quant.step_db)))
}

export function sameGrid(a, b) {
	return !!a && !!b && a.startMhz === b.startMhz && a.stepMhz === b.stepMhz && a.n === b.n
}

export function gridExtent(row) {
	return { lo: row.startMhz - row.stepMhz / 2, hi: row.startMhz + row.stepMhz * (row.n - 0.5) }
}

// ----------------------------------------------------------------- colour

// Stops are [position 0..1, r, g, b]. Turbo/viridis/inferno are perceptual
// maps (approximated with a handful of stops), so equal dB steps look equal.
export const PALETTES = {
	turbo: {
		label: 'Turbo',
		stops: [[0, 48, 18, 59], [0.13, 70, 107, 227], [0.25, 41, 170, 241], [0.38, 26, 228, 182],
			[0.5, 114, 254, 94], [0.63, 199, 239, 52], [0.75, 251, 185, 56], [0.88, 236, 96, 21], [1, 122, 4, 3]],
	},
	viridis: {
		label: 'Viridis',
		stops: [[0, 68, 1, 84], [0.25, 59, 82, 139], [0.5, 33, 145, 140], [0.75, 94, 201, 98], [1, 253, 231, 37]],
	},
	inferno: {
		label: 'Inferno',
		stops: [[0, 0, 0, 4], [0.25, 87, 16, 110], [0.5, 188, 55, 84], [0.75, 249, 142, 9], [1, 252, 255, 164]],
	},
	classic: {
		label: 'Classic SDR',
		stops: [[0, 0, 0, 0], [0.2, 0, 0, 140], [0.45, 0, 160, 220], [0.65, 0, 220, 60], [0.82, 255, 230, 0], [1, 255, 30, 0]],
	},
	grayscale: {
		label: 'Grayscale',
		stops: [[0, 0, 0, 0], [1, 255, 255, 255]],
	},
}

export function paletteColor(name, x) {
	const stops = (PALETTES[name] || PALETTES.turbo).stops
	const v = Math.max(0, Math.min(1, x))
	let i = 1
	while (i < stops.length - 1 && stops[i][0] < v) i++
	const [p0, r0, g0, b0] = stops[i - 1]
	const [p1, r1, g1, b1] = stops[i]
	const f = p1 === p0 ? 0 : (v - p0) / (p1 - p0)
	return [Math.round(r0 + (r1 - r0) * f), Math.round(g0 + (g1 - g0) * f), Math.round(b0 + (b1 - b0) * f)]
}

/** 256-entry RGBA lookup from a quantized byte straight to a pixel. */
export function buildLut(palette, dbMin, dbMax, quant = DEFAULT_QUANT) {
	const lut = new Uint8ClampedArray(256 * 4)
	const span = Math.max(1e-6, dbMax - dbMin)
	for (let q = 0; q < 256; q++) {
		const [r, g, b] = paletteColor(palette, (toDbm(q, quant) - dbMin) / span)
		lut.set([r, g, b, 255], q * 4)
	}
	return lut
}

/** CSS gradient of a palette, for the colour-scale legend. */
export function paletteGradient(name) {
	const stops = (PALETTES[name] || PALETTES.turbo).stops
	return `linear-gradient(to right, ${stops.map(([p, r, g, b]) => `rgb(${r},${g},${b}) ${Math.round(p * 100)}%`).join(', ')})`
}

/**
 * Colour range from the data: the noise floor (a low percentile) sits just
 * above the bottom of the map, and the strongest recent signals near the top,
 * so the floor reads dark and every real emission stands out.
 */
/** dBm percentiles (0..1) over the most recent rows, from a byte histogram. */
export function percentilesDbm(rows, ps, quant = DEFAULT_QUANT, recent = 60) {
	const hist = new Uint32Array(256)
	let count = 0
	for (const r of rows.slice(-recent)) {
		for (let i = 0; i < r.q.length; i++) hist[r.q[i]]++
		count += r.q.length
	}
	if (!count) return null
	return ps.map((p) => {
		const target = count * p
		let acc = 0
		for (let q = 0; q < 256; q++) {
			acc += hist[q]
			if (acc >= target) return toDbm(q, quant)
		}
		return toDbm(255, quant)
	})
}

export function autoRange(rows, quant = DEFAULT_QUANT, recent = 60) {
	const got = percentilesDbm(rows, [0.2, 0.9995], quant, recent)
	if (!got) return null
	const [floor, top] = got
	const dbMin = Math.floor(floor - 6)
	const dbMax = Math.ceil(Math.max(top + 3, dbMin + 30))
	return { dbMin, dbMax }
}

// ------------------------------------------------------------- analysis

/** Element-wise max over rows on the same grid as the last one. */
export function maxHold(rows) {
	if (!rows.length) return null
	const last = rows[rows.length - 1]
	const out = new Uint8Array(last.q)
	for (const r of rows) {
		if (!sameGrid(r, last)) continue
		for (let i = 0; i < out.length; i++) if (r.q[i] > out[i]) out[i] = r.q[i]
	}
	return out
}

/** Column index for a frequency on a row's grid (nearest, clamped). */
export function colAt(row, mhz) {
	return Math.max(0, Math.min(row.n - 1, Math.round((mhz - row.startMhz) / row.stepMhz)))
}

export function freqAt(row, col) {
	return row.startMhz + col * row.stepMhz
}

/** Strongest column within [lo, hi] MHz of `q` (a row's data or a max-hold). */
export function findPeak(row, q, lo, hi) {
	if (!row || !q) return null
	let c0 = colAt(row, Math.min(lo, hi))
	let c1 = colAt(row, Math.max(lo, hi))
	if (c1 < c0) [c0, c1] = [c1, c0]
	let best = c0
	for (let c = c0; c <= c1; c++) if (q[c] > q[best]) best = c
	return { col: best, mhz: freqAt(row, best), q: q[best] }
}

/** Fraction of rows in which a column was above `thresholdDbm` (duty cycle). */
export function occupancy(rows, col, thresholdDbm, quant = DEFAULT_QUANT) {
	const last = rows[rows.length - 1]
	const same = rows.filter((r) => sameGrid(r, last))
	if (!same.length) return null
	const tq = toQ(thresholdDbm, quant)
	return same.filter((r) => r.q[col] > tq).length / same.length
}

/** Round-number axis ticks between lo and hi. */
export function niceTicks(lo, hi, target = 8) {
	const span = hi - lo
	if (!(span > 0)) return []
	const raw = span / target
	const mag = 10 ** Math.floor(Math.log10(raw))
	const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) || 10 * mag
	const out = []
	for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) out.push(Number(v.toFixed(10)))
	return out
}

/** Frequency label sized to the current zoom. */
export function formatMhz(mhz, spanMhz) {
	if (!Number.isFinite(mhz)) return '—'
	const digits = spanMhz > 500 ? 0 : spanMhz > 50 ? 1 : spanMhz > 5 ? 2 : spanMhz > 0.5 ? 3 : spanMhz > 0.05 ? 4 : 6
	return mhz.toFixed(digits)
}

export function clampView(view, extent, minWidth) {
	let { lo, hi } = view
	const width = Math.max(minWidth, Math.min(hi - lo, extent.hi - extent.lo))
	const mid = (lo + hi) / 2
	lo = mid - width / 2
	hi = mid + width / 2
	if (lo < extent.lo) { hi += extent.lo - lo; lo = extent.lo }
	if (hi > extent.hi) { lo -= hi - extent.hi; hi = extent.hi }
	return { lo: Math.max(extent.lo, lo), hi: Math.min(extent.hi, hi) }
}

// ------------------------------------------------------------ band plan

// Indicative North American allocations, to put a name to what is on the
// screen. Not a licensing reference.
export const BAND_PLAN = [
	{ lo: 88, hi: 108, name: 'FM broadcast' },
	{ lo: 108, hi: 137, name: 'Aviation VHF' },
	{ lo: 144, hi: 148, name: '2 m amateur' },
	{ lo: 156, hi: 162.025, name: 'Marine VHF' },
	{ lo: 162.4, hi: 162.55, name: 'NOAA weather' },
	{ lo: 174, hi: 216, name: 'VHF TV' },
	{ lo: 225, hi: 400, name: 'Military UHF' },
	{ lo: 420, hi: 450, name: '70 cm amateur' },
	{ lo: 433.05, hi: 434.79, name: '433 MHz LPD' },
	{ lo: 450, hi: 470, name: 'UHF land mobile' },
	{ lo: 462.55, hi: 467.725, name: 'FRS / GMRS' },
	{ lo: 470, hi: 608, name: 'UHF TV' },
	{ lo: 617, hi: 652, name: '600 MHz cellular' },
	{ lo: 698, hi: 806, name: '700 MHz LTE' },
	{ lo: 806, hi: 824, name: 'Public safety 800' },
	{ lo: 824, hi: 894, name: '850 cellular' },
	{ lo: 902, hi: 928, name: '900 ISM' },
	{ lo: 1164, hi: 1189, name: 'GNSS L5' },
	{ lo: 1215, hi: 1240, name: 'GNSS L2' },
	{ lo: 1240, hi: 1300, name: '23 cm amateur / video' },
	{ lo: 1559, hi: 1610, name: 'GNSS L1' },
	{ lo: 1710, hi: 1780, name: 'AWS uplink' },
	{ lo: 1850, hi: 1995, name: 'PCS' },
	{ lo: 2110, hi: 2200, name: 'AWS downlink' },
	{ lo: 2400, hi: 2483.5, name: '2.4 GHz ISM' },
	{ lo: 2496, hi: 2690, name: 'BRS / LTE 2500' },
	{ lo: 3550, hi: 3700, name: 'CBRS' },
	{ lo: 3700, hi: 3980, name: 'C-band 5G' },
	{ lo: 5150, hi: 5350, name: 'UNII-1/2' },
	{ lo: 5470, hi: 5725, name: 'UNII-2e' },
	{ lo: 5725, hi: 5850, name: '5.8 GHz ISM' },
	{ lo: 5925, hi: 6425, name: 'UNII-5 (6 GHz)' },
	{ lo: 6425, hi: 6725, name: 'UNII-6/7' },
]

export function bandsInView(lo, hi, plan = BAND_PLAN) {
	return plan.filter((b) => b.hi > lo && b.lo < hi)
}

export function bandAt(mhz, plan = BAND_PLAN) {
	// The narrowest match is the most specific name (433 LPD inside 70 cm).
	return plan.filter((b) => mhz >= b.lo && mhz <= b.hi).sort((a, b) => (a.hi - a.lo) - (b.hi - b.lo))[0] || null
}

/** "HH:MM:SS" in local time from an epoch-seconds stamp. */
export function clockOf(t) {
	const d = new Date(t * 1000)
	return [d.getHours(), d.getMinutes(), d.getSeconds()].map((v) => String(v).padStart(2, '0')).join(':')
}
