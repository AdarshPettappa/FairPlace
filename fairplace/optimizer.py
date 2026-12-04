"""Small, exact facility-location models. Times are minutes; weights are residents."""
from itertools import combinations
import math


def weighted_quantile(values, weights, q):
    target = sum(weights) * q
    cumulative = 0
    for value, weight in sorted(zip(values, weights)):
        cumulative += weight
        if cumulative >= target:
            return value
    return max(values)


def cvar(values, weights, alpha=0.9):
    """Weighted upper-tail mean, including fractional mass at the cutoff."""
    remaining = sum(weights) * (1 - alpha)
    tail_mass = remaining
    total = 0.0
    for value, weight in sorted(zip(values, weights), reverse=True):
        take = min(weight, remaining)
        total += value * take
        remaining -= take
        if remaining <= 1e-8:
            break
    return total / tail_mass


def access(matrix, existing, selected):
    return [min([existing[i]] + [row[j] for j in selected]) for i, row in enumerate(matrix)]


def objective(times, weights, equity):
    mean = sum(t * w for t, w in zip(times, weights)) / sum(weights)
    return (1 - equity) * mean + equity * cvar(times, weights)


def metrics(times, demand, threshold):
    weights = [d['population'] for d in demand]
    total = sum(weights)
    def group_mean(group):
        mass = sum(weights[i] for i in group)
        return sum(times[i] * weights[i] for i in group) / mass if mass else None
    low = [i for i, d in enumerate(demand) if d.get('no_vehicle_share') is not None and d['no_vehicle_share'] >= .15]
    other = [i for i, d in enumerate(demand) if d.get('no_vehicle_share') is not None and d['no_vehicle_share'] < .15]
    return {
        'mean': sum(t*w for t, w in zip(times, weights)) / total,
        'p90': weighted_quantile(times, weights, .9),
        'cvar90': cvar(times, weights),
        'coverage': 100 * sum(w for t, w in zip(times, weights) if t <= threshold) / total,
        'population': total,
        'low_vehicle_mean': group_mean(low),
        'other_vehicle_mean': group_mean(other),
        'unreachable_population': sum(w for t, w in zip(times, weights) if t >= 240),
    }


def solve(matrix, existing, demand, p, equity, threshold):
    if not matrix or not matrix[0] or len(matrix) != len(demand) or len(existing) != len(demand):
        raise ValueError('Demand, facilities, and travel-time matrix must be nonempty and aligned.')
    n = len(matrix[0])
    if any(len(row) != n for row in matrix):
        raise ValueError('Travel-time rows must have equal length.')
    weights = [d['population'] for d in demand]
    if any(not math.isfinite(w) or w <= 0 for w in weights) or not 1 <= p <= n or not 0 <= equity <= 1:
        raise ValueError('Invalid population, site budget, or equity weight.')
    if any(not math.isfinite(t) or t < 0 for row in matrix for t in row) or any(not math.isfinite(t) or t < 0 for t in existing):
        raise ValueError('Travel times must be finite and nonnegative.')

    best_mean = best_equity = float('inf')
    mean_sites = equity_sites = None
    evaluated = 0
    # With no opening costs or capacity limits, opening p sites cannot worsen access.
    for choice in combinations(range(n), p):
        times = access(matrix, existing, choice)
        mean_score = objective(times, weights, 0)
        eq_score = objective(times, weights, equity)
        if mean_score < best_mean - 1e-9:
            best_mean, mean_sites = mean_score, choice
        if eq_score < best_equity - 1e-9:
            best_equity, equity_sites = eq_score, choice
        evaluated += 1

    greedy = []
    for _ in range(p):
        def coverage_key(j):
            times = access(matrix, existing, greedy + [j])
            covered = sum(w for t, w in zip(times, weights) if t <= threshold)
            return (-covered, objective(times, weights, 0), j)
        greedy.append(min((j for j in range(n) if j not in greedy), key=coverage_key))

    models = {}
    for name, selection in [('equity', equity_sites), ('median', mean_sites), ('greedy', greedy)]:
        times = access(matrix, existing, selection)
        assignments = []
        for i, row in enumerate(matrix):
            nearest = min(selection, key=lambda j: (row[j], j))
            assignments.append(nearest if row[nearest] < existing[i] - 1e-6 else None)
        models[name] = {'selected': list(selection), 'times': times,
                        'assignments': assignments,
                        'metrics': metrics(times, demand, threshold)}
    return {'models': models, 'before': metrics(existing, demand, threshold),
            'combinations_evaluated': evaluated, 'solver': 'Exact enumeration over the displayed candidate set'}
