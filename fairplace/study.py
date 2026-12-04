"""Vectorized exhaustive research evaluation; does not replace website optimizer."""
from itertools import combinations
from pathlib import Path
import sys
import math

DEPS = Path(__file__).parent/'.deps'
if DEPS.exists():
    sys.path.insert(0, str(DEPS))
import numpy as np

from optimizer import metrics, access, objective


def screened_dataset(raw):
    """Primary study credits only the explicitly source-documented inventory.

    Preserve raw acquisition snapshots; OSM tags alone do not establish that a
    distribution warehouse offers public grocery pickup.
    """
    data = dict(raw)
    keep = [j for j,site in enumerate(raw['existing']) if site['id'].startswith('study-')]
    if not keep:
        raise ValueError('No source-documented study baseline services')
    data['existing'] = [raw['existing'][j] for j in keep]
    data['excluded_unconfirmed_services'] = [s for j,s in enumerate(raw['existing']) if j not in keep]
    data['existing_matrix'] = [[row[j] for j in keep] for row in raw['existing_matrix']]
    data['baseline'] = [min(row) for row in data['existing_matrix']]
    return data


def catalog(matrix, existing, demand, budget):
    matrix = np.asarray(matrix, dtype=float)
    existing = np.asarray(existing, dtype=float)
    weights = np.asarray([d['population'] for d in demand], dtype=float)
    if matrix.ndim!=2 or matrix.shape[0]!=len(weights) or existing.shape!=(len(weights),):
        raise ValueError('Matrix, existing times, and demand must align')
    if not 1<=budget<=matrix.shape[1] or not np.isfinite(matrix).all() or (matrix<0).any():
        raise ValueError('Invalid budget or travel matrix')
    if not np.isfinite(existing).all() or (existing<0).any() or not np.isfinite(weights).all() or (weights<=0).any():
        raise ValueError('Invalid existing times or populations')
    choices = np.asarray(list(combinations(range(matrix.shape[1]), budget)), dtype=int)
    times = np.minimum(matrix[:, choices].min(axis=2).T, existing)
    means = (times*weights).sum(axis=1)/weights.sum()
    order = np.argsort(-times, axis=1, kind='stable')
    sorted_times = np.take_along_axis(times, order, axis=1)
    sorted_weights = np.broadcast_to(weights, times.shape)
    sorted_weights = np.take_along_axis(sorted_weights, order, axis=1)
    prior_mass = np.cumsum(sorted_weights, axis=1)-sorted_weights
    tail = weights.sum()*.1
    take = np.minimum(sorted_weights, np.maximum(0, tail-prior_mass))
    tails = (take*sorted_times).sum(axis=1)/tail
    return {'choices':choices, 'times':times, 'mean':means, 'cvar90':tails}


def best(table, equity):
    scores = (1-equity)*table['mean']+equity*table['cvar90']
    # Match the website's 1e-9 tolerance and lexicographic tie handling.
    index = int(np.flatnonzero(scores<=scores.min()+1e-9)[0])
    return tuple(int(j) for j in table['choices'][index]), float(scores[index])


def perturb(dataset, rng, demand_range=.2, travel_range=.2, site_range=.1):
    demand = [dict(d) for d in dataset['demand']]
    weights = np.asarray([d['population'] for d in demand], dtype=float)
    revised = weights*rng.uniform(1-demand_range, 1+demand_range, len(weights))
    revised *= weights.sum()/revised.sum()
    for d,w in zip(demand, revised):
        d['population'] = float(w)
    # Share a neighborhood factor across all destinations; site factors allow
    # relative destination costs to change. Preserve unreachable penalties.
    row = rng.uniform(1-travel_range, 1+travel_range, (len(weights),1))
    def adjust(values):
        original = np.asarray(values, dtype=float)
        columns = rng.uniform(1-site_range, 1+site_range, (1,original.shape[1]))
        return np.where(original>=240, 240, np.minimum(240, original*row*columns))
    matrix = adjust(dataset['matrix'])
    existing_matrix = adjust(dataset['existing_matrix'])
    return matrix, existing_matrix.min(axis=1), demand


def evaluate_selection(matrix, existing, demand, selected, equity, threshold):
    times = access(matrix, existing, selected)
    weights = [d['population'] for d in demand]
    return {'metrics':metrics(times, demand, threshold), 'objective':objective(times, weights, equity)}


def pareto_indices(rows):
    """Nondominated mean/CVaR points; equal-coordinate solutions all remain."""
    return [i for i,a in enumerate(rows) if not any(
        b['mean']<=a['mean']+1e-9 and b['cvar90']<=a['cvar90']+1e-9 and
        (b['mean']<a['mean']-1e-9 or b['cvar90']<a['cvar90']-1e-9)
        for j,b in enumerate(rows) if j!=i)]


def summarize(values):
    return {name:float(np.quantile(values,q)) for name,q in [('p05',.05),('median',.5),('p95',.95)]}
