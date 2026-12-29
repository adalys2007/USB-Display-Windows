// Run with Node: node tests/test_browser_client.js
// Real client script, with mocked DOM, WebCodecs and native track APIs.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '..', 'index.html'), 'utf8').split('<script>')[1].split('</script>')[0];
class Decoder {
  static async isConfigSupported() {return {supported:true};}
  constructor(callbacks) {this.cb=callbacks; this.state='unconfigured'; this.decodeQueueSize=0;this.configs=[];this.chunks=[];this.resets=0;}
  configure(config) {this.state='configured';this.configs.push(config);}
  close() {this.state='closed';}
  reset() {this.state='unconfigured';this.decodeQueueSize=0;this.resets++;}
  decode(chunk) {this.chunks.push(chunk);this.decodeQueueSize++;}
}
class Socket {
  static OPEN=1;
  constructor(url) {this.url=url;this.readyState=1;this.sent=[];}
  send(message){this.sent.push(message);}
}
const tick = () => new Promise(resolve=>setImmediate(resolve));
const buffer = (type, bytes) => {
  const out = new Uint8Array(9+bytes.length);
  out[0]=type;out.set(bytes,9);return out.buffer;
};
const key = buffer(1,[0,0,0,1,0x67,0x42,0x00,0x20,0,0,0,1,0x65]);
const delta = buffer(0,[0,0,1,0x41]);

async function boot(search='', native=false, failWrite=false, remotePath='') {
  const h = {drawCalls:0,clock:0,nextId:0,callbacks:new Map(),videoCallbacks:new Map(),
             intervals:[],writes:[],stopped:0,aborted:0,stageEvents:new Map(),windowEvents:new Map()};
  const el = {classList:{add(){},remove(){}},addEventListener(){},getContext(type){
    return type === '2d' ? {drawImage(){h.drawCalls++;}} : null;
  }};
  const bounds = () => ({left:0,top:0,width:1000,height:1000});
  const canvas = {...el,width:1920,height:1080,getBoundingClientRect:bounds};
  const captures = new Set();
  const stage = {...el,addEventListener(type,fn){h.stageEvents.set(type,fn);},
    setPointerCapture(id){captures.add(id);},hasPointerCapture(id){return captures.has(id);},
    releasePointerCapture(id){captures.delete(id);}};
  const video = {...el, hidden:true, play:async()=>{}, pause(){},
    requestVideoFrameCallback(fn){h.videoCallbacks.set(++h.nextId,fn);return h.nextId;},
    cancelVideoFrameCallback(id){h.videoCallbacks.delete(id);}
  };
  class Track {
    constructor() {
      this.writable = {getWriter:()=>({
        write:async frame=>{h.writes.push(frame);if(failWrite)throw new Error('test failure');},
        abort:async()=>{h.aborted++;}
      })};
    }
    stop(){h.stopped++;}
  }
  const document = {getElementById(id){return id==='screen'?canvas:id==='native-screen'?video:id==='stage'?stage:{...el};},addEventListener(){}};
  const ctx = {
    document, window:{VideoDecoder:Decoder,addEventListener(type,fn){h.windowEvents.set(type,fn);},...(native?{MediaStreamTrackGenerator:Track}:{})}, VideoDecoder:Decoder,
    WebSocket:Socket, navigator:{}, URLSearchParams, MediaStream:class {constructor(tracks){this.tracks=tracks;}},
    location:{protocol:remotePath?'https:':'http:',host:remotePath?'relay.example.org':'localhost:8443',search,pathname:remotePath||'/'},
    ArrayBuffer, Uint8Array, DataView, EncodedVideoChunk:class { constructor(config){Object.assign(this,config);} },
    requestAnimationFrame(fn){h.callbacks.set(++h.nextId,fn);return h.nextId;},
    cancelAnimationFrame(id){h.callbacks.delete(id);},
    setTimeout(){return ++h.nextId;}, clearTimeout(){}, clearInterval(){},
    setInterval(fn){h.intervals.push(fn);return h.intervals.length;},
    performance:{now:()=>h.clock}, console
  };
  vm.createContext(ctx);
  h.run = code=>vm.runInContext(code,ctx);
  h.run(source);
  await tick();
  h.ws=h.run('ws');h.decoder=h.run('decoder');
  h.canvas=canvas;h.video=video;
  h.ws.onopen();
  return h;
}
const frame = (counter,id) => ({id,displayWidth:1280,displayHeight:720,close(){if(!this.closed){this.closed=true;counter.n++;}}});
async function testRafAndQueue() {
  const h=await boot('?render=raf'), {ws,decoder}=h;
  ws.onmessage({data:key});
  assert.equal(decoder.configs.at(-1).codec,'avc1.420020');
  assert.equal(decoder.configs.at(-1).hardwareAcceleration,'prefer-hardware');
  assert.equal(decoder.chunks.length,1);
  const closed={n:0};
  for(let i=0;i<5;i++) decoder.cb.output(frame(closed,i));
  assert.equal(closed.n,4);
  assert.equal(h.callbacks.size,1);
  for(const [id, fn] of [...h.callbacks]) {h.callbacks.delete(id);fn();}
  assert.equal(closed.n,5);
  assert.equal(h.drawCalls,1);
  assert.equal(h.canvas.width,1280);
  decoder.decodeQueueSize=8;
  ws.onmessage({data:delta});
  assert.ok(!ws.sent.includes('keyframe'),'short burst should not cause a reset');
  h.clock=201;
  decoder.decodeQueueSize=8;
  ws.onmessage({data:delta});
  assert.equal(ws.sent.filter(x=>x==='keyframe').length,1);
  ws.onmessage({data:delta});
  assert.equal(ws.sent.filter(x=>x==='keyframe').length,1);
  ws.onmessage({data:key});
  assert.equal(decoder.chunks.at(-1).type,'key');
  h.clock=1000;
  h.intervals[0]();
  const stats=JSON.parse(ws.sent.find(x=>x.startsWith('stats:')).slice(6));
  assert.equal(stats[1],5);assert.equal(stats[2],1);assert.equal(stats[4],4);assert.equal(stats[6],'raf');
  decoder.cb.output(frame(closed,6));
  ws.onclose({code:1000});
  assert.equal(closed.n,6);
  assert.equal(h.callbacks.size,0);
}
async function testNative() {
  const h=await boot('',true), {ws,decoder}=h;
  assert.equal(h.run('rendererMode'),'native');
  assert.equal(h.video.hidden,false);assert.equal(h.canvas.hidden,true);
  ws.onmessage({data:key});
  const closed={n:0};
  for(let i=0;i<5;i++) decoder.cb.output(frame(closed,i));
  assert.equal(h.callbacks.size,0,'native video must not depend on canvas animation frame');
  await tick();
  assert.deepEqual(h.writes.map(f=>f.id),[0,4]);
  assert.equal(closed.n,5);
  for(const [id, fn] of [...h.videoCallbacks]) {h.videoCallbacks.delete(id);fn(0,{presentedFrames:1});}
  for(const [id, fn] of [...h.videoCallbacks]) {h.videoCallbacks.delete(id);fn(0,{presentedFrames:2});}
  h.clock=1000;h.intervals[0]();
  const stats=JSON.parse(ws.sent.find(x=>x.startsWith('stats:')).slice(6));
  assert.equal(stats[1],5);assert.equal(stats[2],2);assert.equal(stats[4],3);assert.equal(stats[6],'native');
  assert.equal(h.drawCalls,0);
  ws.onclose({code:1000});
  assert.equal(h.stopped,1);assert.equal(h.aborted,1);assert.equal(h.videoCallbacks.size,0);
}
async function testCanvasFallback() {
  const h=await boot('?decoder=sw');
  assert.equal(h.run('rendererMode'),'canvas');
  h.ws.onmessage({data:key});
  assert.equal(h.decoder.configs.at(-1).hardwareAcceleration,'prefer-software');
  const closed={n:0};
  h.decoder.cb.output(frame(closed,1));
  assert.equal(h.drawCalls,1);assert.equal(closed.n,1);assert.equal(h.callbacks.size,0);
  h.ws.onclose({code:1000});
  const failed=await boot('',true,true);
  failed.decoder.cb.output(frame(closed,2));await tick();
  assert.equal(failed.run('rendererMode'),'canvas');
  assert.equal(failed.stopped,1);
  failed.decoder.cb.output(frame(closed,3));
  assert.equal(failed.drawCalls,1);
  failed.ws.onclose({code:1000});
}
async function testTouch() {
  const h=await boot('?render=canvas'), {ws,decoder}=h;
  ws.onmessage({data:key});decoder.cb.output(frame({n:0},1));
  const ev=(id,x,y)=>({pointerId:id,clientX:x,clientY:y,pointerType:'touch',target:{closest:()=>null},preventDefault(){}});
  const down=h.stageEvents.get('pointerdown'), move=h.stageEvents.get('pointermove'), up=h.stageEvents.get('pointerup');
  down(ev(1,500,500));
  assert.ok(!ws.sent.some(x=>x.startsWith('touch:')));
  ws.onmessage({data:'input:touch'});
  down(ev(1,500,100)); // outside 16:9 picture
  assert.ok(!ws.sent.some(x=>x.startsWith('touch:')));
  down(ev(1,500,500));
  assert.equal(ws.sent.at(-1),'touch:[[1,0.5,0.5]]');
  down(ev(2,1000,500));
  assert.equal(ws.sent.at(-1),'touch:[[1,0.5,0.5],[2,1,0.5]]');
  h.clock=100;
  move(ev(1,-10,500)); // captured pointer clamps to display bounds
  assert.equal(ws.sent.at(-1),'touch:[[1,0,0.5],[2,1,0.5]]');
  up(ev(1,500,500));
  assert.equal(ws.sent.at(-2),'touch:[[1,0.5,0.5],[2,1,0.5]]');
  assert.equal(ws.sent.at(-1),'touch:[[2,1,0.5]]');
  h.windowEvents.get('blur')();
  assert.equal(ws.sent.at(-1),'touch:cancel');
  ws.onmessage({data:'input:off'});
  down(ev(3,500,500));
  assert.equal(ws.sent.at(-1),'touch:cancel');
  ws.onclose({code:1000});
}
async function testInternetPath() {
  const h=await boot('?profile=native-hw',true,false,'/view/ABCDEFGHIJKLMNOPQRSTUV/');
  assert.equal(h.ws.url,'wss://relay.example.org/view/ABCDEFGHIJKLMNOPQRSTUV/ws');
  h.ws.onmessage({data:key});
  assert.equal(h.decoder.chunks.length,1);
  h.ws.onclose({code:1000});
  assert.equal(h.run('sessionEnded'),true);
  assert.equal(h.run('reconnectTimer'),null);
  const usb=await boot();
  assert.equal(usb.ws.url,'ws://localhost:8443/ws');
  usb.ws.onclose({code:1000});
  assert.notEqual(usb.run('reconnectTimer'),null);
}
(async () => {
  await testRafAndQueue(); await testNative(); await testCanvasFallback(); await testTouch(); await testInternetPath();
  console.log('PASS native presentation, bounded writes, Canvas fallback, decoder preferences, sustained overload, stats, normalized multi-touch and cleanup');
})().catch(error=>{console.error(error);process.exitCode=1;});
