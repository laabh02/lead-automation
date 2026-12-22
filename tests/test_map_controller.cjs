const {test}=require('node:test');
const assert=require('node:assert/strict');
const {DiscoveryController}=require('../static/map.js');
test('browser timers are called with their native receiver',()=>{
  const vm=require('node:vm');
  const scope={};scope.window=scope;
  scope.setTimeout=function(fn){assert.equal(this.setTimeout,scope.setTimeout);return 1;};
  scope.clearTimeout=function(id){assert.equal(this.clearTimeout,scope.clearTimeout);};
  vm.runInNewContext(require('node:fs').readFileSync(require.resolve('../static/map.js'),'utf8'),scope);
  const controller=new scope.LeadDiscovery.DiscoveryController({discover:async()=>({})});
  controller.select(1,2);controller.select(2,3);
});
function setup(discover=async()=>({search_id:'search-1',job_id:'job-1'})){
  let next=0;const timers=new Map(),calls=[];
  const controller=new DiscoveryController({discover:params=>{calls.push(params);return discover(params);},schedule:(fn,delay)=>{assert.equal(delay,800);timers.set(++next,fn);return next;},cancel:id=>timers.delete(id)});
  return {controller,calls,timers,flush:async()=>{const tasks=[...timers.values()];timers.clear();await Promise.all(tasks.map(fn=>fn()));}};
}
test('quick selections discover only the final point after 800 ms',async()=>{
  const s=setup();s.controller.select(19,72);s.controller.select(20,73);s.controller.select(21,74);
  assert.equal(s.calls.length,0);assert.equal(s.timers.size,1);await s.flush();
  assert.deepEqual(s.calls,[{latitude:21,longitude:74,radius_km:10,category:'All categories',limit:50}]);
});
test('late results cannot replace a newer selection or search',async()=>{
  const resolvers=[];const s=setup(()=>new Promise(resolve=>resolvers.push(resolve)));
  s.controller.select(19,72);const first=s.flush();s.controller.select(20,73);
  resolvers[0]({search_id:'old',job_id:'old-job'});await first;assert.equal(s.controller.search,null);
  const second=s.flush();resolvers[1]({search_id:'new',job_id:'new-job'});await second;
  assert.equal(s.controller.search.id,'new');assert.equal(s.controller.update({id:'old',lead_ids:[1]}),false);
  assert.equal(s.controller.update({id:'new',lead_ids:[2],status:'done'}),true);assert.deepEqual([...s.controller.ids()],[2]);
});
test('restoring an area and map movement never schedule discovery',()=>{
  const s=setup();s.controller.restore({id:'saved',latitude:19,longitude:72,radius_km:5,category:'Dentists',limit:25,lead_ids:[3]});
  assert.equal(s.calls.length,0);assert.equal(s.timers.size,0);assert.deepEqual(s.controller.point,[19,72]);
  assert.equal(s.controller.radius,5);assert.equal(s.controller.category,'Dentists');
  // The adapter intentionally has only a click listener, never moveend / zoomend.
  const source=require('node:fs').readFileSync(require.resolve('../static/map.js'),'utf8');
  assert.doesNotMatch(source,/\.on\(['"](?:moveend|zoomend)['"]/);
});
test('changing category, radius and limit reruns the selected point once',async()=>{
  const s=setup();s.controller.restore({id:'saved',latitude:19,longitude:72,lead_ids:[]});
  s.controller.configure({category:'Dentists'});s.controller.configure({radius:25});s.controller.configure({limit:10});await s.flush();
  assert.deepEqual(s.calls,[{latitude:19,longitude:72,radius_km:25,category:'Dentists',limit:10}]);
});
test('configuring without a selected point does not search and invalid coordinates are rejected',()=>{
  const s=setup();s.controller.configure({radius:1});assert.equal(s.timers.size,0);
  assert.throws(()=>s.controller.select(91,72));assert.throws(()=>s.controller.select(19,NaN));
});
