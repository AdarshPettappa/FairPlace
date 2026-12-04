"""Build FairPlace's local vector-map styles and vendor pinned browser libraries."""
import json
from pathlib import Path
import ssl
import urllib.request
import truststore

ROOT=Path(__file__).resolve().parents[1]/'static'
CONTEXT=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)


def download(url):
    request=urllib.request.Request(url,headers={'User-Agent':'FairPlaceResearch/0.1 (local educational map)'})
    with urllib.request.urlopen(request,context=CONTEXT,timeout=30) as response:
        return response.read(5000000)


def main():
    directory=ROOT/'maps';directory.mkdir(exist_ok=True)
    for name,upstream in [('light','liberty'),('dark','dark')]:
        style=json.loads(download('https://tiles.openfreemap.org/styles/'+upstream))
        dark=name=='dark'
        palette={'land':'#20272e' if dark else '#f4f3ee', 'water':'#152e45' if dark else '#add5ed',
                 'park':'#293e32' if dark else '#d9e7cb','road':'#535c67' if dark else '#ffffff',
                 'major':'#9c8555' if dark else '#f4d28a','edge':'#303944' if dark else '#e3dfd5',
                 'label':'#c4ced6' if dark else '#52646d','halo':'#20272e' if dark else '#fbfaf6'}
        style.update(name='FairPlace '+name,metadata={'fairplace:source':'https://tiles.openfreemap.org/styles/'+upstream,
                     'fairplace:design':'Custom colors and label density; derived from OpenFreeMap styles. See licenses.txt.'})
        for source in style['sources'].values():
            if source.get('type')=='vector':
                source['attribution']='<a href="https://openfreemap.org/">OpenFreeMap</a> · © <a href="https://openmaptiles.org/">OpenMapTiles</a> · © <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
        for layer in style['layers']:
            identity=layer['id'];paint=layer.setdefault('paint',{})
            if layer['type']=='background':paint['background-color']=palette['land']
            elif layer['type']=='fill':
                paint.pop('fill-pattern',None)
                if identity=='water':paint['fill-color']=palette['water']
                elif any(key in identity for key in ('park','wood','grass','cemetery')):paint['fill-color']=palette['park']
                elif 'building' in identity:paint['fill-color']='#29323a' if dark else '#e5e5df'
                elif 'residential' in identity:paint['fill-color']=palette['land']
                elif 'hospital' in identity:paint['fill-color']='#3b3037' if dark else '#f3e0dd'
                elif 'school' in identity:paint['fill-color']='#39392d' if dark else '#eee7ca'
            elif layer['type']=='line' and any(key in identity for key in ('road','highway','bridge','tunnel')):
                if 'rail' not in identity and 'path' not in identity:
                    paint['line-color']=palette['edge'] if 'casing' in identity else palette['major'] if any(k in identity for k in ('motorway','trunk')) else palette['road']
            elif layer['type']=='symbol':
                if 'text-color' in paint:paint['text-color']=palette['label']
                if 'text-halo-color' in paint:paint['text-halo-color']=palette['halo']
                if identity.startswith('poi') or identity in ('airport','road_one_way_arrow','road_one_way_arrow_opposite','road_oneway','road_oneway_opposite'):
                    layer.setdefault('layout',{})['visibility']='none'
            if layer['type']=='fill-extrusion':layer.setdefault('layout',{})['visibility']='none'
        (directory/(name+'.json')).write_text(json.dumps(style,separators=(',',':')),encoding='utf-8')
    notices=[]
    for style in ('liberty','dark'):
        license_text=download(f'https://raw.githubusercontent.com/hyperknot/openfreemap-styles/main/styles/{style}/LICENSE.md').decode()
        notices.append(style.upper()+' STYLE\n'+license_text)
    (directory/'licenses.txt').write_text('\n\n'.join(notices),encoding='utf-8')
    vendor=ROOT/'vendor';vendor.mkdir(exist_ok=True)
    assets={
      'maplibre-gl-4.7.1.js':'https://unpkg.com/maplibre-gl@4.7.1/dist/maplibre-gl.js',
      'maplibre-gl-4.7.1.css':'https://unpkg.com/maplibre-gl@4.7.1/dist/maplibre-gl.css',
      'leaflet-maplibre-gl-0.0.22.js':'https://unpkg.com/@maplibre/maplibre-gl-leaflet@0.0.22/leaflet-maplibre-gl.js',
      'maplibre-LICENSE.txt':'https://unpkg.com/maplibre-gl@4.7.1/LICENSE.txt',
      'leaflet-maplibre-LICENSE.txt':'https://unpkg.com/@maplibre/maplibre-gl-leaflet@0.0.22/LICENSE'}
    for name,url in assets.items():
        data=download(url);(vendor/name).write_bytes(data)
        print(name,len(data),'bytes',flush=True)


if __name__=='__main__':main()
