"""Reproduce the Dearborn experiment from frozen matrices, entirely offline."""
import csv
from datetime import datetime, timezone
import hashlib
import html
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT/'.study-deps'))
from study import catalog, best, perturb, evaluate_selection, pareto_indices, summarize, screened_dataset, np
from optimizer import solve, metrics
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.ticker import MaxNLocator

DIRECTORY = ROOT/'data/studies/dearborn'
OUTPUT = DIRECTORY/'results'


def csv_write(name, rows):
    if not rows:
        return
    with (OUTPUT/name).open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def nominal_runs(data, protocol, mode):
    rows, selections = [], {}
    for p in protocol['budgets']:
        started = time.perf_counter()
        table = catalog(data['matrix'], data['baseline'], data['demand'], p)
        catalog_seconds = time.perf_counter()-started
        reference = solve(data['matrix'], data['baseline'], data['demand'], p, 0, protocol['threshold_minutes'])
        for equity in protocol['equity_weights']:
            selected,score = best(table,equity)
            selections[p,equity] = selected
            result = evaluate_selection(data['matrix'],data['baseline'],data['demand'],selected,equity,protocol['threshold_minutes'])
            rows.append({'mode':mode, 'budget':p, 'model':'equity', 'equity':equity,
                         'selected':list(selected), 'selected_names':[data['candidates'][j]['name'] for j in selected],
                         **result['metrics'], 'objective':score, 'catalog_seconds':catalog_seconds,
                         'combinations':len(table['choices'])})
        for name in ('median','greedy'):
            row = reference['models'][name]
            rows.append({'mode':mode, 'budget':p, 'model':name, 'equity':0 if name=='median' else None,
                         'selected':row['selected'], 'selected_names':[data['candidates'][j]['name'] for j in row['selected']],
                         **row['metrics'], 'objective':None, 'catalog_seconds':catalog_seconds,
                         'combinations':len(table['choices'])})
        subset = [r for r in rows if r['budget']==p]
        frontier = pareto_indices(subset)
        for index,row in enumerate(subset):
            row['pareto_among_reported_models'] = index in frontier
    return rows,selections


def robustness(data, protocol, mode, selections):
    rows, frequencies = [], []
    rng = np.random.default_rng(protocol['seed']+(0 if mode=='walk' else 1))
    kinds = [('demand',protocol['demand_relative_range'],0,0),
             ('travel',0,protocol['travel_relative_range'],protocol['site_relative_range']),
             ('joint',protocol['demand_relative_range'],protocol['travel_relative_range'],protocol['site_relative_range'])]
    for kind,dr,tr,sr in kinds:
        observations = {(p,eq):[] for p,eq in selections}
        counts = {(p,eq):np.zeros(len(data['candidates']),dtype=int) for p,eq in selections}
        for replicate in range(protocol['replicates']):
            matrix,existing,demand = perturb(data,rng,dr,tr,sr)
            for p in protocol['budgets']:
                table = catalog(matrix,existing,demand,p)
                for eq in protocol['equity_weights']:
                    selected,optimum = best(table,eq)
                    frozen = selections[p,eq]
                    evaluation = evaluate_selection(matrix,existing,demand,frozen,eq,protocol['threshold_minutes'])
                    regret = max(0,evaluation['objective']-optimum)
                    observation = {'exact':set(selected)==set(frozen),
                        'jaccard':len(set(selected)&set(frozen))/len(set(selected)|set(frozen)),
                        'regret_minutes':regret,
                        'regret_percent':100*regret/optimum if optimum>1e-9 else None,
                        'frozen_mean':evaluation['metrics']['mean'], 'frozen_cvar90':evaluation['metrics']['cvar90']}
                    observations[p,eq].append(observation)
                    counts[p,eq][list(selected)] += 1
            if (replicate+1)%25==0:
                print(f'{mode} {kind}: {replicate+1}/{protocol["replicates"]}',flush=True)
        for (p,eq),items in observations.items():
            row = {'mode':mode,'scenario':kind,'budget':p,'equity':eq,'replicates':len(items),
                   'exact_set_percent':100*sum(item['exact'] for item in items)/len(items),
                   'mean_jaccard':sum(item['jaccard'] for item in items)/len(items)}
            for key in ('regret_minutes','regret_percent','frozen_mean','frozen_cvar90'):
                values = [item[key] for item in items if item[key] is not None]
                row.update({key+'_'+q:value for q,value in summarize(values).items()})
            rows.append(row)
            for j,count in enumerate(counts[p,eq]):
                frequencies.append({'mode':mode,'scenario':kind,'budget':p,'equity':eq,
                                    'candidate_id':data['candidates'][j]['id'], 'candidate_name':data['candidates'][j]['name'],
                                    'selection_percent':100*int(count)/len(items)})
    return rows,frequencies


def additional_scenarios(data, protocol, mode, selections):
    rows = []
    retained = [j for j,site in enumerate(data['existing']) if not site['study_uncertain']]
    if not retained:
        raise ValueError('Conservative inventory scenario needs at least one documented retained service')
    conservative = np.asarray(data['existing_matrix'])[:,retained].min(axis=1).tolist()
    weighted = [dict(d,population=d['population']*(2 if (d.get('no_vehicle_share') or 0)>=.15 else 1)) for d in data['demand']]
    reachable = [i for i,row in enumerate(data['matrix']) if min(row+[data['baseline'][i]])<240]
    scenarios = [('conservative_inventory',data['matrix'],conservative,data['demand'],data['demand']),
                 ('double_low_vehicle_weights',data['matrix'],data['baseline'],weighted,data['demand'])]
    if len(reachable)<len(data['demand']):
        subset = [data['demand'][i] for i in reachable]
        scenarios.append(('reachable_tracts_only',[data['matrix'][i] for i in reachable],
                          [data['baseline'][i] for i in reachable],subset,subset))
    for label,matrix,baseline,demand,evaluation_demand in scenarios:
        for p in protocol['budgets']:
            table = catalog(matrix,baseline,demand,p)
            for eq in protocol['equity_weights']:
                selected,_ = best(table,eq)
                frozen = selections[p,eq]
                evaluation = evaluate_selection(matrix,baseline,evaluation_demand,selected,eq,protocol['threshold_minutes'])
                row = {'mode':mode,'scenario':label,'budget':p,'equity':eq,
                       'selected':list(selected),'retained_existing_count':len(retained) if label=='conservative_inventory' else len(data['existing']),
                       'same_as_nominal':set(selected)==set(frozen),
                       'excluded_population':sum(d['population'] for d in data['demand'])-sum(d['population'] for d in evaluation_demand),
                       **evaluation['metrics']}
                # Report results under original resident weights even when the
                # selection objective used alternative policy weights.
                rows.append(row)
    return rows


def charts(datasets, nominal, stress):
    plt.rcParams.update({'font.size':10, 'axes.spines.top':False,'axes.spines.right':False})
    fig,axes = plt.subplots(2,4,figsize=(16,8),layout='constrained')
    for i,mode in enumerate(('walk','drive')):
        for j,p in enumerate((1,2,3,5)):
            ax = axes[i,j]
            points = [r for r in nominal if r['mode']==mode and r['budget']==p and r['model']=='equity']
            ax.plot([r['mean'] for r in points],[r['cvar90'] for r in points],'-o',color='#147c73')
            grouped = {}
            for r in points:
                grouped.setdefault((round(r['mean'],6),round(r['cvar90'],6)),[]).append(str(r['equity']))
            for (x,y),labels in grouped.items():
                ax.annotate(','.join(labels),(x,y),xytext=(4,7),textcoords='offset points',fontsize=7)
            ax.margins(x=.23,y=.18)
            greedy = next(r for r in nominal if r['mode']==mode and r['budget']==p and r['model']=='greedy')
            ax.scatter(greedy['mean'],greedy['cvar90'],marker='x',color='#b34834',label='Greedy coverage')
            ax.set(title=f'{mode.capitalize()}, p={p}',xlabel='Population-weighted mean (min)',ylabel='Worst 10% mean (min)')
            ax.grid(alpha=.2)
    fig.suptitle('Dearborn: efficiency-equity trade-offs (labels are equity weights)')
    axes[0,0].legend(fontsize=8)
    fig.savefig(OUTPUT/'tradeoffs.png',dpi=160); fig.savefig(OUTPUT/'tradeoffs.svg'); plt.close(fig)
    fig,axes = plt.subplots(1,2,figsize=(12,4),layout='constrained')
    for ax,mode in zip(axes,('walk','drive')):
        for p in (1,2,3,5):
            rows = [r for r in stress if r['scenario']=='joint' and r['mode']==mode and r['budget']==p]
            ax.plot([r['equity'] for r in rows],[r['exact_set_percent'] for r in rows],'-o',label=f'p={p}')
        ax.set(title=mode.capitalize(),xlabel='Equity weight',ylabel='Exact site set retained (%)',ylim=(-3,103))
        ax.grid(alpha=.2); ax.legend()
    fig.suptitle('Joint demand and travel stress: reoptimized site stability (50 replicates)')
    fig.savefig(OUTPUT/'stability.png',dpi=160); plt.close(fig)
    fig,axes = plt.subplots(2,3,figsize=(15,9),layout='constrained')
    for i,mode in enumerate(('walk','drive')):
        data = datasets[mode]
        geometry = data['area']['geometry']
        polygons = geometry['coordinates'] if geometry['type']=='MultiPolygon' else [geometry['coordinates']]
        for j,eq in enumerate((0,.5,1)):
            ax = axes[i,j]
            row = next(r for r in nominal if r['mode']==mode and r['budget']==3 and r['model']=='equity' and r['equity']==eq)
            evaluation = evaluate_selection(data['matrix'],data['baseline'],data['demand'],row['selected'],eq,15)
            from optimizer import access
            times = access(data['matrix'],data['baseline'],row['selected'])
            for polygon in polygons:
                for ring in polygon:
                    ax.plot([p[0] for p in ring],[p[1] for p in ring],color='#647b86',linewidth=.7)
            maximum = max(r['cvar90'] for r in nominal if r['mode']==mode)
            dots=ax.scatter([d['lon'] for d in data['demand']],[d['lat'] for d in data['demand']],
                c=times,cmap='YlOrRd',vmin=0,vmax=max(max(data['baseline']),maximum),s=[max(12,d['population']/100) for d in data['demand']],alpha=.7)
            ax.scatter([s['lon'] for s in data['candidates']],[s['lat'] for s in data['candidates']],marker='.',color='#aaa',s=20)
            ax.scatter([s['lon'] for s in data['existing']],[s['lat'] for s in data['existing']],marker='s',color='#3268a0',s=28,label='Existing')
            sites = [data['candidates'][k] for k in row['selected']]
            ax.scatter([s['lon'] for s in sites],[s['lat'] for s in sites],marker='*',color='#10785e',s=140,edgecolors='white',label='Selected')
            for number,site in enumerate(sites,1):
                ax.annotate(str(number),(site['lon'],site['lat']),xytext=(5,5),textcoords='offset points')
            ax.set(title=f'{mode.capitalize()}, p=3, equity={eq}',xlabel='Longitude',ylabel='Latitude')
            ax.set_aspect(1/np.cos(np.radians(42.32)))
            ax.xaxis.set_major_locator(MaxNLocator(3))
            ax.yaxis.set_major_locator(MaxNLocator(4))
            fig.colorbar(dots,ax=ax,label='Modeled minutes',shrink=.65)
    axes[0,0].legend(loc='lower left',fontsize=8)
    fig.suptitle('Comparison maps: modeled access; circles represent tracts, not individual households')
    fig.savefig(OUTPUT/'comparison-maps.png',dpi=160); plt.close(fig)


def report_html(protocol, datasets, nominal, stress, sensitivities):
    esc = html.escape
    driving_average = next(r for r in nominal if r['mode']=='drive' and r['budget']==3 and r['model']=='median')
    driving_balanced = next(r for r in nominal if r['mode']=='drive' and r['budget']==3 and r['model']=='equity' and r['equity']==.5)
    driving_stability = next(r for r in stress if r['mode']=='drive' and r['budget']==3 and r['equity']==.5 and r['scenario']=='joint')
    tail_gain = 100*(driving_average['cvar90']-driving_balanced['cvar90'])/driving_average['cvar90']
    mean_cost = 100*(driving_balanced['mean']-driving_average['mean'])/driving_average['mean']
    tail_seconds = 60*(driving_average['cvar90']-driving_balanced['cvar90'])
    mean_seconds = 60*(driving_balanced['mean']-driving_average['mean'])
    unchanged_runs = round(driving_stability['exact_set_percent']*driving_stability['replicates']/100)
    walking_average = next(r for r in nominal if r['mode']=='walk' and r['budget']==3 and r['model']=='median')
    walking_balanced = next(r for r in nominal if r['mode']=='walk' and r['budget']==3 and r['model']=='equity' and r['equity']==.5)
    pieces = ['<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">',
        '<title>Dearborn FairPlace research pilot</title><style>body{max-width:980px;margin:32px auto;padding:0 24px;font:16px/1.65 system-ui;color:#203c39;background:#fafaf7}h1,h2,h3{line-height:1.25}h1{font-size:clamp(1.8rem,5vw,2.5rem);max-width:24ch}h2{margin-top:2rem;font-size:1.5rem}p{max-width:76ch}img{width:100%;height:auto;background:white;border:1px solid #ddd}table{border-collapse:collapse;font-size:14px;width:100%}td,th{padding:10px;border-bottom:1px solid #dce5df;text-align:left}thead{background:#edf3ee}.scroll{overflow:auto}.note{padding:14px 18px;background:#edf3ee;border-left:3px solid #438173;border-radius:4px}a{color:#126c63;text-underline-offset:3px}li{margin:8px 0}details{margin:16px 0;border:1px solid #dce5df;border-radius:10px;padding:14px 18px;background:#fff}summary{font-weight:650;cursor:pointer}summary:hover{color:#126c63}details[open]>summary{margin-bottom:12px}section{scroll-margin-top:20px}nav{font-size:.9rem;line-height:2}caption{text-align:left;font-weight:650;margin:10px 0}th{font-weight:650}@media(max-width:600px){body{padding:0 16px}td,th{padding:8px;font-size:13px}details{padding:12px}}</style>',
        '<nav><a href="/">FairPlace home</a> · <a href="/blog">Blog</a> · <a href="/how-it-works">How it works</a> · <a href="/our-approach">Our approach</a></nav><h1>Dearborn: food-pickup access and equity</h1><p>Exploratory Detroit-area study. Generated '+datetime.now(timezone.utc).strftime('%Y-%m-%d')+'.</p>',
        '<p><a href="#introduction">Why we did this</a> · <a href="#public-findings">What we found</a> · <a href="#conclusion">What it means</a> · <a href="#detailed-results">Explore the evidence</a></p>',
        '<section id="introduction"><h2>Why we did this study</h2><p>When a food-assistance organization can open only a few new pickup sites, where should they go? Shortening the average journey can still leave some neighborhoods far from help. FairPlace asks whether we can improve access for people facing the longest trips while keeping the overall average reasonably short.</p><p>We compared plans for 1, 2, 3, or 5 new sites in Dearborn, using population estimates, mapped roads, and a selected service list. Walking and driving were tested separately, with changed assumptions to check how reliable the choices were. Population represents potential demand, not identified households needing food.</p><p><strong>Why Dearborn?</strong> It has a clear city boundary, geographic spread, and a city-published service directory. We chose it before checking the optimization results.</p></section>',
        '<p class="note"><strong>Exploratory study:</strong> times are estimates, venues are unapproved, and the service list is incomplete and not field-verified. Results do not guarantee access to food.</p>',
        f'<section id="public-findings"><h2>What we found</h2><p>Prioritizing the longest journeys sometimes improved access with a small increase in the average trip. Benefits varied by site budget and travel mode; some settings produced no change.</p><p><strong>Three-site driving example:</strong> the balanced plan shortened the worst-served group\'s average trip by about <strong>{tail_seconds:.0f} seconds ({tail_gain:.1f}%)</strong>, from {driving_average["cvar90"]:.2f} to {driving_balanced["cvar90"]:.2f} minutes. The overall average grew by {mean_seconds:.0f} seconds ({mean_cost:.1f}%), from {driving_average["mean"]:.2f} to {driving_balanced["mean"]:.2f} minutes. These are modest modeled gains.</p><p><strong>Locations were sensitive to assumptions:</strong> the same three driving sites appeared in <strong>{unchanged_runs} of {driving_stability["replicates"]} trials</strong> when both population and travel costs changed. Different sites can perform similarly, so changes in selection do not always mean a large loss of access.</p></section>',
        f'<p><strong>Corrected three-site walking example:</strong> the balanced plan reduces the worst-served group\'s average from {walking_average["cvar90"]:.1f} to {walking_balanced["cvar90"]:.1f} minutes ({100*(walking_average["cvar90"]-walking_balanced["cvar90"])/walking_average["cvar90"]:.1f}% shorter), while the overall average changes from {walking_average["mean"]:.1f} to {walking_balanced["mean"]:.1f} minutes. These estimates retain every resident after the routing correction.</p>',
        '<details><summary>Terms used in this report</summary><ul><li><strong>Average:</strong> estimated travel time across residents, weighted by population.</li><li><strong>Worst-served 10% (CVaR90):</strong> the average of the longest journeys affecting 10% of represented residents. It measures travel burden, not hunger.</li><li><strong>P90:</strong> the travel time that 90% of represented residents are at or below.</li><li><strong>Coverage:</strong> the share with a modeled trip of 15 minutes or less.</li><li><strong>Equity weight (lambda):</strong> 0 prioritizes the overall average; 1 prioritizes the longest journeys; 0.5 balances both.</li><li><strong>Stress tests:</strong> what-if checks with changed inputs, not predictions.</li><li><strong>Site stability:</strong> how often the same locations are chosen.</li><li><strong>Regret:</strong> extra travel-time score from keeping the original sites rather than choosing again for changed inputs. Smaller is better.</li></ul></details>',
        '<details id="technical-methods"><summary>Technical study design and assumptions</summary><p>Budgets 1, 2, 3, 5; equity weights 0, 0.25, 0.5, 0.75, 1; walking and driving separately; coverage within 15 minutes. The objective is (1-lambda) mean + lambda CVaR90. Existing services remain open. P-median and greedy coverage use identical inputs. Optimization is exhaustive over the retained candidates.</p>',
        '<p>Each of demand-only, travel-only, and joint stress uses 50 seeded replicates per travel mode. Demand multipliers are uniform 0.8-1.2 and renormalized to preserve population. Travel uses a shared neighborhood multiplier 0.8-1.2 and destination multiplier 0.9-1.1, applied to both new and existing destinations. Unreachable penalties remain 240 minutes. These ranges are assumptions, not confidence intervals. Frozen nominal decisions are evaluated on the same perturbed inputs as their reoptimized comparator; regret is their objective difference.</p>',
        '<p>Inventory sensitivity removes uncertain listings, keeping only the operator-documented Good Shepherd pantry; this is not a verified inventory. Vehicle sensitivity doubles selection weights for tracts with at least 15% no-vehicle households, then evaluates access using original population weights. It does not assign individuals a travel mode.</p></details><section id="detailed-results"><details><summary>Full budget comparisons and baseline data</summary><p>Balanced plans use an equity weight of 0.5. Reductions and increases below compare with average-focused plans using the same site budget. Stability refers to joint population and travel stress tests.</p>']
    for mode,data in datasets.items():
        pieces.append(f'<h3>{"Walking" if mode=="walk" else "Driving"}</h3><p>{len(data["demand"])} tract points represent {sum(d["population"] for d in data["demand"]):,.0f} residents; {len(data["existing"])} existing services and {len(data["candidates"])} candidates. Before adding sites, the average is {metrics(data["baseline"],data["demand"],15)["mean"]:.2f} minutes. Whole-tract populations approximate the city total.</p>')
        unreachable = [d for d,row,b in zip(data['demand'],data['matrix'],data['baseline']) if min(row+[b])>=240]
        if unreachable:
            mass = sum(d['population'] for d in unreachable)
            pieces.append(f'<p>One point represents {mass:,.0f} residents ({100*mass/sum(d["population"] for d in data["demand"]):.2f}%) with no modeled route to any site. All plans retain its 240-minute penalty. The separate routing check excludes this population and cannot establish its access.</p>')
        pieces.append('<ul>')
        for p in protocol['budgets']:
            mean = next(r for r in nominal if r['mode']==mode and r['budget']==p and r['model']=='median')
            equity = next(r for r in nominal if r['mode']==mode and r['budget']==p and r['model']=='equity' and r['equity']==.5)
            improvement = 100*(mean['cvar90']-equity['cvar90'])/mean['cvar90']
            cost = 100*(equity['mean']-mean['mean'])/mean['mean']
            stability = next(r for r in stress if r['mode']==mode and r['budget']==p and r['equity']==.5 and r['scenario']=='joint')
            pieces.append(f'<li><strong>{p} new sites:</strong> longest journeys decrease {improvement:.1f}%; average increases {cost:.1f}%. Same sites in {stability["exact_set_percent"]:.0f}% of tests. Regret: median {stability["regret_minutes_median"]:.3f} minutes; 95th percentile {stability["regret_minutes_p95"]:.3f}.</li>')
        pieces.append('</ul>')
    pieces.extend(['</details><h2>Charts and maps</h2><details><summary>How priorities change travel times</summary><p>Left means a shorter overall average; down means shorter journeys for the worst-served 10%. Each panel keeps travel mode and site budget fixed. Overlapping points have the same outcomes. Points follow equity-weight order; the best balance depends on community priorities. These are tested settings, not the complete Pareto frontier. CSV frontier flags compare reported models only.</p><img src="tradeoffs.png" alt="Mean versus worst-tail travel time for all budgets and modes"></details>',
        '<details><summary>How often the same sites were selected</summary><p>Higher percentages mean more stable choices. Different sites can offer similar access, so also check regret in the detailed comparisons. Reported 5th/95th percentiles describe the stress scenarios, not confidence intervals.</p><img src="stability.png" alt="Site set stability under joint stress"></details>',
        '<details><summary>Compare three-site plans on a map</summary><p>Columns prioritize the average, balance both goals, or prioritize the longest trips. Numbers follow selected-site order in the downloads. Grey points are candidates; blue squares are existing services. Colors share a scale within each travel mode.</p><img src="comparison-maps.png" alt="Dearborn maps comparing three objectives in both modes"></details>',
        '<section id="results-at-a-glance"><h2>Results at a glance</h2><p>These balanced plans give equal weight to the overall average and the longest journeys. Times are modeled minutes.</p>'])
    for mode,label in [('drive','Driving'),('walk','Walking')]:
        pieces.append(f'<h3>{label}</h3>')
        if mode=='walk':
            data=datasets[mode]
            missing=sum(d['population'] for d,row,b in zip(data['demand'],data['matrix'],data['baseline']) if min(row+[b])>=240)
            if missing:
                pieces.append(f'<p class="note">Walking scores include a 240-minute penalty for missing routes affecting {missing:,.0f} represented residents. They are not actual journey times.</p>')
            elif data['study'].get('routing_revision'):
                pieces.append('<p class="note">The golf-cart-path routing error is corrected. All 25 demand points now have a modeled route to at least one site; all 107,423 represented residents remain included. Road connections are still approximate.</p>')
        pieces.append('<div class="scroll"><table><thead><tr><th scope="col">New sites</th><th scope="col">Average trip</th><th scope="col">Worst-served 10%</th><th scope="col">Shorter longest trips</th></tr></thead><tbody>')
        for p in protocol['budgets']:
            row = next(r for r in nominal if r['mode']==mode and r['budget']==p and r['model']=='equity' and r['equity']==.5)
            baseline = next(r for r in nominal if r['mode']==mode and r['budget']==p and r['model']=='median')
            gain = 100*(baseline['cvar90']-row['cvar90'])/baseline['cvar90']
            change = f'{gain:.1f}%' if abs(gain)>=.05 else 'No change'
            pieces.append(f'<tr><th scope="row">{p}</th><td>{row["mean"]:.1f} min</td><td>{row["cvar90"]:.1f} min</td><td>{change}</td></tr>')
        pieces.append('</tbody></table></div>')
    pieces.append('<p>“Worst-served 10%” averages the longest journeys. The reduction compares with an average-focused plan using the same number of sites.</p><p><a href="nominal.csv">All 56 comparisons and selected venues (CSV)</a></p></section><h2>Checking the assumptions</h2><p>We changed the service list, gave extra weight to neighborhoods with low vehicle access, and investigated the walking routes. These checks show how much the inputs matter.</p><details><summary>What if uncertain services are unavailable?</summary><p>Original plans assume all listed services are available together, despite differing schedules. This check keeps only Good Shepherd and reselects sites with balanced priorities. It tests a possible shortage; it does not verify which services operate.</p><ul>')
    for r in sensitivities:
        if r['scenario']=='conservative_inventory' and r['equity']==.5:
            pieces.append(f'<li>{"Walking" if r["mode"]=="walk" else "Driving"}, {r["budget"]} sites: {"same locations" if r["same_as_nominal"] else "locations changed"}; average {r["mean"]:.2f} min, worst-served 10% {r["cvar90"]:.2f} min.</li>')
    pieces.append('</ul></details><details><summary>Walking route check and correction</summary>')
    if datasets['walk']['study'].get('routing_revision'):
        pieces.append('<p>The original calculation attached one tract point, representing 3,046 residents, to an isolated golf-cart path. That produced a 240-minute penalty. Excluding cart paths without explicit pedestrian access connects the point to a residential road about 78 m away. All residents remain in the rerun; no tract exclusion is needed.</p><p>The original snapshot and results are archived. The corrected walking matrices and all experiments were regenerated from the same frozen road data and study locations. The short road connector still assumes straight-line walking access; entrances, fences, and other barriers need local confirmation.</p><p><a href="walking-routing-correction.json">Download the routing audit</a></p>')
    else:
        pieces.append('<p>This check removes points with no modeled route to any site. It changes the population studied; it cannot replace the full-city result or establish access for excluded residents.</p>')
    pieces.append('<ul>')
    for r in sensitivities:
        if r['scenario']=='reachable_tracts_only' and r['equity']==.5:
            pieces.append(f'<li>{r["budget"]} walking sites: {r["excluded_population"]:,.0f} residents excluded; average {r["mean"]:.2f} min, worst-served 10% {r["cvar90"]:.2f} min; {"same locations" if r["same_as_nominal"] else "locations changed"}.</li>')
    pieces.append('</ul></details><p><a href="sensitivities.csv">Download service, routing, and vehicle-access checks (CSV)</a></p><details><summary>Existing services and excluded listings</summary><p>The main analysis uses five services located from city/operator sources. Original snapshots retain OSM listings for audit, but a food-bank map tag alone does not establish public grocery pickup.</p>')
    for mode,data in datasets.items():
        if mode!='walk': continue
        pieces.append('<ul>')
        for site in data['existing']:
            pieces.append('<li>'+esc(site['name'])+' — '+esc(site.get('schedule_note',site.get('baseline_note','OSM listing; needs verification')))+' <a href="'+esc(site.get('source_url',site.get('url','')),quote=True)+'">Source</a></li>')
        pieces.append('</ul><p>Unmatched addresses: '+esc(', '.join(data['study']['unresolved_inventory_ids']) or 'none')+'. Outside the boundary allowance: '+esc(', '.join(data['study']['outside_inventory_ids']) or 'none')+'.</p>')
        pieces.append('<p>Excluded OSM listings: '+esc('; '.join(s['name'] for s in data['excluded_unconfirmed_services']) or 'none')+'. Public grocery pickup was not established by the reviewed sources.</p>')
    pieces.append('</details><details><summary>Full limitations and exclusions</summary><ul>')
    for note in protocol['limitations']+protocol['context_exclusions']:
        pieces.append('<li>'+esc(note)+'</li>')
    pieces.append('<li>Modeled gains do not prove eligibility, sufficient food, or actual access. No statistical significance or robustness guarantee is claimed.</li></ul></details></section>')
    pieces.append('<section id="conclusion"><h2>Conclusion: what this means</h2><p>FairPlace can help communities compare a shortlist of locations. This pilot found gains for the longest journeys, but the best sites depended on the assumptions. The walking graph error is corrected; approximate road connections and incomplete service information still need local checks. The findings do not establish a final list to open or show that results apply elsewhere.</p><p><strong>Next step:</strong> review promising venues with residents and providers. Confirm current services, eligibility, schedules, walk-up access, venue permission, space, capacity, and transport options. Check actual entrances and barriers, update the inputs, and compare the plans again.</p></section>')
    pieces.append('<details id="proposal-alignment"><summary>How this study differs from the proposal</summary><ul><li><strong>Location:</strong> the proposed Washtenaw County pilot became Dearborn following the request for a Detroit-area study. Dearborn was selected before inspecting outcomes. These findings do not constitute a Washtenaw County evaluation.</li><li><strong>Solver:</strong> exact enumeration replaces OR-Tools for the bounded 16-candidate pilot. At most 4,368 combinations are checked for five sites. Optimality applies only to that subset; geographic filtering can omit better sites. Larger studies need a scalable solver and candidate-selection checks.</li><li><strong>Demand:</strong> ACS population and vehicle access are used. USDA food-access indicators remain unimplemented. Results describe geographic travel burden, not measured food insecurity. Extra low-vehicle weighting is tested separately.</li><li><strong>Interface:</strong> the requested guided website replaces the proposed React dashboard. Flask APIs and the MapLibre background remain; HTML/JavaScript and Leaflet handle the interaction and overlays.</li><li><strong>Capacity:</strong> omitted because credible inputs are unavailable; the proposal made capacity conditional on such data. Permission and feasibility remain unverified.</li><li><strong>Uncertainty:</strong> seeded stress tests evaluate recommendations under assumed changes. They are not confidence intervals, robust optimization, or guarantees.</li></ul><p><a href="study-amendments.json">Download scope and method notes</a></p></details>')
    pieces.append('<h2>Downloads</h2><p><a href="nominal.csv">All comparisons</a> · <a href="robustness.csv">Stress-test summaries</a> · <a href="selection-frequency.csv">Site selection frequencies</a> · <a href="sensitivities.csv">Assumption checks</a> · <a href="results.json">Full results (JSON)</a></p><details><summary>How to reproduce the study</summary><p>Frozen inputs, source/code hashes, and the fixed seed are in <code>data/studies/dearborn</code>. Install <code>requirements-study.txt</code>, then run <code>python scripts/run_dearborn_study.py</code> offline. Initial data acquisition is a separate explicit step; refreshing public data can change results.</p></details><details><summary>Study sources</summary><ul>')
    for source in protocol['sources']:
        pieces.append('<li><a href="'+esc(source['url'],quote=True)+'">'+esc(source['title'])+'</a>: '+esc(source['note'])+'</li>')
    pieces.append('</ul></details></html>')
    (OUTPUT/'report.html').write_text('\n'.join(pieces),encoding='utf-8')


def main():
    OUTPUT.mkdir(parents=True,exist_ok=True)
    for name in ('study-amendments.json','walking-routing-correction.json'):
        if (DIRECTORY/name).exists():
            (OUTPUT/name).write_bytes((DIRECTORY/name).read_bytes())
    started = time.perf_counter()
    protocol = json.loads((DIRECTORY/'protocol.json').read_text(encoding='utf-8'))
    datasets,nominal,stress,frequencies,sensitivities = {},[],[],[],[]
    hashes = {}
    for mode in protocol['modes']:
        path = DIRECTORY/(mode+'-snapshot.json')
        data = screened_dataset(json.loads(path.read_text(encoding='utf-8')))
        if data['study']['protocol_sha256']!=hashlib.sha256((DIRECTORY/'protocol.json').read_bytes()).hexdigest():
            raise ValueError('Protocol changed since inputs were frozen; explicitly refresh or restore the protocol')
        hashes[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
        datasets[mode] = data
        rows,selections = nominal_runs(data,protocol,mode)
        nominal.extend(rows)
        uncertainty,counts = robustness(data,protocol,mode,selections)
        stress.extend(uncertainty); frequencies.extend(counts)
        sensitivities.extend(additional_scenarios(data,protocol,mode,selections))
    charts(datasets,nominal,stress)
    csv_write('nominal.csv',nominal); csv_write('robustness.csv',stress)
    csv_write('selection-frequency.csv',frequencies); csv_write('sensitivities.csv',sensitivities)
    report_html(protocol,datasets,nominal,stress,sensitivities)
    output = {'generated_at':datetime.now(timezone.utc).isoformat(),'seed':protocol['seed'],
              'elapsed_seconds':time.perf_counter()-started,'snapshot_sha256':hashes,
              'analysis_inventory_policy':'Source-documented study services only; unconfirmed OSM services excluded. Raw snapshots preserved.',
              'baseline_by_mode':{mode:metrics(data['baseline'],data['demand'],protocol['threshold_minutes']) for mode,data in datasets.items()},
              'study_revisions':{mode:data['study'].get('routing_revision','original') for mode,data in datasets.items()},
              'analysis_code_sha256':{name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in ('study.py','optimizer.py','scripts/run_dearborn_study.py')},
              'nominal':nominal,'robustness':stress,'sensitivities':sensitivities,'selection_frequencies':frequencies}
    (OUTPUT/'results.json').write_text(json.dumps(output,indent=2),encoding='utf-8')
    print(f'COMPLETE: {len(nominal)} nominal comparisons, {len(stress)} stress summaries, {len(sensitivities)} sensitivity comparisons; {output["elapsed_seconds"]:.1f}s',flush=True)


if __name__=='__main__': main()
