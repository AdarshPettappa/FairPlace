
# FairPlace — Equity-Aware Geospatial Optimization Platform

**An end-to-end geospatial optimization system for intelligent community resource allocation.**

FairPlace is a full-stack platform designed to identify optimal locations for community food distribution centers using real-world geographic data, graph algorithms, and mathematical optimization.

The system evaluates the trade-off between **operational efficiency and equitable accessibility**, helping organizations improve service coverage without disproportionately disadvantaging underserved communities.

> **Project Status:** Under development. The architecture, optimization methodology, and evaluation plan are defined. Implementation progress and experimental results will be documented as components are completed.

## Tech Stack

| Layer | Technologies |
|---|---|
| Backend | Python, Flask, REST APIs |
| Frontend | React, TypeScript, MapLibre GL |
| Optimization | Google OR-Tools, Mixed-Integer Programming |
| Graph Algorithms | NetworkX, OSMnx, Dijkstra's Algorithm |
| Geospatial Processing | GeoPandas, OpenStreetMap |
| Data Sources | U.S. Census, ACS, USDA |
| Testing | Pytest |
| Cloud (Optional) | AWS Lambda, API Gateway, S3 |

## System Architecture

```text
                External Data Sources
          Census / ACS / USDA / OpenStreetMap
                           |
                           v
                Data Processing Pipeline
                - Data ingestion
                - Geographic normalization
                - Road-network construction
                           |
                           v
                 Travel-Time Engine
                - Graph-based routing
                - Shortest-path computation
                - Travel-time matrix caching
                           |
                           v
                  Optimization Engine
                +-------------------+
                | Greedy Coverage   |
                | P-Median          |
                | Equity-Aware CVaR |
                +-------------------+
                           |
                           v
                  Evaluation Engine
                - Accessibility metrics
                - Efficiency/equity trade-offs
                - Sensitivity analysis
                - Robustness testing
                           |
                           v
                    Flask REST API
                           |
                           v
                React + MapLibre Dashboard
                - Interactive location maps
                - Optimization parameters
                - Comparative visualizations
```

## Problem Statement

Traditional facility-location algorithms prioritize minimizing average travel distance or maximizing overall population coverage.

However, these approaches can overlook smaller, underserved communities that experience disproportionately long travel times.

FairPlace addresses this problem by incorporating equity-aware optimization into location selection.

Given:

- A set of population-weighted demand locations
- Existing community service facilities
- A set of feasible candidate facilities
- Road-network travel times
- A limited budget of new facilities

The system aims to select locations that minimize overall travel burden while improving accessibility for the most underserved residents.

The initial proposed study area is **Washtenaw County, Michigan**.

## Core Algorithms

### 1. Greedy Coverage Optimization

A heuristic baseline that iteratively selects the candidate facility providing the greatest additional population coverage.

At each iteration:

1. Evaluate all remaining candidate locations.
2. Compute newly covered population within a travel-time threshold.
3. Select the candidate with the highest marginal coverage gain.
4. Repeat until the facility budget is exhausted or no additional improvement is possible.

This provides a relatively inexpensive baseline for comparison with exact optimization methods.

### 2. Population-Weighted P-Median Optimization

A facility-location optimization model that minimizes total population-weighted travel time.

**Objective:**

```text
Minimize: SUM(population[i] * travel_time[i])
```

Subject to:

- A maximum number of new facilities
- Valid demand-to-facility assignments
- Assignments only to existing or selected facilities
- Candidate-site feasibility constraints

The model is formulated using mixed-integer programming and Google OR-Tools.

### 3. Equity-Aware CVaR Optimization

FairPlace's proposed optimization variant balances average travel time against the travel burden experienced by the worst-served population.

**Objective:**

```text
Minimize:

(1 - lambda) * MeanTravelTime
    + lambda * CVaR_90(TravelTime)
```

Where:

- `lambda` controls the trade-off between efficiency and equity.
- `MeanTravelTime` represents population-weighted average travel time.
- `CVaR_90` measures average travel time among the worst-served 10% of the population.

**Interpretation:**

| Lambda | Optimization Priority |
|---|---|
| 0.00 | Minimize average travel time |
| 0.25 | Primarily efficiency |
| 0.50 | Balanced objective |
| 0.75 | Primarily equity |
| 1.00 | Minimize worst-tail travel burden |

The goal is to quantify whether improving accessibility for underserved communities requires substantial sacrifices in overall efficiency.

## Geospatial Data Pipeline

The planned data pipeline integrates public geographic and demographic datasets.

**1. Demand modeling**

- Extract census tract populations.
- Incorporate household vehicle-access indicators.
- Represent geographic demand locations.
- Normalize demographic and geographic data.

**2. Road-network processing**

- Construct walking and driving graphs using OSMnx.
- Map demand points and facilities to network nodes.
- Compute shortest-path travel times.
- Generate reusable demand-to-facility travel-time matrices.

**3. Candidate facility modeling**

- Identify plausible community pickup locations.
- Incorporate existing food-assistance facilities.
- Validate candidate locations where possible.
- Apply facility-count and feasibility constraints.

## Backend API — Planned

The backend exposes optimization and geospatial functionality through Flask REST endpoints.

### Run Optimization

```http
POST /api/optimize
Content-Type: application/json
```

Example request:

```json
{
  "budget": 3,
  "objective": "equity",
  "lambda": 0.5,
  "travel_mode": "driving"
}
```

Example response:

```json
{
  "selected_site_ids": ["site_12", "site_27", "site_41"],
  "metrics": {
    "average_travel_time_minutes": 14.2,
    "cvar_90_minutes": 24.5,
    "population_coverage_percentage": 83.1
  }
}
```

*The API schema and values above are illustrative, not measured project results.*

### Additional Endpoints

| Method | Endpoint | Description |
|---|---|---|
| GET | `/api/sites` | Retrieve existing and candidate facilities |
| GET | `/api/tracts` | Retrieve neighborhood geographic data |
| POST | `/api/optimize` | Execute a facility-location optimization |
| GET | `/api/results/{id}` | Retrieve optimization results |
| GET | `/api/experiments` | Compare experiment configurations |

## Evaluation Framework

FairPlace is designed to evaluate both system performance and optimization quality.

### Accessibility Metrics

- Population-weighted mean travel time
- 90th-percentile travel time
- Conditional Value at Risk (CVaR)
- Population coverage within travel-time thresholds
- Accessibility differences across vehicle-access groups

### Engineering Metrics

- Optimization runtime
- Travel-time matrix construction time
- Solver feasibility and optimality status
- Sensitivity to candidate-site count
- Stability of selected facilities under input perturbations

### Planned Experiments

Evaluate facility budgets of:

```python
budgets = [1, 2, 3, 5]
```

Evaluate efficiency-equity trade-offs using:

```python
equity_weights = [0.0, 0.25, 0.5, 0.75, 1.0]
```

Experiments will compare:

1. Greedy coverage
2. Population-weighted p-median
3. Equity-aware CVaR optimization

Walking and driving accessibility will be evaluated as distinct scenarios.

## Engineering Design Considerations

### Performance

- Precompute and reuse road-network travel-time matrices.
- Avoid repeated shortest-path calculations across optimization experiments.
- Reduce optimization complexity through candidate-site filtering when necessary.
- Profile preprocessing and solver runtimes independently.

### Reliability and Correctness

- Validate geographic coordinates and demand inputs.
- Detect unreachable network destinations.
- Enforce facility-budget and assignment constraints.
- Verify optimization results against small known-answer test cases.
- Handle infeasible solver configurations explicitly.

### Reproducibility

- Use deterministic experiment configurations where supported.
- Preserve dataset provenance and processing assumptions.
- Record optimization parameters and solver status.
- Export results for repeatable evaluation.

### Extensibility

The architecture separates data ingestion, graph computation, optimization, evaluation, and API layers so that new datasets or objectives can be integrated independently.

## Proposed Repository Structure

```text
fairplace/
├── backend/
│   ├── app.py
│   ├── data/
│   │   ├── raw/
│   │   └── processed/
│   ├── pipeline/
│   │   ├── census.py
│   │   ├── road_network.py
│   │   └── travel_matrix.py
│   ├── optimization/
│   │   ├── greedy.py
│   │   ├── pmedian.py
│   │   └── equity.py
│   ├── evaluation/
│   │   ├── metrics.py
│   │   ├── experiments.py
│   │   └── robustness.py
│   └── tests/
├── frontend/
│   └── src/
├── notebooks/
├── results/
└── README.md
```

## Development Roadmap

- [ ] Implement geographic data ingestion and preprocessing
- [ ] Construct road-network travel-time matrices
- [ ] Implement greedy facility selection
- [ ] Implement population-weighted p-median optimization
- [ ] Implement equity-aware CVaR optimization
- [ ] Develop automated evaluation and robustness experiments
- [ ] Expose optimization functionality through Flask APIs
- [ ] Build an interactive React + MapLibre dashboard
- [ ] Add integration tests and performance benchmarks
- [ ] Document experimental results and key findings

## Research Goals

The project investigates three questions:

1. Can equity-aware facility placement significantly reduce travel burdens for underserved communities?
2. What is the trade-off between minimizing average travel time and improving worst-case accessibility?
3. How robust are recommended facility locations to uncertainty in population demand and travel-time estimates?

FairPlace aims to produce a reproducible, data-driven framework for evaluating these questions.

## Author

**Adarsh Pettappa**

M.S. Computer Science — University of Michigan

Focus: Software Engineering, Backend Systems, Distributed Systems, and Optimization
