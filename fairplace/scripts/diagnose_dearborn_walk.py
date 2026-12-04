"""Audit the frozen study's disconnected walking demand using cached OSM only."""
from collections import Counter
import json
import gzip
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from providers import build_graph, haversine, shortest_paths
from road_cache import TileCache, area_tiles, merge_elements


def cached_elements(area, mode):
    archive=ROOT/'data/studies/dearborn'/(mode+'-road-elements.json.gz')
    if archive.exists():
        return json.loads(gzip.decompress(archive.read_bytes()))
    s,w,n,e=area['bbox']
    tiles=area_tiles([s-.018,w-.024,n+.018,e+.024])
    cache=TileCache(ROOT/'data/cache/road-tiles',area['road_endpoint'],mode=mode)
    merged={}
    for tile in tiles:
        body,_=cache.get(tile,allow_network=False)
        merge_elements(merged,body['elements'])
    elements=sorted(merged.values(),key=lambda row:(row['type'],row['id']))
    archive.write_bytes(gzip.compress(json.dumps(elements,separators=(',',':')).encode(),mtime=0))
    return elements


def main():
    directory=ROOT/'data/studies/dearborn'
    data=json.loads((directory/'walk-snapshot.json').read_text(encoding='utf-8'))
    elements=cached_elements(data['area'],'walk')
    graph,coords=build_graph(elements,'walk')
    weak={n:set() for n in graph}
    for u,edges in graph.items():
        for v,_ in edges:
            weak[u].add(v);weak[v].add(u)
    components={};sizes=[]
    for start in graph:
        if start in components:continue
        label=len(sizes);todo=[start];components[start]=label;count=0
        while todo:
            u=todo.pop();count+=1
            for v in weak[u]:
                if v not in components:components[v]=label;todo.append(v)
        sizes.append(count)
    largest=max(range(len(sizes)),key=sizes.__getitem__)
    issues=[]
    for i,point in enumerate(data['demand']):
        if min(data['matrix'][i]+[data['baseline'][i]])<240:continue
        nearest=sorted(coords,key=lambda node:haversine(point['lat'],point['lon'],*coords[node]))
        node=nearest[0]
        connected=next(n for n in nearest if components[n]==largest)
        ways=[{'id':way['id'],'tags':way.get('tags',{}),'nodes':way['nodes']}
              for way in elements if way['type']=='way' and node in way.get('nodes',[])]
        issue={'demand':point,'nearest_node':node,'nearest_coordinates':coords[node],
               'offset_m':1000*haversine(point['lat'],point['lon'],*coords[node]),
               'component_nodes':sizes[components[node]],'reachable_nodes':len(shortest_paths(graph,node)),
               'incident_ways':ways,'nearest_main_component_node':connected,
               'main_coordinates':coords[connected],
               'main_offset_m':1000*haversine(point['lat'],point['lon'],*coords[connected])}
        issues.append(issue)
    report={'graph_nodes':len(graph),'component_count':len(sizes),'largest_component_nodes':sizes[largest],'issues':issues}
    filename='walking-routing-diagnosis-current.json' if data['study'].get('routing_revision') else 'walking-routing-diagnosis.json'
    (directory/filename).write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report,indent=2))


if __name__=='__main__':main()
