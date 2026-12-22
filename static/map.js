(function (root) {
  'use strict';
  // Search state is independent of map movement. Only an explicit selection schedules work.
  class DiscoveryController {
    constructor({discover,changed=()=>{},failed=()=>{},schedule=(fn,ms)=>root.setTimeout(fn,ms),cancel=id=>root.clearTimeout(id),delay=800}) {
      Object.assign(this,{discover,changed,failed,schedule,cancel,delay});
      this.point=null;this.category='All categories';this.radius=10;this.limit=50;
      this.search=null;this.version=0;this.timer=null;this.pending=false;this.message='';
    }
    restore(search) {
      if(!search || !Number.isFinite(search.latitude) || !Number.isFinite(search.longitude))return;
      this.cancelPending();this.point=[search.latitude,search.longitude];
      this.radius=search.radius_km||10;this.limit=search.limit||50;this.category=search.category||'All categories';this.search=search;this.changed();
    }
    cancelPending(){if(this.timer!==null)this.cancel(this.timer);this.timer=null;}
    select(latitude,longitude) {
      if(!Number.isFinite(latitude)||!Number.isFinite(longitude)||Math.abs(latitude)>90||Math.abs(longitude)>180)throw new Error('Enter latitude from −90 to 90 and longitude from −180 to 180.');
      this.point=[latitude,longitude];this.request();
    }
    configure(options) {
      if(options.category!==undefined)this.category=options.category;
      if(options.radius!==undefined)this.radius=options.radius;
      if(options.limit!==undefined)this.limit=options.limit;
      if(this.point)this.request();else this.changed();
    }
    request() {
      this.cancelPending();const version=++this.version;this.pending=true;this.search=null;this.message='Selecting this area…';this.changed();
      this.timer=this.schedule(async()=>{
        this.timer=null;this.message='Finding businesses in this area…';this.changed();
        const params={latitude:this.point[0],longitude:this.point[1],radius_km:this.radius,category:this.category,limit:this.limit};
        try{
          const result=await this.discover(params);
          if(version!==this.version)return;
          this.search={id:result.search_id,...params,lead_ids:[],status:'queued',job_id:result.job_id};
          this.pending=false;this.message='Finding businesses in this area…';this.changed();
        }catch(error){if(version!==this.version)return;this.pending=false;this.message=error.message;this.changed();this.failed(error);}
      },this.delay);
    }
    update(search){if(search&&this.search&&String(search.id)===String(this.search.id)){this.search=search;this.message=search.message||'';this.changed();return true;}return false;}
    ids(){return new Set(this.search?.lead_ids||[]);}
  }
  class LeadMap {
    constructor(element,{select,open,unavailable}) {
      this.select=select;this.open=open;this.unavailable=unavailable;this.markerKey='';
      if(!root.L){unavailable();return;}
      this.map=root.L.map(element,{scrollWheelZoom:false}).setView([22.4,79.4],5);
      root.L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',{
        maxZoom:19,referrerPolicy:'origin',attribution:'&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>'
      }).on('tileerror',()=>unavailable()).addTo(this.map);
      this.results=root.L.layerGroup().addTo(this.map);
      this.map.on('click',event=>select(event.latlng.lat,event.latlng.lng));
      // No moveend / zoomend discovery listener: exploring the map never runs a search.
    }
    area(point,radius){
      if(!this.map||!point)return;
      if(this.pin){this.pin.setLatLng(point);this.circle.setLatLng(point).setRadius(radius*1000);}
      else{
        this.circle=root.L.circle(point,{radius:radius*1000,color:'#6c4bc3',weight:2,fillOpacity:.08,interactive:false}).addTo(this.map);
        this.pin=root.L.marker(point,{title:'Selected search centre',keyboard:false}).addTo(this.map);
      }
    }
    move(point,radius){if(this.map)this.map.setView(point,radius<=1?14:radius<=5?12:radius<=10?11:10);}
    leads(leads){
      if(!this.map)return;
      const plotted=leads.filter(l=>Number.isFinite(l.latitude)&&Number.isFinite(l.longitude));
      const key=JSON.stringify(plotted.map(l=>[l.id,l.latitude,l.longitude,l.name,l.score,l.provisional]));
      if(key===this.markerKey)return;this.markerKey=key;this.results.clearLayers();
      plotted.forEach(lead=>{
        const marker=root.L.circleMarker([lead.latitude,lead.longitude],{radius:7,color:'#fff',weight:2,fillColor:'#6c4bc3',fillOpacity:1,bubblingMouseEvents:false});
        const label=document.createElement('span');label.textContent=lead.name;
        marker.bindTooltip(label).on('click',()=>this.open(lead.id));
        marker.on('add',()=>{const path=marker.getElement();if(path){path.setAttribute('tabindex','0');path.setAttribute('role','button');path.setAttribute('aria-label','View '+lead.name);path.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();this.open(lead.id);}});}});
        marker.addTo(this.results);
      });
    }
    resize(){if(this.map)this.map.invalidateSize({pan:false});}
  }
  root.LeadDiscovery={DiscoveryController,LeadMap};
  if(typeof module==='object'&&module.exports)module.exports={DiscoveryController};
})(typeof window==='object'?window:globalThis);
