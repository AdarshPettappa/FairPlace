"""Reroute frozen study points on the corrected graph without new downloads.

Archive the original snapshot/results first. Preserve point identities, population,
candidate subset, inventory, and the acquired OSM elements for a controlled fix.
"""
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import shutil
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from providers import build_graph, haversine, shortest_paths
from diagnose_dearborn_walk import cached_elements


def main():
    directory=ROOT/'data/studies/dearborn'
    destination=directory/'walk-snapshot.json'
    data=json.loads(destination.read_text(encoding='utf-8'))
    if data['study'].get('routing_revision')=='exclude-unconfirmed-golf-cart-paths':
        print('Corrected snapshot already exists; original archive preserved.')
        return
    archive=directory/'revisions/before-walking-correction'
    if archive.exists():
        raise ValueError('Archive already exists; refusing to overwrite the original study')
    archive.mkdir(parents=True)
    for name in ('walk-snapshot.json','drive-snapshot.json','protocol.json','walking-routing-diagnosis.json'):
        shutil.copy2(directory/name,archive/name)
    shutil.copytree(directory/'results',archive/'results')
    elements=cached_elements(data['area'],'walk')
    graph,coords=build_graph(elements,'walk')
    reverse={n:[] for n in graph}
    for u,edges in graph.items():
        for v,cost in edges:reverse[v].append((u,cost))
    def snap(point):
        node=min(coords,key=lambda k:(coords[k][0]-point['lat'])**2+((coords[k][1]-point['lon'])*math.cos(math.radians(point['lat'])))**2)
        offset=haversine(point['lat'],point['lon'],*coords[node])
        if offset>2:raise ValueError('Point exceeds original 2 km snapping limit')
        return node,offset/4.8*60
    demand_snaps=[snap(d) for d in data['demand']]
    old_matrix=data['matrix'];old_baseline=data['baseline']
    matrix=[[] for _ in data['demand']];existing_matrix=[[] for _ in data['demand']]
    snaps=[]
    for j,site in enumerate(data['candidates']+data['existing']):
        node,offset=snap(site)
        distances=shortest_paths(reverse,node)
        for i,(dnode,doffset) in enumerate(demand_snaps):
            value=min(240,distances.get(dnode,240)+offset+doffset)
            if j<len(data['candidates']):matrix[i].append(value)
            else:
                county=site.get('eligible_county_prefix')
                existing_matrix[i].append(240 if county and not data['demand'][i]['id'].startswith(county) else value)
    for point,(node,offset) in zip(data['demand'],demand_snaps):
        snaps.append({'demand_id':point['id'],'node':node,'coordinates':coords[node],
                      'connector_m':offset*4.8/60*1000})
    baseline=[min(row) for row in existing_matrix]
    before=[d['id'] for i,d in enumerate(data['demand']) if min(old_matrix[i]+[old_baseline[i]])>=240]
    after=[d['id'] for i,d in enumerate(data['demand']) if min(matrix[i]+[baseline[i]])>=240]
    data.update(matrix=matrix,existing_matrix=existing_matrix,baseline=baseline)
    data['warnings']=[w for w in data['warnings'] if not w.startswith('Unreachable routes and routes of 240+')]
    if any(t>=240 for row in matrix+existing_matrix for t in row):
        data['warnings'].append('Some individual routes remain unreachable or at least 240 minutes and retain the optimization penalty.')
    data['warnings'].append('Golf cart paths are excluded from walking unless explicit foot access is mapped. Straight-line road connectors remain approximations; entrances and barriers are not field verified.')
    data['study'].update(routing_revision='exclude-unconfirmed-golf-cart-paths',
                         routing_revised_at=datetime.now(timezone.utc).isoformat(),
                         previous_snapshot_sha256=hashlib.sha256(destination.read_bytes()).hexdigest(),
                         road_elements_sha256=hashlib.sha256((directory/'walk-road-elements.json.gz').read_bytes()).hexdigest())
    data['code_sha256']['providers.py']=hashlib.sha256((ROOT/'providers.py').read_bytes()).hexdigest()
    correction={'revision':data['study']['routing_revision'],'revised_at':data['study']['routing_revised_at'],
                'original_archive':'revisions/before-walking-correction',
                'policy':'Exclude golf=cartpath from walking unless foot=yes/designated/permissive. Keep normal access restrictions.',
                'source_url':'https://wiki.openstreetmap.org/wiki/Tag:golf%3Dcartpath',
                'unreachable_demand_before':before,'unreachable_demand_after':after,
                'population_retained':sum(d['population'] for d in data['demand']),
                'demand_snaps':snaps,'road_elements_sha256':data['study']['road_elements_sha256'],
                'limitations':'Road connectors are straight-line approximations at walking speed; physical access, barriers, and actual entrances remain unverified.'}
    (directory/'walking-routing-correction.json').write_text(json.dumps(correction,indent=2),encoding='utf-8')
    destination.write_text(json.dumps(data,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in correction.items() if k!='demand_snaps'},indent=2))


if __name__=='__main__':main()
