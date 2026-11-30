"""Summarize measured evidence and keep target status separate."""

def evaluation_metrics(data):
    cases = data.get('cases', [])
    scores = []
    for case in cases:
        votes = list(case.get('reviews', {}).values())
        adjudication = case.get('adjudication')
        scores.append(adjudication['verdict'] if adjudication and len(votes) >= 2 else
                      votes[0] if len(votes) >= 2 and len(set(votes)) == 1 else None)
    measured = len(cases) == 50 and all(s is not None for s in scores)
    correct = scores.count('correct')
    timings = data.get('timings', [])
    import statistics
    # Paired task timings, with five distinct participants on each of 20 tasks.
    groups = {}
    for t in timings:
        groups.setdefault(t['task'], set()).add(t['participant'])
    timing_ready = len(timings) == 100 and len(groups) == 20 and all(len(v) == 5 for v in groups.values())
    speed = statistics.median(t['manualSeconds'] / t['saarthiSeconds'] for t in timings) if timing_ready else None
    code = data.get('codeCases', [])
    code_ready = len(code) == 30 and len({c['id'] for c in code}) == 30
    success = sum(c['passed'] for c in code)
    return {
        'accuracy': {'status': ('passed' if correct >= 45 else 'failed') if measured else 'awaiting_review', 'correct': correct, 'total': len(cases), 'value': correct / 50 if measured else None, 'target': .9},
        'speed': {'status': ('passed' if speed >= 10 else 'failed') if speed is not None else 'not_measured', 'value': speed, 'samples': len(timings), 'target': 10},
        'code': {'status': ('passed' if success >= 27 else 'failed') if code_ready else 'not_measured', 'value': success / 30 if code_ready else None, 'total': len(code), 'target': .9},
    }
