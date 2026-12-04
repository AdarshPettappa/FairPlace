"""Generate publication figures, tables, and a credential-free evidence summary."""
import hashlib
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT.parent/'output/FairPlace_LaTeX'
sys.path[:0]=[str(ROOT),str(ROOT/'.study-deps')]
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.ticker import MaxNLocator
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch


def main():
    for name in ('figures','tables','evidence'):(OUT/name).mkdir(parents=True,exist_ok=True)
    study=ROOT/'data/studies/dearborn'
    r=json.loads((study/'results/results.json').read_text())
    plt.rcParams.update({'font.size':8,'axes.titlesize':9,'axes.labelsize':8,'legend.fontsize':7,
                         'axes.spines.top':False,'axes.spines.right':False,'savefig.dpi':300})
    fig,axes=plt.subplots(1,2,figsize=(7,2.65),layout='constrained')
    for ax,mode in zip(axes,('walk','drive')):
        rows=[x for x in r['nominal'] if x['mode']==mode and x['budget']==3 and x['model']=='equity']
        ax.plot([x['mean'] for x in rows],[x['cvar90'] for x in rows],'-o',color='#126b66',ms=4)
        grouped={}
        for x in rows:grouped.setdefault((round(x['mean'],6),round(x['cvar90'],6)),[]).append(str(x['equity']))
        for (a,b),labels in grouped.items():ax.annotate(', '.join(labels),(a,b),xytext=(4,7),textcoords='offset points',fontsize=7)
        ax.set(title=mode.capitalize()+', three new sites',xlabel='Population-weighted mean (min)',ylabel='Worst 10% mean (min)')
        ax.margins(x=.27,y=.2);ax.grid(alpha=.2)
    fig.savefig(OUT/'figures/tradeoffs.png');plt.close(fig)
    fig,axes=plt.subplots(1,2,figsize=(7,2.5),layout='constrained')
    for ax,mode in zip(axes,('walk','drive')):
        for budget in (1,2,3,5):
            rows=[x for x in r['robustness'] if x['mode']==mode and x['budget']==budget and x['scenario']=='joint']
            ax.plot([x['equity'] for x in rows],[x['exact_set_percent'] for x in rows],'-o',ms=3,label=f'p={budget}')
        ax.set(title=mode.capitalize(),xlabel='Equity weight',ylabel='Exact site set retained (%)',ylim=(-3,103))
        ax.grid(alpha=.2);ax.legend(ncol=2)
    fig.savefig(OUT/'figures/stability.png');plt.close(fig)
    from study import screened_dataset
    from optimizer import access
    data=screened_dataset(json.loads((study/'walk-snapshot.json').read_text()))
    fig,axes=plt.subplots(1,2,figsize=(7,2.85),layout='constrained')
    poly=data['area']['geometry'];polygons=poly['coordinates'] if poly['type']=='MultiPolygon' else [poly['coordinates']]
    for ax,eq in zip(axes,(0,.5)):
        row=next(x for x in r['nominal'] if x['mode']=='walk' and x['budget']==3 and x['model']=='equity' and x['equity']==eq)
        for polygon in polygons:
            for ring in polygon:ax.plot([p[0] for p in ring],[p[1] for p in ring],color='#74818b',lw=.6)
        times=access(data['matrix'],data['baseline'],row['selected'])
        dots=ax.scatter([d['lon'] for d in data['demand']],[d['lat'] for d in data['demand']],c=times,
                        cmap='YlOrRd',vmin=0,vmax=60,s=[d['population']/150 for d in data['demand']],alpha=.8)
        ax.scatter([s['lon'] for s in data['existing']],[s['lat'] for s in data['existing']],marker='s',s=16,color='#3268a0',label='Existing')
        sites=[data['candidates'][j] for j in row['selected']]
        ax.scatter([s['lon'] for s in sites],[s['lat'] for s in sites],marker='*',s=65,color='#116a55',edgecolors='white',lw=.4,label='Selected')
        ax.set(title='Average-focused' if eq==0 else 'Balanced mean / tail',xlabel='Longitude',ylabel='Latitude')
        ax.set_aspect(1/.739);ax.xaxis.set_major_locator(MaxNLocator(3));ax.yaxis.set_major_locator(MaxNLocator(4))
    axes[0].legend(loc='lower left');fig.colorbar(dots,ax=axes,label='Modeled walking minutes',shrink=.8)
    fig.savefig(OUT/'figures/walking-map.png');plt.close(fig)
    fig,ax=plt.subplots(figsize=(3.3,2.8));ax.set(xlim=(0,10),ylim=(0,10));ax.axis('off')
    boxes=[(1,8.2,8,1.2,'Guided website / map / exports'),(1,6.1,8,1.2,'Flask validation + signed area state'),
           (1,4,8,1.2,'One analysis worker / persistent SQLite'),(0,1.6,4.5,1.5,'Population + inventory\nOSM graph / routing'),(5.5,1.6,4.5,1.5,'Exact models + metrics\nComparisons / provenance')]
    for x,y,w,h,label in boxes:
        ax.add_patch(FancyBboxPatch((x,y),w,h,boxstyle='round,pad=0.1',facecolor='#edf3f1',edgecolor='#367b70',lw=.8))
        ax.text(x+w/2,y+h/2,label,ha='center',va='center',fontsize=8)
    for a,b in [((5,8.1),(5,7.4)),((5,6),(5,5.3)),((3,3.9),(2.3,3.2)),((7,3.9),(7.7,3.2)),((4.5,2.3),(5.5,2.3))]:
        ax.add_patch(FancyArrowPatch(a,b,arrowstyle='-|>',mutation_scale=10,color='#53696a'))
    ax.text(5,.5,'Bounded disk caches reuse downloads and matrices',ha='center',fontsize=7)
    fig.savefig(OUT/'figures/architecture.png',bbox_inches='tight');plt.close(fig)
    lines=[]
    for mode in ('walk','drive'):
        for p in (1,2,3,5):
            a=next(x for x in r['nominal'] if x['mode']==mode and x['budget']==p and x['model']=='median')
            b=next(x for x in r['nominal'] if x['mode']==mode and x['budget']==p and x['model']=='equity' and x['equity']==.5)
            lines.append(f"{mode.capitalize()} & {p} & {a['mean']:.2f} & {b['mean']:.2f} & {a['cvar90']:.2f} & {b['cvar90']:.2f} & {a['coverage']:.1f} & {b['coverage']:.1f} \\\\")
    header=r'''\begin{tabular}{@{}lr r r r r r r@{}}\toprule
 & & \multicolumn{2}{c}{Mean} & \multicolumn{2}{c}{Worst 10\% mean} & \multicolumn{2}{c}{Coverage}\\
Mode & New sites & A & B & A & B & A & B\\\midrule
'''
    (OUT/'tables/access.tex').write_text(header+'\n'.join(lines)+'\n'+r'\bottomrule\end{tabular}'+'\n')
    lines=[]
    for mode in ('walk','drive'):
        for scenario in ('demand','travel','joint'):
            x=next(x for x in r['robustness'] if x['mode']==mode and x['budget']==3 and x['equity']==.5 and x['scenario']==scenario)
            lines.append(f"{mode.capitalize()} & {scenario.capitalize()} & {x['exact_set_percent']:.0f} & {x['mean_jaccard']:.3f} & {x['regret_minutes_median']:.3f} & {x['regret_minutes_p95']:.3f} \\\\")
    header=r'''\begin{tabular}{@{}llrrrr@{}}\toprule
Mode & Perturbation & Exact set (\%) & Mean Jaccard & Median regret & 95th-percentile regret\\\midrule
'''
    (OUT/'tables/stress.tex').write_text(header+'\n'.join(lines)+'\n'+r'\bottomrule\end{tabular}'+'\n')
    # Curated evidence only: no .env, credentials, user directories, or runtime DB.
    audit=json.loads((ROOT/'data/diagnostics/feature-audit.json').read_text())
    evidence={'study_generated_at':r['generated_at'],'snapshot_sha256':r['snapshot_sha256'],
              'nominal':r['nominal'],'robustness':r['robustness'],'sensitivities':r['sensitivities'],
              'baseline':r['baseline_by_mode'],'python_tests':audit['python']['tests_run'],
              'python_categories':audit['python']['categories'],'component_tests':len(audit['components']['tests']),
              'historical_live_runs':[{'mode':x['mode'],'label':x['label'],'started_at':x['run_started_at'],'passed':x['passed']} for x in audit['live_system']],
              'note':'Historic provider and live-system measurements are not claimed to have been repeated for this paper.'}
    (OUT/'evidence/measurements.json').write_text(json.dumps(evidence,indent=2),encoding='utf-8')
    for name in ('protocol.json','study-amendments.json','walking-routing-diagnosis.json','walking-routing-correction.json'):
        (OUT/'evidence'/name).write_bytes((study/name).read_bytes())
    for name in ('nominal.csv','robustness.csv','sensitivities.csv','selection-frequency.csv'):
        (OUT/'evidence'/name).write_bytes((study/'results'/name).read_bytes())
    lognames=['road-services.json','road-services-vk.json','road-services-vk-system-trust-progression.json',
              'alternative-road-providers.json','road-concurrency.json','road-concurrency-five-workers.json',
              'road-timeouts-30-seconds.json','dresel-concurrency.json','dresel-concurrency-3-workers.json',
              'dresel-larger-tiles-4-workers-4-3.json','dresel-12-to-16-sections-4-workers.json','prepared-analysis-timing.json']
    for name in lognames:(OUT/'evidence'/name).write_bytes((ROOT/'data/diagnostics'/name).read_bytes())
    print('Paper figures, generated tables, and credential-free measurements prepared in',OUT)


if __name__=='__main__':main()
