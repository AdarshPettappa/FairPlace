/* Crisp vector backgrounds for Leaflet; analytic overlays remain Leaflet layers. */
(() => {
  'use strict';
  let libraries;
  function script(source){
    return new Promise((resolve,reject)=>{
      const element=document.createElement('script');element.src=source;
      element.onload=resolve;element.onerror=()=>reject(new Error('Map library unavailable'));
      document.head.append(element);
    });
  }
  function load(){
    if(!libraries)libraries=script('/static/vendor/maplibre-gl-4.7.1.js')
      .then(()=>script('/static/vendor/leaflet-maplibre-gl-0.0.22.js'));
    return libraries;
  }
  const attribution='<a href="https://openfreemap.org/">OpenFreeMap</a> · © <a href="https://openmaptiles.org/">OpenMapTiles</a> · © <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> · <a href="/static/maps/licenses.txt">Style credits</a>';
  window.FairPlaceBasemap={attach(L,map,onFallback=()=>{}){
    const fallback=L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',{
      maxZoom:19,attribution:'© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
    }).addTo(map);
    fallback.on('tileerror',()=>onFallback('Basemap unavailable · location overlays remain visible'));
    let layer=null,observer=null,deadline=null,closed=false,theme=null;
    function useFallback(){
      if(closed)return;
      closed=true;clearTimeout(deadline);observer?.disconnect();
      if(layer)map.removeLayer(layer);
      map.getContainer().classList.remove('vector-basemap');
      if(!map.hasLayer(fallback))fallback.addTo(map);
      onFallback('Standard basemap · location overlays remain available');
    }
    load().then(()=>{
      if(closed)return;
      // MapLibre 4 exposes Map, not Mapbox's supported() helper. Construction
      // errors (including unavailable WebGL) are handled by the fallback below.
      if(!L.maplibreGL || !window.maplibregl)throw new Error('Vector rendering unavailable');
      theme=document.documentElement.dataset.theme==='dark'?'dark':'light';
      layer=L.maplibreGL({style:'/static/maps/'+theme+'.json',attribution,interactive:false}).addTo(map);
      const container=layer.getContainer();container.style.opacity='0';
      const gl=layer.getMaplibreMap();let errors=0;
      gl.on('error',()=>{if(++errors>=3)useFallback();});
      gl.once('load',()=>{
        if(closed)return;
        clearTimeout(deadline);container.style.opacity='1';
        map.getContainer().classList.add('vector-basemap');
        if(map.hasLayer(fallback))map.removeLayer(fallback);
      });
      deadline=setTimeout(useFallback,20000);
      observer=new MutationObserver(()=>{
        if(closed)return;
        const next=document.documentElement.dataset.theme==='dark'?'dark':'light';
        if(next!==theme){theme=next;errors=0;gl.setStyle('/static/maps/'+theme+'.json');}
      });
      observer.observe(document.documentElement,{attributes:true,attributeFilter:['data-theme']});
    }).catch(useFallback);
    return {destroy(){closed=true;clearTimeout(deadline);observer?.disconnect();if(layer)map.removeLayer(layer);if(map.hasLayer(fallback))map.removeLayer(fallback);}};
  }};
})();
