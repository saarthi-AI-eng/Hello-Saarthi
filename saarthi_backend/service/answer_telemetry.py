"""Aggregate existing AI traces without exposing prompts or user identifiers."""
import json
import math
from datetime import datetime, timedelta, timezone
from src.telemetry.traces import TRACE_DIR


def summary():
    cutoff = (datetime.now(timezone.utc) - timedelta(days=30)).timestamp()
    latency, tiers, hits, count = [], {}, 0, 0
    for path in sorted(TRACE_DIR.glob('*.jsonl'))[-31:]:
        with path.open(encoding='utf-8') as stream:
            for line in stream:
                try:
                    row = json.loads(line)
                    if float(row.get('ts', 0)) < cutoff:
                        continue
                    count += 1
                    hits += int(bool((row.get('cache') or {}).get('hit')))
                    tier = str(row.get('tier', 'unknown'))
                    tiers[tier] = tiers.get(tier, 0) + 1
                    value = row.get('latency_ms')
                    if isinstance(value, (float, int)) and math.isfinite(value) and value >= 0:
                        latency.append(value)
                except (ValueError, TypeError, AttributeError):
                    continue
    latency.sort()
    def percentile(p):
        return latency[max(0, math.ceil(len(latency)*p)-1)] if latency else None
    return {'windowDays': 30, 'answers': count, 'latencySamples': len(latency),
            'p50Ms': percentile(.5), 'p95Ms': percentile(.95),
            'cacheHitRate': hits/count if count else None, 'tiers': tiers}
