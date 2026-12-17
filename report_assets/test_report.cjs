const assert = require('node:assert/strict');
const fs = require('node:fs');
assert.ok(fs.existsSync(__dirname+'/report.js'), 'Offline chart implementation is missing');
const {Viewport, timeUnit, selectPoints, nearestSample} = require('./report.js');
const {stationMetrics,stationSeries} = require('./report.js');
const peers = [
  {mac:'A', rates:{uplink:{bw_mhz:160}, downlink:{mcs:0,bw_mhz:80}, tx_power_current:'24.00', tx_power_mgmt:'19.00'}, signal_avg:'-63 dBm'},
  {mac:'B', flow_error:'missing', signal_avg:'0 dBm'}
];
assert.deepEqual(stationMetrics({scope:'sample', peers}), [
  [160,80,0,'24.00','-63','A'], ['—','—','—','—','—','B']
]);
assert.deepEqual(stationMetrics({scope:'low',peers}), [], 'A low event is not a per-second sample');
assert.deepEqual(stationMetrics(undefined), []);
// Never connect the selected MAC to another peer when it disappears for a second.
const intervals=[[0,1.01],[1.01,2],[2,3]];
const records=[peers,[peers[1]],peers.slice().reverse()].map(peers=>({scope:'sample',peers}));
const [mcs,power,rssi]=stationSeries(intervals,records,'A');
assert.deepEqual(mcs,[[0,1.01,0],[2,3,0]]);
assert.deepEqual(power,[[0,1.01,24],[2,3,24]]);
assert.deepEqual(rssi,[[0,1.01,-63],[2,3,-63]]);
assert.deepEqual(selectPoints(mcs,0,3).points.map(p=>p.group),[0,1]);
assert.deepEqual(stationSeries(intervals,records,'B'),[[],[],[]]);
const v = new Viewport(345600);
v.focus(90000, 90002);
assert.deepEqual([v.left,v.right], [89995,90007]);
v.zoom(.5,90001); assert.deepEqual([v.left,v.right], [89998,90004]);
v.pan(-1e9); assert.deepEqual([v.left,v.right], [0,6]);
v.pan(1e9); assert.deepEqual([v.left,v.right], [345594,345600]);
v.zoom(1e-10,345600); assert.equal(v.right-v.left,1);
v.all(); assert.deepEqual([v.left,v.right], [0,345600]);
assert.equal(timeUnit('auto',59).factor,1);
assert.equal(timeUnit('auto',60).factor,60);
assert.equal(timeUnit('auto',3600).factor,3600);
assert.equal(timeUnit('auto',86400).factor,86400);
assert.equal(timeUnit('hours',1).factor,3600);
const samples = Array.from({length:345600},(_,i)=>[i,i+1,i===90000?0:i===100?999:500,i===90000?'LOW':'OK','']);
const overview = selectPoints(samples,0,345600);
assert.ok(overview.points.length<=4005);
assert.ok(overview.points.some(p=>p.row[2]===0));
assert.ok(overview.points.some(p=>p.row[2]===999));
assert.equal(samples.length,345600);
const detail=selectPoints(samples,89995,90007);
assert.equal(detail.overview,false);
assert.ok(detail.points.some(p=>p.index===90000));
assert.equal(nearestSample(samples,90000.5)[2],0);
const gaps=selectPoints([[0,1,50,'OK',''],[4,5,70,'OK','']],0,5);
assert.notEqual(gaps.points[0].group,gaps.points[1].group);
assert.equal(nearestSample([[0,1,1,'OK',''],[4,5,2,'OK','']],3),null);
assert.deepEqual(selectPoints([],0,1).points,[]);
console.log('HTML navigation, 4-day extrema, event focus, units and gaps passed');
