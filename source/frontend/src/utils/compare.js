// Trace compare: a frozen reference trace against the live one. The reference
// can come from another grid (a recording, the focus stream), so it is
// resampled by frequency onto the row it is compared with.

/** Reference {startMhz, stepMhz, n, q} -> Uint8Array on `row`'s grid (NaN-free; 0 outside). */
export function resampleTo(ref, row) {
	const out = new Uint8Array(row.n)
	if (!ref) return out
	for (let c = 0; c < row.n; c++) {
		const f = row.startMhz + c * row.stepMhz
		const i = Math.round((f - ref.startMhz) / ref.stepMhz)
		out[c] = i >= 0 && i < ref.n ? ref.q[i] : 0
	}
	return out
}

/** Does the reference cover at least part of the row's frequency range? */
export function overlaps(ref, row) {
	if (!ref || !row) return false
	const refHi = ref.startMhz + ref.stepMhz * (ref.n - 1)
	const rowHi = row.startMhz + row.stepMhz * (row.n - 1)
	return ref.startMhz < rowHi && refHi > row.startMhz
}

/**
 * Where the live trace differs most from the reference: runs of columns more
 * than `thresholdDb` above (or below) it, strongest first.
 * @returns {Array<{lo, hi, deltaDb, mhz, kind: 'new'|'gone'}>}
 */
export function biggestChanges(row, refQ, { thresholdDb = 6, stepDb = 0.75, top = 8 } = {}) {
	const out = []
	if (!row || !refQ) return out
	const t = thresholdDb / stepDb
	for (const sign of [1, -1]) {
		let c = 0
		while (c < row.n) {
			const d = refQ[c] ? (row.q[c] - refQ[c]) * sign : 0
			if (d > t) {
				let best = c
				let e = c
				while (e + 1 < row.n && refQ[e + 1] && (row.q[e + 1] - refQ[e + 1]) * sign > t) {
					e++
					if ((row.q[e] - refQ[e]) * sign > (row.q[best] - refQ[best]) * sign) best = e
				}
				out.push({
					lo: row.startMhz + (c - 0.5) * row.stepMhz,
					hi: row.startMhz + (e + 0.5) * row.stepMhz,
					mhz: row.startMhz + best * row.stepMhz,
					deltaDb: (row.q[best] - refQ[best]) * stepDb,
					kind: sign > 0 ? 'new' : 'gone',
				})
				c = e + 1
			} else c++
		}
	}
	out.sort((a, b) => Math.abs(b.deltaDb) - Math.abs(a.deltaDb))
	return out.slice(0, top)
}

const REF_KEY = 'rfdemo.compare.reference'

/** The saved reference (shared by the Waterfall page and the recording player). */
export function loadReference() {
	try {
		const raw = JSON.parse(localStorage.getItem(REF_KEY) || 'null')
		if (!raw || !raw.d) return null
		const bin = atob(raw.d)
		const q = new Uint8Array(bin.length)
		for (let i = 0; i < bin.length; i++) q[i] = bin.charCodeAt(i)
		return { ...raw, q }
	} catch {
		return null
	}
}

export function saveReference(ref) {
	try {
		if (!ref) { localStorage.removeItem(REF_KEY); return }
		let s = ''
		for (let i = 0; i < ref.q.length; i++) s += String.fromCharCode(ref.q[i])
		const rest = { ...ref }
		delete rest.q
		localStorage.setItem(REF_KEY, JSON.stringify({ ...rest, d: btoa(s) }))
	} catch {
		// storage full / blocked: the reference just isn't remembered
	}
}
