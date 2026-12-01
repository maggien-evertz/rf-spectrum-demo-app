"""CFAR (constant false alarm rate) signal detection on one sweep.

For every bin, the noise is estimated from the bins around it -- a window of
``ref_bins`` on each side, skipping ``guard_bins`` next to the bin so a wide
signal's own skirts don't count as noise -- and the bin is a detection when it
is ``margin_db`` above that local noise. The threshold follows the local noise
floor, so the false-alarm rate stays the same in a quiet band and a noisy one,
and nothing has to be learned first.

  os  ordered statistic, greatest-of: the noise is a percentile (default 25th)
      of each side's reference cells, taking the higher side. A strong
      neighbour or a wide carrier filling part of the window doesn't lift it,
      so weak signals next to strong ones and the middle of wide carriers are
      still found; taking the higher side stops false alarms along a step in
      the noise floor. Default.
  ca  cell averaging: the mean power (linear) of the reference cells. The
      textbook detector; best on flat noise, masked by strong neighbours.

The 7881SA's trace is log-detected and averaged, not the exponential noise the
textbook CA-CFAR false-alarm formula assumes, so the sensitivity is set as a dB
margin above the local noise rather than a probability.

Detected bins are grouped into signals (gaps up to ``merge_gap_bins`` bridged):
centre, width, peak and SNR (peak over the local noise there).
"""
import numpy as np

import spectrum_core as sc

DEFAULTS = {
    'enabled': True,
    'method': 'os',
    'ref_bins': 64,
    'guard_bins': 4,
    'percentile': 25.0,
    'margin_db': 10.0,
    'merge_gap_bins': 1,
    'confirm_anomalies': False,   # anomalies must also be CFAR detections
}
FIELDS = {
    'ref_bins': (int, 2, 1000),
    'guard_bins': (int, 0, 200),
    'percentile': (float, 1.0, 99.0),
    'margin_db': (float, 1.0, 60.0),
    'merge_gap_bins': (int, 0, 50),
}
METHODS = ('os', 'ca')
MAX_SIGNALS = 200


def settings_of(cfg):
    out = dict(DEFAULTS)
    out.update({k: v for k, v in (cfg.get('cfar') or {}).items() if k in DEFAULTS})
    return out


def validate_settings(update, current):
    """Partial update of the 'cfar' config block -> (new_block, errors)."""
    new = dict(DEFAULTS)
    new.update(current or {})
    errors = []
    if not isinstance(update, dict):
        return new, ['cfar must be an object']
    for key in ('enabled', 'confirm_anomalies'):
        if key in update:
            new[key] = bool(update[key])
    if 'method' in update:
        if update['method'] in METHODS:
            new['method'] = update['method']
        else:
            errors.append('cfar.method must be os or ca')
    for key, (typ, lo, hi) in FIELDS.items():
        if key not in update:
            continue
        try:
            val = typ(update[key])
        except (TypeError, ValueError):
            errors.append(f'cfar.{key} must be a number')
            continue
        if not lo <= val <= hi:
            errors.append(f'cfar.{key} must be between {lo} and {hi}')
            continue
        new[key] = val
    return new, errors


def _reference(power, ref, guard):
    """(n, 2*ref) array of each bin's reference cells (edges mirrored)."""
    n = power.size
    pad = ref + guard
    p = np.pad(power, pad, mode='reflect') if n > pad else np.pad(power, pad, mode='edge')
    view = np.lib.stride_tricks.sliding_window_view(p, ref)     # view[j] = p[j : j+ref]
    idx = np.arange(n)
    left = view[idx]                       # p[i : i+ref]            = power[i-pad : i-guard]
    right = view[idx + ref + 2 * guard + 1]  # p[i+pad+guard+1 : ...] = power[i+guard+1 : i+pad+1]
    return np.concatenate((left, right), axis=1)


def noise_estimate(power, s):
    """Local noise level (dBm) per bin."""
    power = np.asarray(power, dtype=np.float32)
    ref = max(1, int(s['ref_bins']))
    guard = max(0, int(s['guard_bins']))
    if power.size < 3:
        return power.copy()
    if 2 * (ref + guard) + 1 > power.size:   # small span: shrink the window to fit
        ref = max(1, (power.size - 1) // 2 - guard)
        if ref < 1:
            guard, ref = 0, max(1, (power.size - 1) // 2)
    cells = _reference(power, ref, guard)
    if s['method'] == 'ca':
        return (10 * np.log10(np.mean(np.power(10.0, cells / 10.0), axis=1))).astype(np.float32)
    # Greatest-of the two sides: at a step in the noise floor, the side on the
    # lower floor would pull a pooled estimate down and the high side would
    # false-alarm along the edge.
    left = np.percentile(cells[:, :ref], s['percentile'], axis=1)
    right = np.percentile(cells[:, ref:], s['percentile'], axis=1)
    return np.maximum(left, right).astype(np.float32)


def detect(power, s, ignore=None):
    """-> (threshold dBm array, hit mask, noise dBm array)."""
    power = np.asarray(power, dtype=np.float32)
    noise = noise_estimate(power, s)
    threshold = noise + float(s['margin_db'])
    hits = power > threshold
    if ignore is not None:
        hits &= ~ignore
    return threshold, hits, noise


def group(hits, gap):
    """[(lo, hi)] runs of hits, gaps up to ``gap`` bins bridged."""
    idx = np.flatnonzero(hits)
    if idx.size == 0:
        return []
    runs = []
    lo = prev = int(idx[0])
    for i in idx[1:]:
        i = int(i)
        if i - prev > gap + 1:
            runs.append((lo, prev))
            lo = i
        prev = i
    runs.append((lo, prev))
    return runs


def widen(hits, gap):
    """The hit mask with bridged gaps filled (what ``group`` treats as one signal)."""
    out = hits.copy()
    for lo, hi in group(hits, gap):
        out[lo:hi + 1] = True
    return out


def signals(power, start_hz, delta_hz, s, ignore=None, baseline_threshold=None):
    """CFAR signals in one sweep, strongest first.

    ``baseline_threshold`` (the anomaly detector's per-bin alarm level), when
    given, marks each signal as new (above it somewhere) or known.
    """
    power = np.asarray(power, dtype=np.float32)
    threshold, hits, noise = detect(power, s, ignore)
    out = []
    for lo, hi in group(hits, int(s['merge_gap_bins'])):
        seg = power[lo:hi + 1]
        k = lo + int(np.argmax(seg))
        sig = {
            'center_mhz': round((start_hz + (lo + hi) / 2 * delta_hz) / 1e6, 4),
            'low_mhz': round((start_hz + (lo - 0.5) * delta_hz) / 1e6, 4),
            'high_mhz': round((start_hz + (hi + 0.5) * delta_hz) / 1e6, 4),
            'width_mhz': round((hi - lo + 1) * delta_hz / 1e6, 4),
            'peak_mhz': round((start_hz + k * delta_hz) / 1e6, 4),
            'peak_dbm': round(float(power[k]), 1),
            'noise_dbm': round(float(noise[k]), 1),
            'snr_db': round(float(power[k] - noise[k]), 1),
            'bins': hi - lo + 1,
        }
        if baseline_threshold is not None:
            sig['new'] = bool(np.any(seg > baseline_threshold[lo:hi + 1]))
        out.append(sig)
    out.sort(key=lambda x: -x['snr_db'])
    return out[:MAX_SIGNALS], threshold, hits


def summary(sigs, threshold, hits):
    """Compact block for the monitor state (the page plots ``threshold``)."""
    return {'count': len(sigs), 'new': sum(1 for x in sigs if x.get('new')),
            'occupied_pct': round(100.0 * float(np.count_nonzero(hits)) / max(1, hits.size), 2),
            'signals': sigs,
            'threshold': np.round(sc.downsample_max(threshold)[0], 1).tolist()}
