// Client-side file downloads and CSV encoding. Exports are assembled from data
// the browser already holds, so none of this needs a server round trip.

/** Trigger a download of in-memory text. */
export function downloadText(filename, mime, text) {
  const blob = new Blob([text], { type: mime });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  // A detached anchor does not reliably fire in Firefox, so it goes in the
  // document for the duration of the click.
  document.body.appendChild(anchor);
  anchor.click();
  document.body.removeChild(anchor);
  // Revoking synchronously cancels the download in Safari.
  setTimeout(() => URL.revokeObjectURL(url), 0);
}

/** One CSV field.
 *
 *  `guardFormula` is opt-in rather than applied everywhere because a signed
 *  delta legitimately starts with "-". Every numeric column is emitted as a
 *  number for that reason, which leaves the guard free to cover all
 *  operator-supplied text with no collateral. */
export function csvCell(value, { guardFormula = false } = {}) {
  if (value == null) return '';
  if (typeof value === 'number') return Number.isFinite(value) ? String(value) : '';
  let text = String(value);
  if (guardFormula && /^[=+\-@\t\r]/.test(text)) text = `'${text}`;
  // Leading/trailing spaces are silently eaten by some readers unless quoted.
  if (/["\r\n,]/.test(text) || text !== text.trim()) {
    return `"${text.replace(/"/g, '""')}"`;
  }
  return text;
}

/** Rows of already-encoded cells -> a CSV body. */
export function toCsv(rows) {
  return rows.map((row) => row.join(',')).join('\r\n');
}

/** Excel reads a UTF-8 CSV as the local codepage unless it sees a BOM, which
 *  mangles accented operator names. */
export const CSV_BOM = '﻿';
export const CSV_MIME = 'text/csv;charset=utf-8';
export const GEOJSON_MIME = 'application/geo+json';

/** Free text -> a filename fragment safe on every platform. */
export function safeFilename(text) {
  return String(text ?? '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 60) || 'untitled';
}

/** "2026-08-05T13:41:07Z" -> "20260805-1341", for filenames that sort. */
export function stampFragment(isoStamp) {
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(String(isoStamp ?? ''));
  if (!match) return 'undated';
  const [, y, m, d, hh, mm] = match;
  return `${y}${m}${d}-${hh}${mm}`;
}
