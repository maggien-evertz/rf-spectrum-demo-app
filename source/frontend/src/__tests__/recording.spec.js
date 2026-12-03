// Tests for utils/recording.js (playback lookup, chunking, labels).
import { describe, it, expect } from 'vitest'
import { indexAtTime, chunksFor, gatherTail, formatDuration, formatBytes, estimate, bandName } from '@/utils/recording'

describe('indexAtTime', () => {
	const times = [10, 10.25, 10.5, 12, 15]
	it('finds the last row at or before t', () => {
		expect(indexAtTime(times, 9)).toBe(-1)
		expect(indexAtTime(times, 10)).toBe(0)
		expect(indexAtTime(times, 10.3)).toBe(1)
		expect(indexAtTime(times, 14.99)).toBe(3)
		expect(indexAtTime(times, 99)).toBe(4)
		expect(indexAtTime([], 1)).toBe(-1)
	})
})

describe('chunks', () => {
	it('lists the chunks a range touches', () => {
		expect(chunksFor(0, 0, 10)).toEqual([0])
		expect(chunksFor(5, 25, 10)).toEqual([0, 1, 2])
		expect(chunksFor(-3, 4, 10)).toEqual([0])
	})
	it('gathers the loaded rows leading up to the last one', () => {
		const chunks = new Map([[0, [0, 1, 2, 3].map((i) => ({ i }))], [1, [4, 5].map((i) => ({ i }))]])
		expect(gatherTail(chunks, 2, 5, 4).map((r) => r.i)).toEqual([2, 3, 4, 5])
		expect(gatherTail(chunks, 2, 6, 4)).toEqual([])          // row 6 not loaded
		expect(gatherTail(chunks, 3, 2, 4)).toEqual([])
		const holey = new Map([[1, [4, 5, 6, 7].map((i) => ({ i }))]])
		expect(gatherTail(holey, 0, 6, 4).map((r) => r.i)).toEqual([4, 5, 6])
	})
})

describe('labels', () => {
	it('formats durations', () => {
		expect(formatDuration(0)).toBe('0:00')
		expect(formatDuration(65.9)).toBe('1:05')
		expect(formatDuration(3723)).toBe('1:02:03')
		expect(formatDuration(-4)).toBe('0:00')
		expect(formatDuration(null)).toBe('—')
	})
	it('formats sizes', () => {
		expect(formatBytes(512)).toBe('512 B')
		expect(formatBytes(2048)).toBe('2 KB')
		expect(formatBytes(5 * 1024 ** 2)).toBe('5.0 MB')
		expect(formatBytes(3 * 1024 ** 3)).toBe('3.00 GB')
	})
	it('estimates size from rate and duration', () => {
		const fast = estimate({ points: 1001, intervalS: 0, maxMinutes: 10 })
		expect(fast.rate).toBe(4)
		expect(fast.bytes).toBe(2400 * 2010)
		expect(estimate({ points: 501, intervalS: 60, maxMinutes: 60 }).rows).toBe(60)
		expect(estimate({ points: 501, intervalS: 0.1, maxMinutes: 1 }).rate).toBe(4)
	})
	it('names a band', () => {
		expect(bandName(902, 928)).toBe('902-928 MHz')
		expect(bandName('433.05', 434.79)).toBe('433.05-434.79 MHz')
	})
})
