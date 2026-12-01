// Constellation analysis of the 7881SA demodulator's symbols ([i0, q0, i1, q1, ...]).
// Pure maths, no DOM. The unit returns ~4096 symbols per analysis, already
// carrier- and timing-recovered but with arbitrary scale (and possibly a small
// residual rotation), so everything here first fits the ideal constellation:
//
//   1. normalise to unit average power
//   2. coarse rotation search (the constellations here all have 4-fold symmetry)
//   3. decision-directed refinement of a complex gain (scale + rotation)
//
// then measures against the decided ideal symbols:
//   MER / EVM (ETSI TR 101 290 definitions), radial vs tangential error (phase
//   noise vs additive noise), I/Q gain imbalance and quadrature skew, origin
//   (carrier leakage) offset, per-ring radius ratio and phase (APSK compression,
//   AM/AM and AM/PM), and the link margin against the DVB-S/S2 quasi-error-free
//   threshold for the configured MODCOD.
//
// Decision-directed MER is optimistic at low SNR (symbols decided onto the
// wrong point count as small errors): plain noise still gives ~4 dB on QPSK,
// which is why `resolved` needs a per-order minimum.

const TAU = Math.PI * 2

// DVB-S2 (EN 302 307-1) APSK ring ratios per code rate.
const APSK16_GAMMA = { '2/3': 3.15, '3/4': 2.85, '4/5': 2.75, '5/6': 2.7, '8/9': 2.6, '9/10': 2.57 }
const APSK32_GAMMA = {
	'3/4': [2.84, 5.27], '4/5': [2.72, 4.87], '5/6': [2.64, 4.64], '8/9': [2.54, 4.33], '9/10': [2.53, 4.3],
}

// Required Es/N0 (dB) for quasi-error-free reception, AWGN, normal frames (EN 302 307-1 Table 13).
const S2_REQ_ESN0 = {
	'QPSK-1/4': -2.35, 'QPSK-1/3': -1.24, 'QPSK-2/5': -0.3, 'QPSK-1/2': 1.0, 'QPSK-3/5': 2.23, 'QPSK-2/3': 3.1,
	'QPSK-3/4': 4.03, 'QPSK-4/5': 4.68, 'QPSK-5/6': 5.18, 'QPSK-8/9': 6.2, 'QPSK-9/10': 6.42,
	'8PSK-3/5': 5.5, '8PSK-2/3': 6.62, '8PSK-3/4': 7.91, '8PSK-5/6': 9.35, '8PSK-8/9': 10.69, '8PSK-9/10': 10.98,
	'16APSK-2/3': 8.97, '16APSK-3/4': 10.21, '16APSK-4/5': 11.03, '16APSK-5/6': 11.61, '16APSK-8/9': 12.89, '16APSK-9/10': 13.13,
	'32APSK-3/4': 12.73, '32APSK-4/5': 13.64, '32APSK-5/6': 14.28, '32APSK-8/9': 15.69, '32APSK-9/10': 16.05,
}
// DVB-S (EN 300 421) required Eb/N0 after Viterbi + RS for QEF.
const S1_REQ_EBN0 = { '1/2': 4.5, '2/3': 5.0, '3/4': 5.5, '5/6': 6.0, '7/8': 6.4 }

// Below this MER the clusters aren't separated: noise or wrong settings.
const MIN_MER = { 4: 7, 8: 11, 16: 13, 32: 16 }

/** "DVB-S2 16APSK-3/4" -> { standard, modulation, order, bits, rate, rateText } */
export function parseModcod(modcod) {
	const m = /^(\S+)\s+(\d*)(QPSK|PSK|APSK)(?:-(\d+)\/(\d+))?/.exec(String(modcod || ''))
	if (!m) return null
	const order = m[3] === 'QPSK' ? 4 : Number(m[2])
	if (![4, 8, 16, 32].includes(order)) return null
	const rate = m[4] ? Number(m[4]) / Number(m[5]) : null
	return {
		standard: m[1], modulation: m[3] === 'QPSK' ? 'QPSK' : `${order}${m[3]}`, order, bits: Math.log2(order),
		rate, rateText: m[4] ? `${m[4]}/${m[5]}` : null,
	}
}

function ring(count, radius, phase0) {
	const out = []
	for (let k = 0; k < count; k++) {
		const a = phase0 + (k * TAU) / count
		out.push([radius * Math.cos(a), radius * Math.sin(a)])
	}
	return out
}

/**
 * Ideal constellation for an order (4, 8, 16, 32) and optional DVB-S2 code rate,
 * normalised to unit average power. Returns { order, label, points, rings }.
 */
export function idealConstellation(order, rateText = null) {
	let rings
	if (order === 4) rings = [{ count: 4, r: 1, phase: Math.PI / 4 }]
	else if (order === 8) rings = [{ count: 8, r: 1, phase: 0 }]
	else if (order === 16) {
		const g = APSK16_GAMMA[rateText] ?? 2.75
		rings = [{ count: 4, r: 1, phase: Math.PI / 4 }, { count: 12, r: g, phase: Math.PI / 12 }]
	} else if (order === 32) {
		const [g1, g2] = APSK32_GAMMA[rateText] ?? [2.72, 4.87]
		rings = [{ count: 4, r: 1, phase: Math.PI / 4 }, { count: 12, r: g1, phase: Math.PI / 12 }, { count: 16, r: g2, phase: 0 }]
	} else return null
	const total = rings.reduce((n, x) => n + x.count, 0)
	const power = rings.reduce((s, x) => s + x.count * x.r * x.r, 0) / total
	const k = 1 / Math.sqrt(power)
	const points = []
	const ringOf = []
	rings.forEach((x, idx) => {
		for (const p of ring(x.count, x.r * k, x.phase)) {
			points.push(p)
			ringOf.push(idx)
		}
	})
	const label = order === 4 ? 'QPSK' : order === 8 ? '8PSK' : `${order}APSK`
	return { order, label, points, ringOf, rings: rings.map((x) => ({ count: x.count, radius: x.r * k })) }
}

function nearest(points, re, im) {
	let best = 0
	let bd = Infinity
	for (let j = 0; j < points.length; j++) {
		const dr = re - points[j][0]
		const di = im - points[j][1]
		const d = dr * dr + di * di
		if (d < bd) { bd = d; best = j }
	}
	return best
}

/**
 * Fit and measure. `iq` is interleaved I/Q; `ideal` from idealConstellation().
 * Returns null for fewer than 32 symbols.
 */
export function analyseConstellation(iq, ideal) {
	const n = Math.floor((iq?.length || 0) / 2)
	if (n < 32 || !ideal) return null
	const P = ideal.points
	const re = new Float64Array(n)
	const im = new Float64Array(n)
	let pw = 0
	for (let k = 0; k < n; k++) {
		re[k] = iq[2 * k]
		im[k] = iq[2 * k + 1]
		pw += re[k] * re[k] + im[k] * im[k]
	}
	pw /= n
	if (!(pw > 0)) return null
	const norm = 1 / Math.sqrt(pw)
	for (let k = 0; k < n; k++) { re[k] *= norm; im[k] *= norm }

	// Coarse rotation: 1 degree steps over the 90 degree symmetry, on a subsample.
	const step = Math.max(1, Math.floor(n / 512))
	let bestTheta = 0
	let bestCost = Infinity
	for (let deg = -45; deg < 45; deg++) {
		const c = Math.cos((deg * Math.PI) / 180)
		const s = Math.sin((deg * Math.PI) / 180)
		let cost = 0
		for (let k = 0; k < n; k += step) {
			const r = re[k] * c - im[k] * s
			const i = re[k] * s + im[k] * c
			const j = nearest(P, r, i)
			cost += (r - P[j][0]) ** 2 + (i - P[j][1]) ** 2
		}
		if (cost < bestCost) { bestCost = cost; bestTheta = (deg * Math.PI) / 180 }
	}
	// Complex gain to undo: z_true ~ z / g. Start from the coarse rotation.
	let gr = Math.cos(-bestTheta)
	let gi = Math.sin(-bestTheta)
	const dec = new Int32Array(n)
	const zr = new Float64Array(n)
	const zi = new Float64Array(n)
	for (let iter = 0; iter < 8; iter++) {
		const m2 = gr * gr + gi * gi
		for (let k = 0; k < n; k++) {
			// z / g = z * conj(g) / |g|^2
			zr[k] = (re[k] * gr + im[k] * gi) / m2
			zi[k] = (im[k] * gr - re[k] * gi) / m2
			dec[k] = nearest(P, zr[k], zi[k])
		}
		// least-squares gain of the corrected points onto their decisions: h = sum(z s*) / sum |s|^2
		let nr = 0
		let ni = 0
		let d = 0
		for (let k = 0; k < n; k++) {
			const [sr, si] = P[dec[k]]
			nr += zr[k] * sr + zi[k] * si
			ni += zi[k] * sr - zr[k] * si
			d += sr * sr + si * si
		}
		const hr = nr / d
		const hi = ni / d
		// g <- g * h
		const ngr = gr * hr - gi * hi
		const ngi = gr * hi + gi * hr
		const change = Math.hypot(hr - 1, hi)
		gr = ngr
		gi = ngi
		if (change < 1e-6) break
	}
	const m2 = gr * gr + gi * gi
	for (let k = 0; k < n; k++) {
		zr[k] = (re[k] * gr + im[k] * gi) / m2
		zi[k] = (im[k] * gr - re[k] * gi) / m2
		dec[k] = nearest(P, zr[k], zi[k])
	}

	// ------------------------------------------------------------ measures
	let ps = 0, pe = 0, peMax = 0, prad = 0, ptan = 0, phSq = 0, amSq = 0
	let sI2 = 0, sQ2 = 0, sIQ = 0, mI = 0, mQ = 0
	const R = ideal.rings.length
	const ringSumR = new Float64Array(R)
	const ringSumPh = new Float64Array(R)
	const ringSumE = new Float64Array(R)
	const ringN = new Float64Array(R)
	const pointN = new Float64Array(P.length)
	for (let k = 0; k < n; k++) {
		pointN[dec[k]] += 1
		const [sr, si] = P[dec[k]]
		const er = zr[k] - sr
		const ei = zi[k] - si
		const s2 = sr * sr + si * si
		const e2 = er * er + ei * ei
		ps += s2
		pe += e2
		if (e2 > peMax) peMax = e2
		const sm = Math.sqrt(s2)
		const ur = sr / sm
		const ui = si / sm
		const radial = er * ur + ei * ui
		const tang = ei * ur - er * ui
		prad += radial * radial
		ptan += tang * tang
		const zm = Math.hypot(zr[k], zi[k])
		const ph = Math.atan2(zi[k] * sr - zr[k] * si, zr[k] * sr + zi[k] * si)
		phSq += ph * ph
		amSq += ((zm - sm) / sm) ** 2
		sI2 += zr[k] * zr[k]
		sQ2 += zi[k] * zi[k]
		sIQ += zr[k] * zi[k]
		mI += zr[k]
		mQ += zi[k]
		const rg = ideal.ringOf[dec[k]]
		ringSumR[rg] += zm
		ringSumPh[rg] += ph
		ringSumE[rg] += e2
		ringN[rg] += 1
	}
	ps /= n
	pe /= n
	mI /= n
	mQ /= n
	const db = (x) => 10 * Math.log10(x)
	const mer = db(ps / pe)
	const tanRad = db(ptan / Math.max(prad, 1e-12))
	const rings = ideal.rings.map((x, idx) => ({
		count: x.count,
		symbols: ringN[idx],
		ideal_radius: x.radius,
		radius: ringN[idx] ? ringSumR[idx] / ringN[idx] : null,
		phase_deg: ringN[idx] ? (ringSumPh[idx] / ringN[idx]) * (180 / Math.PI) : null,
		mer_db: ringN[idx] ? db(ps / (ringSumE[idx] / ringN[idx])) : null,
	}))
	const inner = rings[0]
	for (const r of rings) {
		r.ratio = r.radius != null && inner.radius ? r.radius / inner.radius : null
		r.ideal_ratio = r.ideal_radius / inner.ideal_radius
		r.ratio_error_pct = r.ratio != null ? (r.ratio / r.ideal_ratio - 1) * 100 : null
		r.phase_vs_inner_deg = r.phase_deg != null && inner.phase_deg != null ? r.phase_deg - inner.phase_deg : null
	}
	// Ideal points mapped back onto the raw plot coordinates (for an overlay).
	const back = Math.sqrt(pw)
	const idealRaw = P.map(([sr, si]) => [(sr * gr - si * gi) * back, (sr * gi + si * gr) * back])
	return {
		symbols: n,
		order: ideal.order,
		label: ideal.label,
		mer_db: mer,
		evm_rms_pct: Math.sqrt(pe / ps) * 100,
		evm_peak_pct: Math.sqrt(peMax / ps) * 100,
		phase_err_rms_deg: Math.sqrt(phSq / n) * (180 / Math.PI),
		amp_err_rms_pct: Math.sqrt(amSq / n) * 100,
		tangential_vs_radial_db: tanRad,
		iq_gain_imbalance_db: db(sI2 / sQ2),
		quadrature_error_deg: Math.asin(Math.max(-1, Math.min(1, sIQ / Math.sqrt(sI2 * sQ2)))) * (180 / Math.PI),
		origin_offset_dbc: Math.max(-60, db(Math.max(mI * mI + mQ * mQ, 1e-12) / ps)),
		residual_rotation_deg: Math.atan2(gi, gr) * (180 / Math.PI),
		rings,
		resolved: mer >= (MIN_MER[ideal.order] ?? 7),
		// least-used ideal point, as a share of an even split (1 = every point used equally)
		min_point_share: Math.min(...pointN) / (n / P.length),
		ideal_raw: idealRaw,
	}
}

/** Required Es/N0 (dB) for quasi-error-free reception of a MODCOD, or null. */
export function requiredEsN0(modcod) {
	const p = parseModcod(modcod)
	if (!p || !p.rateText) return null
	if (p.standard.startsWith('DVB-S2')) return S2_REQ_ESN0[`${p.modulation}-${p.rateText}`] ?? null
	if (p.standard === 'DVB-S' && p.order === 4) {
		const eb = S1_REQ_EBN0[p.rateText]
		return eb == null ? null : eb + 10 * Math.log10(2 * p.rate * (188 / 204))
	}
	return null
}

/** Eb/N0 implied by an Es/N0 (or MER) for a MODCOD, or null without a code rate. */
export function ebN0(esN0, modcod) {
	const p = parseModcod(modcod)
	if (!p || !p.rate || esN0 == null) return null
	const rs = p.standard === 'DVB-S' || p.standard === 'DSS' ? 188 / 204 : 1
	return esN0 - 10 * Math.log10(p.bits * p.rate * rs)
}

/**
 * Which modulation the symbols look like: fit QPSK, 8PSK, 16APSK and 32APSK and
 * take the highest order whose clusters are resolved and whose every ideal
 * point is actually used (at least 30% of an even share). A higher order always
 * fits a little better by MER alone (its rings even contain the QPSK
 * positions), but on a QPSK carrier most of its points stay empty.
 */
export function detectModulation(iq) {
	const fits = [4, 8, 16, 32].map((o) => ({ order: o, a: analyseConstellation(iq, idealConstellation(o)) })).filter((f) => f.a)
	if (!fits.length) return null
	const pick = [...fits].reverse().find((f) => f.a.resolved && f.a.min_point_share >= 0.3) || fits[0]
	return { order: pick.order, label: pick.a.label, mer_db: pick.a.mer_db, resolved: pick.a.resolved, fits: fits.map((f) => ({ order: f.order, mer_db: f.a.mer_db, min_point_share: f.a.min_point_share })) }
}

/** Human-readable findings from an analysis, worst first. [{ tone, text }] */
export function diagnose(a, { configuredOrder = null, detected = null, marginDb = null } = {}) {
	if (!a) return []
	const out = []
	if (!a.resolved) {
		out.push({ tone: 'bad', text: `Clusters not resolved (MER ${a.mer_db.toFixed(1)} dB): no carrier at these settings, or the wrong symbol rate / standard.` })
		return out
	}
	if (detected && configuredOrder && detected.order !== configuredOrder && detected.resolved) {
		out.push({ tone: 'warn', text: `The symbols look like ${detected.label}, but the settings say ${a.label}.` })
	}
	if (marginDb != null) {
		if (marginDb < 0) out.push({ tone: 'bad', text: `Below the quasi-error-free threshold by ${(-marginDb).toFixed(1)} dB: expect uncorrectable errors.` })
		else if (marginDb < 2) out.push({ tone: 'warn', text: `Only ${marginDb.toFixed(1)} dB above the quasi-error-free threshold: little fade margin.` })
		else out.push({ tone: 'ok', text: `${marginDb.toFixed(1)} dB above the quasi-error-free threshold.` })
	}
	if (a.tangential_vs_radial_db > 3) out.push({ tone: 'warn', text: `Errors are mostly along the circle (tangential ${a.tangential_vs_radial_db.toFixed(1)} dB above radial): phase noise dominates, usually an LNB or up-converter oscillator.` })
	else if (a.tangential_vs_radial_db < -3) out.push({ tone: 'warn', text: `Errors are mostly radial (${(-a.tangential_vs_radial_db).toFixed(1)} dB above tangential): amplitude noise or gain ripple.` })
	else out.push({ tone: 'ok', text: 'Radial and tangential errors are similar: additive (thermal) noise, the normal case.' })
	if (Math.abs(a.iq_gain_imbalance_db) > 0.5) out.push({ tone: 'warn', text: `I/Q gain imbalance ${a.iq_gain_imbalance_db.toFixed(2)} dB.` })
	if (Math.abs(a.quadrature_error_deg) > 2) out.push({ tone: 'warn', text: `Quadrature error ${a.quadrature_error_deg.toFixed(1)}°: I and Q are not at 90°.` })
	if (a.origin_offset_dbc > -25) out.push({ tone: 'warn', text: `Origin offset ${a.origin_offset_dbc.toFixed(1)} dBc: carrier leakage or a DC offset in the modulator.` })
	const outer = a.rings[a.rings.length - 1]
	if (a.rings.length > 1 && outer.ratio_error_pct != null) {
		if (outer.ratio_error_pct < -3) out.push({ tone: 'warn', text: `Outer ring compressed ${(-outer.ratio_error_pct).toFixed(1)}% vs the ideal ring ratio: the amplifier is near saturation (AM/AM). Back off the drive or use pre-distortion.` })
		if (Math.abs(outer.phase_vs_inner_deg) > 3) out.push({ tone: 'warn', text: `Outer ring rotated ${outer.phase_vs_inner_deg.toFixed(1)}° relative to the inner ring: AM/PM conversion in the amplifier.` })
	}
	return out
}
