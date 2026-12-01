// Signal identification hints: a best guess at what a signal is from where it
// sits, how wide it is and how it behaves. Heuristic -- it names the usual
// occupant of a band with a matching bandwidth, which is right far more often
// than not in North America, but it is a hint for the operator, not proof.

// Each rule: band (MHz), typical occupied bandwidth range (MHz), optional
// behaviour, and what to call it. Narrower bands come first: the first rule
// that fits wins when two overlap.
export const SIGNAL_RULES = [
	{ lo: 1089, hi: 1091, bw: [0.5, 3.5], name: 'ADS-B / Mode S (aircraft transponders)', bursty: true },
	{ lo: 1030, hi: 1030.5, bw: [0.5, 3.5], name: 'SSR interrogator (radar)' , bursty: true },
	{ lo: 162.39, hi: 162.56, bw: [0.005, 0.03], name: 'NOAA Weather Radio' },
	{ lo: 156, hi: 162.05, bw: [0.005, 0.03], name: 'Marine VHF voice' },
	{ lo: 118, hi: 137, bw: [0.004, 0.03], name: 'Aviation AM voice' },
	{ lo: 88, hi: 108, bw: [0.1, 0.4], name: 'FM broadcast station' },
	{ lo: 433.05, hi: 434.79, bw: [0.005, 0.5], name: '433 MHz device (remote, sensor, key fob)', bursty: true },
	{ lo: 462.5, hi: 467.8, bw: [0.005, 0.03], name: 'FRS / GMRS two-way radio' },
	{ lo: 144, hi: 148, bw: [0.003, 0.03], name: '2 m amateur (voice / APRS)' },
	{ lo: 420, hi: 450, bw: [0.003, 0.03], name: '70 cm amateur' },
	{ lo: 450, hi: 470, bw: [0.004, 0.03], name: 'UHF land mobile (P25 / DMR / analog FM)' },
	{ lo: 150, hi: 174, bw: [0.004, 0.03], name: 'VHF land mobile (P25 / DMR / analog FM)' },
	{ lo: 806, hi: 824, bw: [0.004, 0.03], name: '800 MHz public safety (P25)' },
	{ lo: 851, hi: 869, bw: [0.004, 0.03], name: '800 MHz public safety (P25)' },
	{ lo: 174, hi: 216, bw: [4, 6.5], name: 'ATSC digital TV (VHF)' },
	{ lo: 470, hi: 608, bw: [4, 6.5], name: 'ATSC digital TV (UHF)' },
	{ lo: 902, hi: 928, bw: [0.05, 0.6], name: 'LoRa / ISM telemetry', bursty: true },
	{ lo: 902, hi: 928, bw: [0.6, 26], name: '900 MHz ISM (RFID, cordless, meters)', bursty: true },
	{ lo: 1164, hi: 1189, bw: [8, 26], name: 'GNSS L5 (GPS / Galileo)' },
	{ lo: 1215, hi: 1240, bw: [1, 22], name: 'GNSS L2' },
	{ lo: 1559, hi: 1610, bw: [1, 33], name: 'GNSS L1 (GPS / GLONASS / Galileo)' },
	{ lo: 1616, hi: 1626.5, bw: [0.02, 0.06], name: 'Iridium satellite phone', bursty: true },
	{ lo: 1525, hi: 1559, bw: [0.001, 5], name: 'Inmarsat L-band (satellite downlink)' },
	{ lo: 617, hi: 652, bw: [1.2, 21], name: 'LTE / 5G (600 MHz downlink)', lte: true },
	{ lo: 663, hi: 698, bw: [1.2, 21], name: 'LTE / 5G (600 MHz uplink)', lte: true },
	{ lo: 698, hi: 806, bw: [1.2, 21], name: 'LTE (700 MHz)', lte: true },
	{ lo: 824, hi: 849, bw: [1.2, 21], name: 'LTE / 5G (850 uplink)', lte: true },
	{ lo: 869, hi: 894, bw: [1.2, 21], name: 'LTE / 5G (850 downlink)', lte: true },
	{ lo: 869, hi: 894, bw: [0.15, 0.3], name: 'GSM carrier (850)' },
	{ lo: 1710, hi: 1780, bw: [1.2, 21], name: 'LTE (AWS uplink)', lte: true },
	{ lo: 1850, hi: 1995, bw: [1.2, 21], name: 'LTE / 5G (PCS)', lte: true },
	{ lo: 1850, hi: 1995, bw: [0.15, 0.3], name: 'GSM carrier (PCS)' },
	{ lo: 2110, hi: 2200, bw: [1.2, 21], name: 'LTE (AWS downlink)', lte: true },
	{ lo: 2496, hi: 2690, bw: [4, 101], name: 'LTE / 5G (2.5 GHz)' },
	{ lo: 3550, hi: 3700, bw: [4, 41], name: 'CBRS (LTE / 5G)' },
	{ lo: 3700, hi: 3980, bw: [10, 101], name: '5G NR (C-band)' },
	{ lo: 2400, hi: 2483.5, bw: [0.5, 1.5], name: 'Bluetooth (hops across the band)', hopping: true },
	{ lo: 2400, hi: 2483.5, bw: [1.5, 5], name: 'Zigbee / Bluetooth LE / 2.4 GHz device', bursty: true },
	{ lo: 2400, hi: 2483.5, bw: [15, 45], name: 'Wi-Fi (2.4 GHz)', bursty: true },
	{ lo: 5150, hi: 5895, bw: [15, 170], name: 'Wi-Fi (5 GHz)', bursty: true },
	{ lo: 5725, hi: 5875, bw: [5, 30], name: 'FPV drone video / 5.8 GHz link' },
	{ lo: 5925, hi: 7125, bw: [15, 330], name: 'Wi-Fi 6E (6 GHz)', bursty: true },
	{ lo: 950, hi: 2150, bw: [1, 72], name: 'Satellite L-band IF (DVB-S/S2 carrier from an LNB)' },
]

const LTE_WIDTHS = [1.4, 3, 5, 10, 15, 20]

/**
 * Best guesses for a signal.
 * @param {object} s  { centerMhz, bwMhz, duty (0..1, fraction of time present), hopping }
 * @returns {Array<{name, confidence: 'likely'|'possible', why}>} best first (max 3)
 */
export function identifySignal({ centerMhz, bwMhz, duty = null, hopping = false }) {
	if (!Number.isFinite(centerMhz)) return []
	const out = []
	for (const r of SIGNAL_RULES) {
		if (centerMhz < r.lo || centerMhz > r.hi) continue
		const bwKnown = Number.isFinite(bwMhz) && bwMhz > 0
		const bwFits = bwKnown && bwMhz >= r.bw[0] && bwMhz <= r.bw[1]
		if (bwKnown && !bwFits) continue
		let score = bwFits ? 2 : 1
		const why = [`in ${r.lo}–${r.hi} MHz`]
		if (bwFits) why.push(`${formatBw(bwMhz)} wide`)
		if (r.lte && bwFits) {
			const near = LTE_WIDTHS.find((w) => Math.abs(bwMhz - w * 0.9) / (w * 0.9) < 0.15)
			if (near) { score += 1; why.push(`matches a ${near} MHz LTE channel`) }
		}
		if (r.hopping && hopping) { score += 2; why.push('hops between channels') }
		if (r.hopping && !hopping) score -= 1
		if (r.bursty && duty != null && duty < 0.6) { score += 1; why.push('intermittent') }
		if (!r.bursty && duty != null && duty > 0.9) { score += 0.5; why.push('continuous') }
		out.push({ name: r.name, score, why: why.join(', ') })
	}
	out.sort((a, b) => b.score - a.score)
	// "Likely" needs a bandwidth match and a clear lead over any rival rule.
	const clear = out.length === 1 || (out[0] && out[1] && out[0].score - out[1].score >= 1)
	return out.slice(0, 3).map((o, i) => ({
		name: o.name,
		confidence: i === 0 && o.score >= 2 && clear ? 'likely' : 'possible',
		why: o.why,
	}))
}

export function formatBw(mhz) {
	if (!Number.isFinite(mhz)) return '—'
	if (mhz >= 1) return `${mhz.toFixed(mhz >= 10 ? 0 : 1)} MHz`
	return `${(mhz * 1000).toFixed(mhz >= 0.01 ? 0 : 1)} kHz`
}

/**
 * Occupied width of the signal around `col` in quantized row data: the run
 * of columns within `dropDb` of the peak (default 10 dB, roughly the -10 dB
 * bandwidth). Returns { lo, hi, bwMhz } in MHz.
 */
export function signalWidth(row, q, col, dropDb = 10, stepDb = 0.75) {
	if (!row || !q) return null
	let peak = col
	for (let c = Math.max(0, col - 3); c <= Math.min(row.n - 1, col + 3); c++) if (q[c] > q[peak]) peak = c
	const thr = q[peak] - dropDb / stepDb
	let a = peak
	let b = peak
	while (a > 0 && q[a - 1] >= thr) a--
	while (b < row.n - 1 && q[b + 1] >= thr) b++
	const lo = row.startMhz + (a - 0.5) * row.stepMhz
	const hi = row.startMhz + (b + 0.5) * row.stepMhz
	return { lo, hi, bwMhz: hi - lo, peakCol: peak }
}
