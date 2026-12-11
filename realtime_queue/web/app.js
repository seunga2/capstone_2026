'use strict';
// Pure geometry: nominal metre labels partition available image space, not metres.
function createDirectionHistory() { return {tracks:new Map(),time:null,epoch:null}; }
function applySourceDirectionHistory(state,payload) {
  if(!payload||payload.sampling!=='source_time_10hz'||!Number.isFinite(payload.time_s)||!Number.isInteger(payload.epoch)||!Array.isArray(payload.tracks))return false;
  const tracks=new Map();
  for(const track of payload.tracks) {
    if(!Number.isInteger(track.id)||tracks.has(track.id)||!Array.isArray(track.samples))return false;
    let previous=-Infinity;
    for(const sample of track.samples) {
      if(!Number.isFinite(sample.t)||sample.t<=previous||sample.t>payload.time_s||payload.time_s-sample.t>5.75||!Number.isFinite(sample.h)||sample.h<=0||!Array.isArray(sample.p)||sample.p.length!==2||!sample.p.every(Number.isFinite))return false;
      previous=sample.t;
    }
    if(track.samples.length)tracks.set(track.id,track.samples.map(sample=>({t:sample.t,p:[...sample.p],h:sample.h})));
  }
  state.tracks=tracks;state.time=payload.time_s;state.epoch=payload.epoch;return true;
}
function recordDirectionHistory(state,row) {
  const t=row.time_s,epoch=row.epoch;
  if(!Number.isFinite(t)||!Number.isInteger(epoch))return;
  if(t===state.time&&epoch===state.epoch)return;
  // Polling can skip the exact cut frame. Epoch changes remain observable.
  if(state.time!==null&&(epoch!==state.epoch||t<=state.time||t-state.time>1.25)||row.reset_reasons?.length)state.tracks.clear();
  state.time=t;state.epoch=epoch;
  for(const person of row.tracked_persons||[]) {
    const [x1,y1,x2,y2]=person.xyxy||[];
    if(![x1,y1,x2,y2].every(Number.isFinite)||x2<=x1||y2<=y1||!Number.isFinite(person.confidence)||person.confidence<.1||person.id==null)continue;
    const history=state.tracks.get(person.id)||[];
    history.push({t,p:[(x1+x2)/2,y2],h:y2-y1});
    state.tracks.set(person.id,history.filter(sample=>t-sample.t<=5));
  }
  for(const [id,history] of state.tracks)if(t-history[history.length-1].t>.75)state.tracks.delete(id);
}
function inferObservedQueueDirection(start, histories, now) {
  const center=start[0].map((v,i)=>(v+start[1][i])/2);
  const edge=start[1].map((v,i)=>v-start[0][i]),length=Math.hypot(...edge);
  if(length<2)throw new Error('대기 시작선을 확인하세요.');
  const normal=[-edge[1]/length,edge[0]/length],people=[];
  for(const history of histories) {
    const recent=history.filter(s=>now-s.t<=5),last=recent[recent.length-1];
    if(!last||now-last.t>.75)continue;
    let path=0,continuous=true;
    for(let i=1;i<recent.length;i++) {
      const a=recent[i-1],b=recent[i];
      if(b.t-a.t>1.25||b.t<=a.t){continuous=false;break;}
      path+=Math.hypot(b.p[0]-a.p[0],b.p[1]-a.p[1])/((a.h+b.h)/2);
    }
    const span=last.t-recent[0].t;
    if(!continuous||(span>=.3&&path/span>.35))continue;
    const side=normal.reduce((s,v,i)=>s+v*(last.p[i]-center[i]),0);
    const u=Math.max(0,Math.min(1,last.p.reduce((s,v,i)=>s+(v-start[0][i])*edge[i],0)/(length*length)));
    const anchor=Math.hypot(...last.p.map((v,i)=>v-start[0][i]-u*edge[i]))<=1.5*last.h;
    // Near-line waiters anchor either side; they cannot determine direction alone.
    people.push({...last,side:Math.abs(side)<.1*last.h?0:Math.sign(side),anchor,stable:recent.length>=4&&span>=3});
  }
  const proposals=[];
  for(const side of [-1,1]) {
    const onSide=p=>p.side===side||p.side===0;
    const pool=people.filter(p=>p.stable&&onSide(p));
    // A newly tracked head may bridge one spatial gap, but never votes for the
    // direction or extends the tail. At least two mature slow tracks still vote.
    const bridges=people.filter(p=>!p.stable&&p.anchor&&onSide(p));
    const connected=new Set(pool.filter(p=>p.anchor||bridges.some(q=>Math.hypot(...p.p.map((v,i)=>v-q.p[i]))<=1.5*Math.max(p.h,q.h))));
    while(true) {
      // Use the nearer/larger apparent body scale across perspective changes.
      const added=pool.filter(p=>!connected.has(p)&&[...connected].some(q=>Math.hypot(...p.p.map((v,i)=>v-q.p[i]))<=1.5*Math.max(p.h,q.h)));
      if(!added.length)break;
      added.forEach(p=>connected.add(p));
    }
    if(connected.size<2)continue;
    const chain=[...connected].sort((a,b)=>Math.hypot(...b.p.map((v,i)=>v-center[i]))-Math.hypot(...a.p.map((v,i)=>v-center[i])));
    const far=chain[0],delta=far.p.map((v,i)=>v-center[i]),span=Math.hypot(...delta);
    if(span<far.h)continue;
    const direction=delta.map(v=>v/span);
    // Reject a broad stationary crowd that has no common queue direction.
    if(chain.some(p=>Math.abs((p.p[0]-center[0])*direction[1]-(p.p[1]-center[1])*direction[0])>.75*p.h))continue;
    const depths=chain.map(p=>p.p.reduce((s,v,i)=>s+(v-center[i])*direction[i],0));
    if(Math.max(...depths)-Math.min(...depths)<.5*far.h)continue;
    proposals.push({direction,extent:span,people:chain.length});
  }
  proposals.sort((a,b)=>b.people-a.people||b.extent-a.extent);
  if(!proposals.length||(proposals.length>1&&(proposals[0].people<2*proposals[1].people||proposals[0].extent<1.5*proposals[1].extent)))throw new Error('대기줄 방향 근거가 부족하거나 양쪽이 모호합니다. 먼저 분석해 3초 이상 이어진 대기 관측을 확보하세요.');
  return proposals[0];
}
// Initial proposal before 3 s queue evidence exists. Direction follows the chain of
// slow people currently standing from the start line outward (no dwell needed).
// Spacing integrates metres along that chain with a body height of 1.7 m whose
// apparent size is fitted against depth, so far lines come closer (perspective).
// Holds when the chain is too short or ambiguous; only fixed when the user applies it.
function initialQueueDirection(existing, histories, now, meters=[5,10,15], bodyMeters=1.7, size=null) {
  const start=existing.queue_start;
  if(!start)throw new Error('대기 시작선을 먼저 지정하세요.');
  const center=start[0].map((v,i)=>(v+start[1][i])/2);
  const edge=start[1].map((v,i)=>v-start[0][i]),length=Math.hypot(...edge);
  if(length<2)throw new Error('대기 시작선을 확인하세요.');
  const normal=[-edge[1]/length,edge[0]/length],people=[];
  for(const history of histories) {
    const recent=history.filter(s=>now-s.t<=5),last=recent[recent.length-1];
    if(!last||now-last.t>.75||!(last.h>0))continue;
    let path=0;
    for(let i=1;i<recent.length;i++)path+=Math.hypot(recent[i].p[0]-recent[i-1].p[0],recent[i].p[1]-recent[i-1].p[1])/((recent[i].h+recent[i-1].h)/2);
    const span=last.t-recent[0].t;
    if(span>=.3&&path/span>.35)continue;
    const depth=normal.reduce((s,v,i)=>s+v*(last.p[i]-center[i]),0);
    const u=Math.max(0,Math.min(1,last.p.reduce((s,v,i)=>s+(v-start[0][i])*edge[i],0)/(length*length)));
    const anchor=Math.hypot(...last.p.map((v,i)=>v-start[0][i]-u*edge[i]))<=1.5*last.h;
    people.push({p:last.p,h:last.h,side:Math.abs(depth)<.1*last.h?0:Math.sign(depth),anchor});
  }
  const chains=[];
  for(const side of [-1,1]) {
    const pool=people.filter(p=>p.side===side||p.side===0);
    const connected=new Set(pool.filter(p=>p.anchor));
    while(true) {
      const added=pool.filter(p=>!connected.has(p)&&[...connected].some(q=>Math.hypot(p.p[0]-q.p[0],p.p[1]-q.p[1])<=1.5*Math.max(p.h,q.h)));
      if(!added.length)break;
      added.forEach(p=>connected.add(p));
    }
    const chain=[...connected];
    if(chain.length<2)continue;
    const far=chain.reduce((a,b)=>Math.hypot(b.p[0]-center[0],b.p[1]-center[1])>Math.hypot(a.p[0]-center[0],a.p[1]-center[1])?b:a);
    const delta=far.p.map((v,i)=>v-center[i]),reach=Math.hypot(...delta);
    if(reach<far.h)continue;
    chains.push({chain,direction:delta.map(v=>v/reach)});
  }
  chains.sort((a,b)=>b.chain.length-a.chain.length);
  if(!chains.length)throw new Error('시작선에서 이어진 대기 인원이 2명 미만이라 거리선 제안을 보류합니다.');
  if(chains.length>1&&chains[0].chain.length<2*chains[1].chain.length)throw new Error('시작선 양쪽에 사람이 있어 줄 방향이 모호합니다. 제안을 보류합니다.');
  const {chain,direction}=chains[0];
  // Apparent body height against depth along the chain: h(d)=a+b*d.
  const pts=chain.map(p=>[p.p.reduce((s,v,i)=>s+(v-center[i])*direction[i],0),p.h]);
  const hs=pts.map(p=>p[1]).sort((x,y)=>x-y),median=hs[Math.floor(hs.length/2)];
  const md=pts.reduce((s,p)=>s+p[0],0)/pts.length,mh=pts.reduce((s,p)=>s+p[1],0)/pts.length;
  const sxx=pts.reduce((s,p)=>s+(p[0]-md)**2,0);
  let slope=0,a=median;
  if(pts.length>=3&&Math.max(...pts.map(p=>p[0]))-Math.min(...pts.map(p=>p[0]))>=median) {
    slope=pts.reduce((s,p)=>s+(p[0]-md)*(p[1]-mh),0)/sxx;a=mh-slope*md;
    if(!(a>0)){slope=0;a=median;}
  }
  const heightAt=d=>Math.max(.35*a,Math.min(3*a,a+slope*d));
  let limit=Infinity;
  if(size)for(const p of start)for(let i=0;i<2;i++)if(Math.abs(direction[i])>1e-9)limit=Math.min(limit,((direction[i]>0?size[i]:0)-p[i])/direction[i]);
  const offsets=[];let metres=0,d=0;
  for(const target of meters) {
    while(metres<target&&d<limit&&d<1e5){metres+=bodyMeters/heightAt(d+.5);d+=1;}
    if(metres<target)throw new Error(target+'m 지점이 화면 밖으로 추정됩니다. 거리값을 줄이거나 거리선을 직접 그리세요.');
    offsets.push(d);
  }
  return {direction,extent:offsets[offsets.length-1],offsets,people:chain.length,provisional:true};
}function suggestAutomaticDistanceLines(size, existing, values, reverse=false, queueDirection=null) {
  const [width,height]=size, keys=['5','10','15'];
  if (![width,height].every(v=>Number.isFinite(v)&&v>0)) throw new Error('영상 크기를 확인하세요.');
  if (keys.some(k=>existing[k])) throw new Error('기존 거리선은 유지합니다. 자동 제안하려면 거리선만 먼저 지워주세요.');
  if (!existing.queue_start || !existing.boundary || !existing.entry_direction) throw new Error('대기 시작선·입퇴장선·입장 방향을 먼저 지정하세요.');
  const meters=keys.map(k=>values[k]);
  if (meters.some(v=>!Number.isFinite(v)||v<=0)||!(meters[0]<meters[1]&&meters[1]<meters[2])||meters[2]>15) throw new Error('거리값은 작은 순서로 입력하고 최대 15m 이하로 설정하세요.');
  for (const pair of [existing.queue_start,existing.boundary,existing.entry_direction]) {
    if (!Array.isArray(pair)||pair.length!==2||pair.some(p=>!Array.isArray(p)||p.length!==2||!p.every(Number.isFinite)||p[0]<0||p[0]>width||p[1]<0||p[1]>height)||Math.hypot(pair[1][0]-pair[0][0],pair[1][1]-pair[0][1])<2) throw new Error('기준선 좌표를 확인하세요.');
  }
  const start=existing.queue_start;
  const edge=start[1].map((v,i)=>v-start[0][i]), length=Math.hypot(...edge);
  const observed=queueDirection;
  queueDirection=observed?.direction;
  if(!Array.isArray(queueDirection)||queueDirection.length!==2||!queueDirection.every(Number.isFinite)||Math.hypot(...queueDirection)<1e-6||!Number.isFinite(observed.extent)||observed.extent<=0)throw new Error('관측된 대기줄 방향과 끝 위치가 필요합니다. 먼저 분석을 실행하세요.');
  const normal=queueDirection.map(v=>v/Math.hypot(...queueDirection));
  if(Math.abs((edge[0]*normal[1]-edge[1]*normal[0])/length)<.2)throw new Error('대기줄이 시작선과 거의 평행합니다. 대기 시작선을 확인하세요.');
  if(reverse)throw new Error('관측된 대기줄 반대 방향에는 자동선을 생성하지 않습니다.');
  let extent=observed.extent;
  for (const p of start) for (let i=0;i<2;i++) {
    if (Math.abs(normal[i])>1e-9) extent=Math.min(extent,((normal[i]>0?[width,height][i]:0)-p[i])/normal[i]);
  }
  if (!Number.isFinite(extent)||extent*meters[0]/meters[2]<3) throw new Error('관측된 대기줄 범위가 너무 짧습니다.');
  const offsets=Array.isArray(observed.offsets)&&observed.offsets.length===3&&observed.offsets.every((v,i)=>Number.isFinite(v)&&v>0&&(i===0||v>observed.offsets[i-1]))?observed.offsets:null;
  if(offsets&&offsets[2]>extent+1e-6)throw new Error('15m 지점이 화면 밖으로 추정됩니다.');
  return Object.fromEntries(keys.map((key,index)=>[key,start.map(p=>p.map((v,i)=>v+normal[i]*(offsets?offsets[index]:extent*meters[index]/meters[2])))]));
}
function queueDisplayPeople(row) {
  const queue=row?.analysis?.queue_estimate;
  if(!queue||!['collecting_evidence','provisional_estimate'].includes(queue.status)||!Array.isArray(queue.candidate_track_ids))return null;
  const members=new Set(queue.candidate_track_ids),confirmed=new Set(queue.confirmed_track_ids||[]);
  const excluded=new Set([...(queue.moving_track_ids||[]),...(queue.disconnected_track_ids||[]),...(queue.pending_track_ids||[]),...(queue.suppressed_duplicate_track_ids||[])]);
  const people=Array.isArray(row.tracked_persons)?row.tracked_persons:[],occurrences=new Map();
  for(const person of people)occurrences.set(person.id,(occurrences.get(person.id)||0)+1);
  return people.filter(person=>Number.isInteger(person.id)&&members.has(person.id)&&!excluded.has(person.id)&&occurrences.get(person.id)===1&&
    Array.isArray(person.xyxy)&&person.xyxy.length===4&&person.xyxy.every(Number.isFinite)&&person.xyxy[0]<person.xyxy[2]&&person.xyxy[1]<person.xyxy[3])
    .map(person=>({...person,queue_display_state:confirmed.has(person.id)?'confirmed':'estimated'}));
}
// End pure automatic-line geometry.
const $ = id => document.getElementById(id);
const video = $('video'), overlay = $('overlay'), drawings = $('drawings');
// Incremental SHA-256: Web Crypto only hashes a whole buffer at once, which would
// hold the entire video in memory. Large files are read and hashed in chunks.
const SHA256_K=new Uint32Array([0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2]);
function createSha256(){
  const h=new Uint32Array([0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19]),w=new Uint32Array(64),tail=new Uint8Array(64);
  let tailLength=0,total=0;
  function blocks(bytes,offset,end){
    let a,b,c,d,e,f,g,k;
    for(;offset+64<=end;offset+=64){
      for(let i=0;i<16;i++){const j=offset+4*i;w[i]=(bytes[j]<<24)|(bytes[j+1]<<16)|(bytes[j+2]<<8)|bytes[j+3];}
      for(let i=16;i<64;i++){const x=w[i-15],y=w[i-2];w[i]=(((x>>>7)|(x<<25))^((x>>>18)|(x<<14))^(x>>>3))+w[i-16]+(((y>>>17)|(y<<15))^((y>>>19)|(y<<13))^(y>>>10))+w[i-7];}
      a=h[0];b=h[1];c=h[2];d=h[3];e=h[4];f=h[5];g=h[6];k=h[7];
      for(let i=0;i<64;i++){
        const t1=(k+(((e>>>6)|(e<<26))^((e>>>11)|(e<<21))^((e>>>25)|(e<<7)))+((e&f)^(~e&g))+SHA256_K[i]+w[i])|0;
        const t2=((((a>>>2)|(a<<30))^((a>>>13)|(a<<19))^((a>>>22)|(a<<10)))+((a&b)^(a&c)^(b&c)))|0;
        k=g;g=f;f=e;e=(d+t1)|0;d=c;c=b;b=a;a=(t1+t2)|0;
      }
      h[0]+=a;h[1]+=b;h[2]+=c;h[3]+=d;h[4]+=e;h[5]+=f;h[6]+=g;h[7]+=k;
    }
    return offset;
  }
  return {
    update(bytes){
      total+=bytes.length;let offset=0;
      if(tailLength){const take=Math.min(64-tailLength,bytes.length);tail.set(bytes.subarray(0,take),tailLength);tailLength+=take;offset=take;if(tailLength<64)return;blocks(tail,0,64);tailLength=0;}
      offset=blocks(bytes,offset,bytes.length);
      if(offset<bytes.length){tail.set(bytes.subarray(offset),0);tailLength=bytes.length-offset;}
    },
    hex(){
      const bits=total*8,pad=new Uint8Array((tailLength<56?56:120)-tailLength+8);pad[0]=0x80;
      const view=new DataView(pad.buffer);view.setUint32(pad.length-8,Math.floor(bits/2**32));view.setUint32(pad.length-4,bits>>>0);
      total-=pad.length;this.update(pad);
      return Array.from(h,x=>x.toString(16).padStart(8,'0')).join('');
    }
  };
}
async function hashFile(blob,onProgress,cancelled){
  const chunk=8*1024*1024,hasher=createSha256();
  for(let offset=0;offset<blob.size;offset+=chunk){
    if(cancelled())return null;
    hasher.update(new Uint8Array(await blob.slice(offset,Math.min(blob.size,offset+chunk)).arrayBuffer()));
    onProgress(Math.min(blob.size,offset+chunk)/blob.size);
  }
  return hasher.hex();
}
let uploadLimit=null;
fetch('/api/limits').then(r=>r.json()).then(limits=>{uploadLimit=limits;$('upload-limit').textContent=limits.extensions.map(e=>e.slice(1).toUpperCase()).join(' · ')+' / 최대 '+limits.max_upload_label;}).catch(()=>{});

const colors = {boundary:'#ffba66', entry_direction:'#45d9bb', queue_start:'#fff18a', '5':'#7daeff', '10':'#bc9bff', '15':'#ff8fae'};
const names = {boundary:'입퇴장 판별선', entry_direction:'입장 방향', queue_start:'대기 시작선 · 0m', '5':'5m 기준선', '10':'10m 기준선', '15':'15m 기준선'};
const distanceKeys = ['5','10','15'];
const lineKeys = ['boundary','entry_direction','queue_start',...distanceKeys];
let active = 'boundary', points = [], lines = {}, file = null, sourceHash = null, objectURL = null, generation = 0;
let ready = false;
let autoDistanceKeys = [];
// Provisional auto lines: counted at once so queue and wait are shown, refreshed as a
// longer chain is observed, and fixed only when the user presses apply.
let autoLive=false;
const liveAuto=()=>autoLive&&distanceKeys.every(key=>autoDistanceKeys.includes(key)&&lines[key]);
let directionHistory=createDirectionHistory();
let jobId = null, jobBusy = false, pollTimer = null, pollFailures = 0, latestRow = null;
let demoStarting=false,demoAttempted=false,calibrationPosting=false,applyQueued=false;
// Line-setup tracking runs without counting or CSV; the analysis itself (and its
// CSV) starts only after every reference line is set and the distance lines are fixed.
let analysisMode=false;
// A loaded file stays paused on its frame. Only a short preview window is tracked
// (never counted, no CSV) so the 5/10/15m lines can be placed automatically once
// the entry/exit line, entry direction and queue start line are set.
const PREVIEW_LEAD_S=3,PREVIEW_TAIL_S=1;
let previewJob=false,previewKey=null,previewOrigin=0,lastProposalError=null,previewFailed=false,previewRetryTimer=null;
const requiredLines=['boundary','entry_direction','queue_start','5','10','15'];
const linesComplete=()=>requiredLines.every(key=>lines[key])&&!liveAuto();
let requestedRevision=0,appliedRevision=0,distanceProposal=null,proposalBase=null,proposalSupport=0,lastProposalAttempt=-Infinity;
let isStream=false,streamStale=false,liveSize=[1,1],livePreviewFrame=null;
function sourceWidth(){return isStream?liveSize[0]:video.videoWidth;}
function sourceHeight(){return isStream?liveSize[1]:video.videoHeight;}
const ns = 'http://www.w3.org/2000/svg';
function message(text) { $('status').textContent = text; }
function distanceSetting() {
  const values = distanceKeys.map(key => Number($('distance-'+key).value));
  if (values.some(value => !Number.isFinite(value) || value <= 0) || !(values[0] < values[1] && values[1] < values[2])||values[2]>15) throw new Error('거리값은 0보다 크고 거리선 1 < 2 < 3, 최대 15m 이하여야 합니다.');
  return {mode:autoDistanceKeys.length?'user_defined':$('distance-mode').value,reference:'queue_start',origin_m:0,units:'m',values:Object.fromEntries(distanceKeys.map((key,index)=>[key,values[index]])),interpolation:'none',auto_generated_lines:[...autoDistanceKeys],auto_geometry_version:2,scale_basis:autoDistanceKeys.length?'image_extent_arbitrary':'user_supplied'};
}
function updateDistanceLabels() {
  for (const key of distanceKeys) {
    const value = $('distance-'+key).value;
    names[key] = `${value || '?'}m 기준선`;
    document.querySelector(`[data-tool="${key}"] span`).textContent = names[key];
  }
  if(autoDistanceKeys.length)$('distance-mode').value='user_defined';
  $('distance-note').textContent = autoDistanceKeys.length ? '고정된 자동 임의선입니다. 줄 길이가 바뀌어도 이동하지 않습니다. 표시된 미터값은 실측값이 아닙니다.' : $('distance-mode').value === 'user_defined' ? '사용자 지정 거리: 원하는 미터값을 입력하세요. 실제 거리로 검증된 값이 아닙니다.' : '실측 거리: 현장에서 확인한 값을 입력하세요.';
  render();
}
function makeDraft() {
  const distance = distanceSetting();
  return {schema_version:2,status:'calibration_draft',configured:false,coordinate_space:'source_pixels',...(isStream?{source_key:sourceHash}:{video_sha256:sourceHash}),source_name:file.name,reference_size:[sourceWidth(),sourceHeight()],lines:JSON.parse(JSON.stringify(lines)),distance_setting:distance,missing_lines:lineKeys.filter(key=>!lines[key]),include_internal_wait:$('include-internal-wait').checked,initial_inside:numberValue('inside',0),available_stalls:numberValue('stalls',1),average_stall_use_s:numberValue('average',1),csv_export:csvOptions()};
}
function remember() {
  if (!ready || !sourceHash) return;
  try { sessionStorage.setItem('queue-calibration:'+sourceHash,JSON.stringify(makeDraft())); } catch { /* Invalid edits must not overwrite the last valid draft. */ }
}
function restoreDraft(draft) {
  if (!ready || !sourceHash) throw new Error('영상을 먼저 선택하고 식별값 생성을 기다려주세요.');
  if (draft[isStream?'source_key':'video_sha256'] !== sourceHash || JSON.stringify(draft.reference_size) !== JSON.stringify([sourceWidth(),sourceHeight()])) throw new Error('선택한 영상과 설정 파일이 일치하지 않습니다.');
  if (draft.coordinate_space !== 'source_pixels' || !draft.lines || typeof draft.lines !== 'object') throw new Error('지원하지 않는 좌표 형식입니다.');
  const restored = {};
  for (const [key,pair] of Object.entries(draft.lines)) {
    if (!lineKeys.includes(key) || !Array.isArray(pair) || pair.length !== 2 || pair.some(p=>!Array.isArray(p)||p.length!==2||p.some(v=>!Number.isFinite(v))||p[0]<0||p[0]>sourceWidth()||p[1]<0||p[1]>sourceHeight()) || Math.hypot(pair[0][0]-pair[1][0],pair[0][1]-pair[1][1])<2) throw new Error('유효하지 않은 기준선 좌표입니다.');
    restored[key] = pair;
  }
  const distance = draft.distance_setting || {mode:'measured',values:{'5':5,'10':10,'15':15}};
  const values = distanceKeys.map(key=>distance.values?.[key]);
  if (!['measured','user_defined'].includes(distance.mode) || values.some(v=>!Number.isFinite(v)||v<=0) || !(values[0]<values[1]&&values[1]<values[2])) throw new Error('유효하지 않은 거리 설정입니다.');
  for (const [field,min] of [['initial_inside',0],['available_stalls',1],['average_stall_use_s',1]]) if (draft[field]!=null && (!Number.isInteger(draft[field])||draft[field]<min)) throw new Error('유효하지 않은 대기시간 기준값입니다.');
  if (draft.include_internal_wait!=null && typeof draft.include_internal_wait!=='boolean') throw new Error('유효하지 않은 내부 인원 반영 설정입니다.');
  $('include-internal-wait').checked=draft.include_internal_wait===true; updateWaitMode();
  lines = JSON.parse(JSON.stringify(restored)); points = [];
  autoDistanceKeys = Array.isArray(distance.auto_generated_lines)?distance.auto_generated_lines.filter(key=>distanceKeys.includes(key)&&restored[key]):[];
  if(autoDistanceKeys.length&&distance.auto_geometry_version!==2){for(const key of autoDistanceKeys)delete lines[key];autoDistanceKeys=[];}
  $('distance-mode').value = distance.mode;
  distanceKeys.forEach((key,index)=>{ $('distance-'+key).value=values[index]; });
  for (const [id,field] of [['inside','initial_inside'],['stalls','available_stalls'],['average','average_stall_use_s']]) if(!jobBusy||id!=='inside') $(id).value=draft[field]??'';
  const csv=draft.csv_export||{};
  if(!jobBusy){
  // CSV is on by default; only an explicitly configured OFF stays off.
  $('csv-enabled').checked=csv.enabled===true||!(csv.restroom_id||csv.video_id);$('csv-restroom').value=csv.restroom_id||'';$('csv-video').value=csv.video_id||'';
  $('csv-capture').value=(csv.capture_start||'').replace(/\+09:00$/,'');$('csv-time-kind').value=csv.capture_time_kind||'virtual';
  }
  distanceProposal=null;proposalBase=null;updateDistanceLabels(); remember(); message('사용자가 지정한 기준선을 불러왔습니다.');if(jobBusy)applyCurrentCalibration();
  maybeAutoPreview();
}
function restoreRemembered() {
  if (!ready || !sourceHash) return;
  try { const saved=sessionStorage.getItem('queue-calibration:'+sourceHash); if(saved) restoreDraft(JSON.parse(saved)); } catch { message('이전 설정 복원 실패. 저장한 JSON을 불러와주세요.'); }
}
function element(tag, attrs, text) {
  const node = document.createElementNS(ns, tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  if (text) node.textContent = text;
  return node;
}
function render() {
  drawings.replaceChildren();
  for (const [key, pair] of Object.entries(lines)) drawLine(key, pair);
  if(distanceProposal)for(const [key,pair] of Object.entries(distanceProposal))drawLine(key,pair,true);
  if (points.length) drawings.append(element('circle', {cx:points[0][0],cy:points[0][1],r:Math.max(4,sourceWidth()/180),fill:colors[active]}));
  document.querySelectorAll('[data-tool]').forEach(button => {
    const key = button.dataset.tool;
    button.classList.toggle('active', key === active);
    button.classList.toggle('done', Boolean(lines[key]));
    button.setAttribute('aria-pressed', String(key === active));
    button.querySelector('b').textContent = lines[key] ? '설정됨' : '미설정';
    button.disabled = !ready || calibrationPosting || streamStale;
  });
  $('progress').textContent = `${Object.keys(lines).length} / 6`;
  $('undo').disabled = calibrationPosting || !ready || (!lines[active] && !points.length);
  $('reset').disabled = calibrationPosting || !ready || (!Object.keys(lines).length && !points.length);
  $('save').disabled = !ready || !sourceHash || !Object.keys(lines).length;
  $('analyze').disabled = demoStarting || calibrationPosting || !ready || !sourceHash || !linesComplete();
  $('analyze').title = linesComplete() ? '' : '입퇴장선·입장 방향·대기 시작선·거리선 3개를 모두 정하고 거리선을 고정해야 분석을 시작할 수 있습니다.';
  $('stop-analysis').disabled = !jobBusy || !jobId;
  $('auto-distance').disabled=!ready||demoStarting||(isStream&&!jobBusy)||!lines.queue_start||!lines.boundary||!lines.entry_direction||distanceKeys.some(key=>lines[key]);
  $('apply-proposal').disabled=streamStale||!jobBusy||!(distanceProposal||liveAuto())||calibrationPosting||requestedRevision>appliedRevision;
  $('apply-calibration').disabled=streamStale||!jobBusy||!jobId||!lines.boundary||!lines.entry_direction||calibrationPosting||requestedRevision>appliedRevision;
  $('auto-distance-reverse').disabled=true;
  $('auto-distance-reverse').checked=false;
  $('auto-distance-reverse').title='관측된 대기줄 방향만 사용합니다.';
  $('auto-distance').title=!lines.boundary||!lines.entry_direction||!lines.queue_start?'입퇴장선·입장 방향·대기 시작선을 먼저 지정하세요.':distanceKeys.some(key=>lines[key])?'거리선이 이미 있습니다. 자동 제안을 다시 받으려면 거리선을 지우세요.':'지금 화면 주변 몇 초를 집계 없이 추적해 대기 시작선에 이어 선 사람의 방향으로 거리선을 제안합니다.';
  for (const id of ['demo-loop','distance-mode','distance-5','distance-10','distance-15','include-internal-wait','inside','stalls','average','csv-enabled','csv-restroom','csv-video','csv-capture','csv-time-kind']) $(id).disabled = (jobBusy&&analysisMode) || demoStarting;
  $('import-config').disabled=!ready||!sourceHash||demoStarting||calibrationPosting;
  $('file').disabled=jobBusy||demoStarting;
  $('connect-stream').disabled=jobBusy||demoStarting;
  $('stream-url').disabled=jobBusy||demoStarting;
  if(isStream){$('demo-loop').disabled=true;}
  $('play').disabled = isStream || !ready || jobBusy;
  $('seek').disabled = isStream || !ready || jobBusy || !Number.isFinite(video.duration);
}
function drawLine(key, pair, proposed=false) {
  const [a,b] = pair, scale = Math.max(1,sourceWidth()/900);
  const line = element('line',{x1:a[0],y1:a[1],x2:b[0],y2:b[1],stroke:colors[key],'stroke-width':3*scale});
  if(proposed||autoDistanceKeys.includes(key))line.setAttribute('stroke-dasharray',`${8*scale} ${5*scale}`);
  if (key === 'entry_direction') line.setAttribute('marker-end','url(#arrow)');
  drawings.append(line);
  for (const p of pair) drawings.append(element('circle',{cx:p[0],cy:p[1],r:4*scale,fill:colors[key]}));
  const labelY = Math.max(20*scale, Math.min(sourceHeight()-8*scale, a[1]-10*scale));
  const labelX = Math.max(4*scale, Math.min(sourceWidth()-130*scale, a[0]));
  drawings.append(element('text',{x:labelX,y:labelY,fill:colors[key],'font-size':16*scale,'font-weight':700,'paint-order':'stroke',stroke:'#080d16','stroke-width':4*scale},names[key]+(proposed?' · 미적용 제안':autoDistanceKeys.includes(key)?' · 자동 임의':'')));
}
function clock(t) { if (!Number.isFinite(t)) return '--:--'; return `${Math.floor(t/60).toString().padStart(2,'0')}:${Math.floor(t%60).toString().padStart(2,'0')}`; }
function clearVideo() {
  clearTimeout(pollTimer); latestRow = null; jobId = null; resetMetrics();
  isStream=false;streamStale=false;liveSize=[1,1];livePreviewFrame=null;$('live-preview').hidden=true;$('live-preview').removeAttribute('src');
  ready = false; sourceHash = null; lines = {}; points = []; active = 'boundary';
  demoAttempted=false;distanceProposal=null;proposalBase=null;requestedRevision=0;appliedRevision=0;lastProposalAttempt=-Infinity;
  autoDistanceKeys=[];autoLive=false;previewJob=false;previewKey=null;lastProposalError=null;previewFailed=false;clearTimeout(previewRetryTimer);
  directionHistory=createDirectionHistory();
  video.pause(); video.removeAttribute('src'); video.load();
  if (objectURL) URL.revokeObjectURL(objectURL);
  objectURL = null; video.hidden = true; overlay.setAttribute('hidden',''); $('empty').hidden = false;
  $('play').disabled = true; $('seek').disabled = true; $('seek').value = 0;
  $('resolution').textContent = '영상 대기 중'; $('time').textContent = '00:00 / 00:00';
  $('stage').style.aspectRatio = '16 / 9'; render();
}
$('file').addEventListener('change', async event => {
  const selected = event.target.files[0], token = ++generation;
  clearVideo(); file = selected || null;
  if (!file) return;
  const extension=(file.name.match(/\.[^.]+$/)||[''])[0].toLowerCase();
  if (uploadLimit && !uploadLimit.extensions.includes(extension)) { file = null; message('지원하는 영상 형식: '+uploadLimit.extensions.map(e=>e.slice(1).toUpperCase()).join(', ')+'.'); return; }
  if (uploadLimit && file.size > uploadLimit.max_upload_bytes) { file = null; message('영상은 최대 '+uploadLimit.max_upload_label+'까지 넣을 수 있습니다.'); return; }
  message('영상을 여는 중입니다.');
  objectURL = URL.createObjectURL(file); video.src = objectURL;
  try {
    const hash = await hashFile(selected,share=>{if(token===generation&&share<1)message('영상 식별값 계산 중 '+Math.floor(share*100)+'% · 그동안 기준선을 그릴 수 있습니다.');},()=>token!==generation);
    if (token !== generation || !hash) return;
    sourceHash = hash;
    message('영상이 첫 화면에 멈춰 있습니다. 분석·CSV는 ‘분석 시작’을 눌러야 시작됩니다.');
    registerSource().catch(()=>{});
    render(); restoreRemembered(); resumeJob(); maybeAutoPreview();
  } catch { if (token === generation) message('영상 식별값 생성 실패. 다시 선택해주세요.'); }
});
video.addEventListener('loadedmetadata', () => {
  if(isStream)return;
  if (!file || !sourceWidth() || !sourceHeight()) return;
  ready = true; video.hidden = false; overlay.removeAttribute('hidden'); $('empty').hidden = true;
  $('stage').style.aspectRatio = `${sourceWidth()} / ${sourceHeight()}`;
  overlay.setAttribute('viewBox',`0 0 ${sourceWidth()} ${sourceHeight()}`);
  $('resolution').textContent = `${sourceWidth()} × ${sourceHeight()}`;
  $('play').disabled = false; $('seek').disabled = !Number.isFinite(video.duration);
  $('seek').max = Number.isFinite(video.duration) ? video.duration : 1;
  $('time').textContent = `00:00 / ${clock(video.duration)}`;
  video.pause();
  message('영상이 첫 화면에 멈춰 있습니다. 분석·CSV는 ‘분석 시작’을 눌러야 시작됩니다. 입퇴장 판별선을 그리세요.'); render(); restoreRemembered(); resumeJob(); maybeAutoPreview();
});
video.addEventListener('error', () => {
  if (!file||isStream) return;
  ready = false; render(); $('play').disabled = true; $('seek').disabled = true;
  message('재생할 수 없는 영상입니다. 브라우저가 지원하는 MP4(H.264) 또는 WebM을 선택하세요.');
});
document.querySelectorAll('[data-tool]').forEach(button => button.addEventListener('click', () => {
  active = button.dataset.tool; points = []; video.pause();
  message(`${names[active]}: ${active === 'entry_direction' ? '외부 지점, 내부 지점 순으로' : '시작점과 끝점을'} 누르세요.`); render();
}));
overlay.addEventListener('pointerdown', event => {
  if (!ready || streamStale || calibrationPosting || (event.pointerType === 'mouse' && event.button !== 0)) return;
  video.pause();
  const rect = overlay.getBoundingClientRect();
  const point = [Math.round(Math.max(0,Math.min(sourceWidth(),(event.clientX-rect.left)/rect.width*sourceWidth()))),Math.round(Math.max(0,Math.min(sourceHeight(),(event.clientY-rect.top)/rect.height*sourceHeight())))];
  if (points.length && Math.hypot(point[0]-points[0][0],point[1]-points[0][1]) < Math.max(2,sourceWidth()/300)) { message('두 점을 조금 더 떨어뜨려 지정하세요.'); return; }
  points.push(point);
  if (points.length === 2) { lines[active] = points; autoDistanceKeys=autoDistanceKeys.filter(key=>key!==active); points = []; message(`${names[active]} 설정 완료. 다른 항목을 선택하세요.`); }
  else message('끝점을 누르세요. Esc 키로 취소할 수 있습니다.');
  distanceProposal=null;proposalBase=null;render(); remember();
  if(!points.length&&jobBusy)applyCurrentCalibration();
  if(!points.length)maybeAutoPreview();
});
$('undo').addEventListener('click', () => { delete lines[active]; autoDistanceKeys=autoDistanceKeys.filter(key=>key!==active); points = [];distanceProposal=null;proposalBase=null; updateDistanceLabels(); remember(); message(`${names[active]}을 지웠습니다.`);if(jobBusy)applyCurrentCalibration(); });
$('reset').addEventListener('click', () => { lines = {}; autoDistanceKeys=[]; points = []; updateDistanceLabels(); remember(); message('모든 선을 초기화했습니다.');distanceProposal=null;proposalBase=null;if(jobBusy)applyCurrentCalibration(); });
$('auto-distance').addEventListener('click',()=>jobBusy?maybePropose(true):startPreview(true));

document.addEventListener('keydown', event => { if (event.key === 'Escape') { points = []; render(); } });
$('play').addEventListener('click', async () => { try { if (video.paused) { points = []; render(); await video.play(); } else video.pause(); } catch { message('영상 재생에 실패했습니다.'); } });
video.addEventListener('play', () => { $('play').textContent = '일시정지'; });
video.addEventListener('pause', () => { $('play').textContent = '재생'; });
video.addEventListener('timeupdate', () => { $('seek').value = video.currentTime; $('time').textContent = `${clock(video.currentTime)} / ${clock(video.duration)}`; });
$('seek').addEventListener('input', () => { video.pause(); video.currentTime = Number($('seek').value); retryPreviewSoon(); });
video.addEventListener('pause', () => { if(!jobBusy) retryPreviewSoon(); });
function retryPreviewSoon(){
  // After a failed automatic attempt, another scene the user stops on is tried without a button.
  if(!previewFailed||jobBusy||isStream)return;
  clearTimeout(previewRetryTimer);
  previewRetryTimer=setTimeout(()=>{if(previewFailed&&!jobBusy&&!video.seeking){previewKey=null;maybeAutoPreview();}},800);
}
function numberValue(id, min) {
  const input = $(id); if (!input.value.trim()) return null;
  const value = Number(input.value);
  if (!Number.isInteger(value) || value < min) { input.focus(); throw new Error(`${input.closest('label').firstChild.textContent.trim()}: ${min} 이상의 정수를 입력하세요.`); }
  return value;
}
$('save').addEventListener('click', () => {
  if (!ready || !sourceHash || !Object.keys(lines).length) return;
  try {
    const draft = makeDraft(); remember();
    const url = URL.createObjectURL(new Blob([JSON.stringify(draft,null,2)],{type:'application/json'}));
    const anchor = document.createElement('a'); anchor.href = url; anchor.download = 'camera_calibration_draft.json'; anchor.click();
    setTimeout(() => URL.revokeObjectURL(url),1000);
    message('다음 분석에 다시 사용할 설정 JSON을 저장했습니다. 실행 중 기준선은 다음 처리 프레임부터 반영됩니다.');
  } catch (error) { message(error.message); }
});
$('distance-mode').addEventListener('change',()=>{updateDistanceLabels();remember();});
distanceKeys.forEach(key=>$('distance-'+key).addEventListener('input',()=>{updateDistanceLabels();remember();}));
['inside','stalls','average'].forEach(id=>$(id).addEventListener('change',remember));
$('import-config').addEventListener('change',async event=>{
  const input=event.currentTarget,selected=input.files[0],token=generation;
  if(!selected)return;
  try {
    if(selected.size>1024*1024)throw new Error('설정 파일은 1MB 이하여야 합니다.');
    const draft=JSON.parse(await selected.text());
    if(token!==generation)throw new Error('영상이 변경됐습니다. 다시 불러와주세요.');
    restoreDraft(draft);
  } catch(error){message(error.message);} finally {input.value='';}
});
function resetMetrics() {
  for (const id of ['metric-tracks','metric-crossings','metric-inside','metric-queue','metric-wait','metric-source-time']) $(id).textContent='—';
  $('job-state').textContent='대기';$('distance-result').textContent='거리별 관측 인원: 미산정';$('analysis-reason').textContent='';
  $('tracked-boxes').replaceChildren();$('retry-analysis').hidden=true;
  $('csv-files').replaceChildren();$('csv-download').hidden=true;$('csv-status').textContent=$('csv-enabled').checked?'CSV 자동 저장: 분석 시작 시 생성':'CSV 자동 저장: 꺼짐';
}
// CSV session metadata is fixed for a job; the server rejects changes mid-session.
let csvSession=null;
function csvOptions() {
  if(jobBusy&&csvSession)return JSON.parse(JSON.stringify(csvSession));
  const capture=$('csv-capture').value;
  // Empty fields get defaults so pressing start always creates the CSV.
  const stem=(file?.name||'').replace(/\.[^.]+$/,'').replace(/[^\w.-]+/g,'_').replace(/^[^A-Za-z0-9_]+/,'').slice(0,128)||'VIDEO';
  const now=new Date(Date.now()+9*3600e3).toISOString().slice(0,19);
  return {enabled:$('csv-enabled').checked,restroom_id:$('csv-restroom').value.trim()||'TOILET_A',video_id:$('csv-video').value.trim()||stem,capture_start:(capture||now)+'+09:00',capture_time_kind:$('csv-time-kind').value};
}
function showCsvFiles(state) {
  $('csv-files').replaceChildren();
  const files=state.csv_files||[];
  $('csv-status').textContent=files.length?'CSV: 1분 구간 누적 저장 · 파일당 최대 60개 분 구간':($('csv-enabled').checked?'CSV: 첫 60초 기록을 기다리는 중입니다. 중지 시 부분구간 저장.':'CSV 자동 저장: 꺼짐');
  const latest=files[files.length-1],done=['stopped','completed','failed'].includes(state.status);
  $('csv-download').hidden=!latest;
  if(latest){$('csv-download').href='/api/jobs/'+state.id+'/csv/'+encodeURIComponent(latest.name)+'?v='+latest.bytes;$('csv-download').download=latest.name;$('csv-download').textContent=done?'CSV 다운로드 (완성본)':'CSV 다운로드 (누적본)';
    const rows=files.reduce((sum,file)=>sum+(Number.isInteger(file.rows)?file.rows:0),0);
    $('csv-status').textContent=done?'CSV 완성: 영상 종료·중지 시 남은 구간을 부분구간으로 저장했습니다. ('+rows+'행)':
      rows?'CSV 누적 저장 중 · '+rows+'행 · 60초마다 한 행 추가 (파일당 최대 60개 분 구간)':'CSV: 아직 끝난 1분 구간이 없어 컬럼만 있습니다. 영상이 끝나거나 중지하면 부분구간 행이 저장됩니다.';}
  if(files.length<2)return; // More than an hour: every hourly file stays downloadable.
  for(const file of files){const link=document.createElement('a');link.href='/api/jobs/'+state.id+'/csv/'+encodeURIComponent(file.name);link.textContent=file.name;link.download=file.name;$('csv-files').append(link);}
}
function metric(value, suffix='') { return Number.isFinite(value) ? value+suffix : '미산정'; }
async function api(path,body) {
  const response=await fetch(path,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  let data;
  try {data=await response.json();} catch {throw new Error('분석 서버에 연결할 수 없습니다. 서버를 다시 실행해주세요.');}
  if(!response.ok){const error=new Error(data.error||'분석 요청 실패');error.status=response.status;throw error;}
  return data;
}
function showBoxes() {
  const group=$('tracked-boxes');group.replaceChildren();
  if(!latestRow || (!isStream&&Math.abs(video.currentTime-(latestRow.media_time_s??latestRow.time_s))>.1)){$('metric-tracks').textContent='—';return;}
  const people=queueDisplayPeople(latestRow);
  $('metric-tracks').textContent=people===null?'미산정':people.length+'명';
  if(people===null)return;
  const scale=Math.max(1,sourceWidth()/900);
  for(const person of people) {
    const [x1,y1,x2,y2]=person.xyxy;
    const confirmed=person.queue_display_state==='confirmed',color=confirmed?'#45d9bb':'#ffcb6b';
    group.append(element('rect',{x:x1,y:y1,width:x2-x1,height:y2-y1,fill:'none',stroke:color,'stroke-width':2*scale,'data-track-id':person.id}));
    group.append(element('circle',{cx:(x1+x2)/2,cy:y2,r:4*scale,fill:'#7daeff'}));
    group.append(element('text',{x:x1,y:Math.max(18*scale,y1-5*scale),fill:color,'font-size':14*scale,'paint-order':'stroke',stroke:'#080d16','stroke-width':3*scale},(confirmed?'대기 ID ':'대기 추정 ID ')+person.id));
  }
}
function showAnalysis(state) {
  const labels={starting:'추적 준비 중',running:'실시간 분석 중',stopping:'중지 중',stopped:'분석 중지',completed:'분석 종료',failed:'실패'};
  $('job-state').textContent=(!analysisMode&&state.status==='running')?(previewJob?'거리선 계산용 짧은 추적 중 (집계·CSV 없음)':'선 설정용 추적 중 (집계·CSV 없음)'):(labels[state.status]||state.status);
  showCsvFiles(state);
  streamStale=isStream&&(Boolean(state.error)||state.source_health==='stale');
  if(streamStale){
    for(const id of ['metric-tracks','metric-crossings','metric-inside','metric-queue','metric-wait','metric-source-time'])$(id).textContent='미산정';
    $('distance-result').textContent='거리별 관측 인원: 미산정 · 영상 수신 중단';
    $('analysis-reason').textContent=state.error||'새 영상이 3초 이상 도착하지 않았습니다. 마지막 결과를 현재값으로 표시하지 않습니다.';
    $('demo-state').textContent=state.error?'CCTV 연결 끊김 · 주소와 네트워크를 확인하고 다시 연결하세요.':'CCTV 영상 수신 지연 · 현재값 미산정';
    if(!state.error)$('job-state').textContent='영상 수신 지연';
    $('live-preview').hidden=true;$('tracked-boxes').replaceChildren();distanceProposal=null;proposalBase=null;return;
  }
  if(state.error){$('analysis-reason').textContent=state.error;return;}
  if(isStream&&state.preview){
    const preview=state.preview,first=!ready;
    if(ready&&JSON.stringify(liveSize)!==JSON.stringify(preview.reference_size)){ready=false;message('영상 해상도가 변경됐습니다. 다시 연결하고 기준선을 확인하세요.');return;}
    liveSize=preview.reference_size;ready=true;
    $('stage').style.aspectRatio=liveSize.join(' / ');overlay.setAttribute('viewBox',`0 0 ${liveSize[0]} ${liveSize[1]}`);
    $('resolution').textContent=liveSize.join(' × ');$('empty').hidden=true;overlay.removeAttribute('hidden');
    if(livePreviewFrame!==preview.row.frame){
      livePreviewFrame=preview.row.frame;const token=generation,displayRow=preview.row;
      $('live-preview').onload=()=>{if(token!==generation||!isStream||streamStale)return;latestRow=displayRow;$('live-preview').hidden=false;showBoxes();};
      $('live-preview').src='data:image/jpeg;base64,'+preview.jpeg_base64;
    }
    if(first){message('CCTV 연결됨. 입퇴장선·방향·대기 시작선을 지정하세요.');restoreRemembered();}
  }
  if(!state.latest)return;
  latestRow=state.latest;
  // Sparse display polling cannot decide whether the head of a queue existed.
  if(!applySourceDirectionHistory(directionHistory,state.direction_history))directionHistory=createDirectionHistory();
  const runtime=latestRow.analysis?.runtime_calibration;
  requestedRevision=state.requested_calibration_revision??requestedRevision;appliedRevision=runtime?.revision??0;
  $('calibration-state').textContent=!analysisMode?(Object.keys(lines).length?'기준선 저장됨 · ‘분석 시작’을 눌러야 적용·집계됩니다.':'선 설정용 추적 중 · 기준선을 지정하세요.'):runtime?.error?'설정 적용 오류: '+runtime.error:requestedRevision>appliedRevision?'설정 '+requestedRevision+' 적용 대기':'설정 '+appliedRevision+' 적용됨'+(runtime?.applied_at_s!=null?' · 분석 '+runtime.applied_at_s.toFixed(2)+'초부터':'');
  $('demo-state').textContent=isStream?(jobBusy?'CCTV 연결됨 · 실시간 분석 중':'CCTV 분석 종료'):'실시간 분석 · '+((latestRow.loop_index||0)+1)+'회차 · '+(jobBusy?'추적 유지 중':'분석 종료');
  maybePropose();
  const analysis=latestRow.analysis||{},snapshot=analysis.snapshot||{};
  // Entry/exit counting is not reported until validated (rules.entry_exit_counting_enabled).
  const entryExit=snapshot.entry_exit_display==='enabled';
  $('metric-crossings').textContent=entryExit?metric(snapshot.entries):'미측정';
  $('metric-inside').textContent=entryExit?metric(snapshot.inside_estimate,'명'):'미측정';
  const minimumQueue=analysis.queue_estimate?.candidate_people;
  $('metric-queue').textContent=Number.isFinite(snapshot.queue_people_estimate)?metric(snapshot.queue_people_estimate,'명'):
    Number.isInteger(minimumQueue)&&analysis.queue_estimate?.status==='collecting_evidence'?'최소 '+minimumQueue+'명':metric(null);
  $('metric-wait').textContent=(snapshot.expected_wait_label&&snapshot.expected_wait_label!=='미산정'&&analysis.wait_estimate?.provisional?snapshot.expected_wait_label+' · 확인 중':snapshot.expected_wait_label) || (Number.isFinite(snapshot.expected_wait_s)?(snapshot.expected_wait_s/60).toFixed(1)+'분':'미산정');
  if($('metric-wait').textContent==='미산정'&&analysis.queue_estimate?.status==='collecting_evidence')$('metric-wait').textContent='대기자 확인 중';
  $('metric-source-time').textContent=isStream?'연결 후 '+Number(latestRow.time_s).toFixed(2)+'초':Number(latestRow.media_time_s??latestRow.time_s).toFixed(2)+'초 · '+((latestRow.loop_index||0)+1)+'회차';
  const distance=analysis.distance_occupancy||{};
  $('distance-result').textContent=distance.status==='observed_only'?`거리별 관측 인원 (${distance.distance_mode==='user_defined'?'사용자 지정 거리':'실측 입력 거리'}): `+distance.bands.map(b=>`${b.from_m}–${b.to_m}m ${b.observed_people}명`).join(' · '):'거리별 관측 인원: 미산정 (대기 시작선·거리선 설정을 확인하세요)';
  const congestion=analysis.queue_congestion;
  if(congestion)$('distance-result').textContent+=` · 대기줄 혼잡도: ${congestion.label}${congestion.at_or_beyond_max?' ('+congestion.limit_m+'m 이상'+(congestion.distance_mode==='user_defined'?' · 임의 기준':'')+')':''}`;
  if(!analysisMode){
    // Before every line is set this is only tracking for drawing lines: no counts, no CSV.
    $('demo-state').textContent=previewJob?'거리선 자동 산정용 짧은 추적 중 · 집계·CSV 없음':(isStream?'CCTV 연결됨 · ':'')+'선 설정용 추적 중 · 기준선 6개를 정하고 분석 시작을 누르세요';
    for(const id of ['metric-crossings','metric-inside','metric-queue','metric-wait'])$(id).textContent='분석 전';
    $('distance-result').textContent='거리별 관측 인원: 분석 시작 전';
  }
  const reasons=[];
  if(analysis.calibration?.distance_setting?.auto_generated_lines?.length)reasons.push('자동 임의 거리선 사용: 표시된 미터값은 실측값이 아닙니다.');
  const crossing=analysis.crossing_diagnostics;
  if(crossing&&entryExit){
    reasons.push('입퇴장 기준: 내부 추적의 상자 하단 중앙. 파란 점은 표시된 대기자에만 그립니다.');
    const held=[];
    if(crossing.unconfirmed_origin)held.push('통과 전 관측 부족 '+crossing.unconfirmed_origin+'건');
    if(crossing.unconfirmed_destination)held.push('통과 후 확인 부족 '+crossing.unconfirmed_destination+'건');
    if(crossing.interrupted_by_source_reset)held.push('장면·프레임 단절 '+crossing.interrupted_by_source_reset+'건');
    if(crossing.pending)held.push('확인 중 '+crossing.pending+'건');
    if(held.length)reasons.push('입퇴장 보류: '+held.join(', ')+'.');
    if(crossing.suppressed_boundary_jitter)reasons.push('경계 부근 미확정·반복 통과 제외 '+crossing.suppressed_boundary_jitter+'회(출발 방향 미확정 포함).');
    if(crossing.short_gap_crossings)reasons.push('입퇴장 '+crossing.short_gap_crossings+'건은 짧은 동일 ID 가림 전후 위치로 추정했습니다.');
  }
  if(/must cross|too short/.test(analysis.runtime_calibration?.entry_exit_issue||''))reasons.push('입장 방향 화살표가 입퇴장선을 가로지르지 않아 입퇴장 기준만 제외하고 대기 분석은 계속합니다.');
  if(snapshot.counts_complete===false)reasons.push('추적 연속성 손실: 집계가 불완전할 수 있습니다.');
  if(analysis.queue_estimate?.status==='collecting_evidence')reasons.push('대기 후보의 연속 체류 근거를 수집 중입니다.'+(minimumQueue>0?' 대기인원은 확인된 후보의 하한이며 총인원이 아닙니다.':''));
  if(analysis.wait_estimate?.missing?.length)reasons.push('대기시간 미산정: '+analysis.wait_estimate.missing.map(k=>({available_stalls:'칸 수',average_stall_use_s:'평균 이용시간',known_inside_count:'초기 내부 인원·연속 집계',stable_queue_evidence:'거리선·안정된 대기 관측'}[k]||k)).join(', '));
  if(analysis.wait_estimate?.method==='distance_bands')reasons.push('대기시간: 거리 구간 기준 · 내부 인원 반영 OFF.'+(analysis.wait_estimate.distance_mode==='user_defined'?' 임의 거리 기준의 추정입니다.':''));
  if(analysis.wait_estimate?.status==='assumption_based_estimate')reasons.push('대기시간은 사용자 입력과 대기 후보에 근거한 추정입니다.');
  $('analysis-reason').textContent=reasons.join(' ');
  if(isStream){$('time').textContent='LIVE · '+clock(latestRow.time_s);return;}
  video.pause();
  // The distance-line preview tracks in the background: the frame on screen stays still.
  if(previewJob)return;
  if(Math.abs(video.currentTime-(latestRow.media_time_s??latestRow.time_s))>.03)video.currentTime=latestRow.media_time_s??latestRow.time_s;
  showBoxes();
}
async function pollJob() {
  if(!jobId)return;
  const requested=jobId;
  try {
    const state=await api('/api/jobs/'+requested);
    if(jobId!==requested)return;
    pollFailures=0;$('retry-analysis').hidden=true;
    jobBusy=['starting','running','stopping'].includes(state.status);showAnalysis(state);render();
    if(previewJob&&!jobBusy){finishPreview(state);return;}
    if(jobBusy)pollTimer=setTimeout(pollJob,200);
  } catch(error) {
    if(jobId!==requested)return;
    $('analysis-reason').textContent=error.message;
    if(error.status===404){jobId=null;jobBusy=false;previewJob=false;demoAttempted=false;try{sessionStorage.removeItem('queue-model-job');}catch{}$('job-state').textContent='작업 없음';render();return;}
    if(++pollFailures<3)pollTimer=setTimeout(pollJob,1000);
    else {$('retry-analysis').hidden=false;$('job-state').textContent='연결 끊김';}
  }
}
function resumeJob() {
  if(!ready||!sourceHash||jobId)return;
  try {const saved=JSON.parse(sessionStorage.getItem('queue-model-job')||'null');if(saved?.preview){sessionStorage.removeItem('queue-model-job');api('/api/jobs/'+saved.id+'/stop',{}).catch(()=>{});return;}if(saved?.sourceHash===sourceHash&&saved.demonstration){jobId=saved.id;csvSession=saved.csv||null;analysisMode=Boolean(saved.analysis);jobBusy=true;demoAttempted=true;render();pollJob();}} catch {}
}
$('analyze').addEventListener('click',()=>isStream?startStream(true):startDemo(true));
async function stopAndWait(){
  // One model job at a time: the line-setup run ends before the analysis starts.
  previewJob=false;
  if(!jobId||!jobBusy)return;
  const old=jobId;clearTimeout(pollTimer);
  try{await api('/api/jobs/'+old+'/stop',{});}catch{}
  for(let i=0;i<150;i++){
    try{const state=await api('/api/jobs/'+old);if(!['starting','running','stopping'].includes(state.status))break;}catch{break;}
    await new Promise(resolve=>setTimeout(resolve,200));
  }
  jobBusy=false;jobId=null;
}
$('stop-analysis').addEventListener('click',async()=>{
  if(!jobId)return;
  try {await api('/api/jobs/'+jobId+'/stop',{});$('job-state').textContent='중지 요청됨';} catch(error){$('analysis-reason').textContent=error.message;}
});
$('retry-analysis').addEventListener('click',()=>{pollFailures=0;clearTimeout(pollTimer);pollJob();});
video.addEventListener('seeked',()=>{if(!previewJob)showBoxes();});
video.addEventListener('timeupdate',()=>{if(!previewJob)showBoxes();});
['csv-enabled','csv-restroom','csv-video','csv-capture','csv-time-kind'].forEach(id=>$(id).addEventListener('change',remember));
updateDistanceLabels();

function updateWaitMode() {
  const enabled=$('include-internal-wait').checked;
  $('internal-wait-fields').hidden=!enabled;
  $('wait-mode-note').textContent=enabled?'ON: 내부 인원·칸 수·평균 이용시간으로 계산합니다. 값이 없거나 관측이 불확실하면 미산정입니다.':'OFF: 거리 기준 · 5분 미만 / 5분 이상 / 10분 이상 / 15분 이상. 내부 기준값 없이 분석합니다.';
}
$('include-internal-wait').addEventListener('change',()=>{updateWaitMode();remember();});
updateWaitMode();

function proposalFingerprint() {
  return JSON.stringify([lines.boundary,lines.entry_direction,lines.queue_start,distanceKeys.map(key=>$('distance-'+key).value)]);
}
function maybePropose(force=false) {
  // A button press always answers visibly; background refreshes stay quiet.
  const tell=text=>{$('proposal-status').textContent=text;if(force)message(text);};
  if(!jobBusy||!ready||streamStale){if(force)tell('분석이 실행 중일 때만 거리선을 제안할 수 있습니다.');return;}
  if(distanceKeys.some(key=>lines[key])&&!liveAuto()){autoLive=false;tell('거리선 고정됨 · 자동 이동하지 않습니다.');return;}
  if(!lines.boundary||!lines.entry_direction||!lines.queue_start){tell('추적 중입니다. 입퇴장선·입장 방향·대기 시작선을 지정하세요.');return;}
  const fingerprint=proposalFingerprint();
  // Until applied, a proposal is refreshed only when a longer chain supports it.
  if(points.length){if(force)tell('그리던 선이 완성되지 않았습니다. 끝점을 찍거나 다시 그린 뒤 눌러 주세요.');return;}
  if(!force&&(directionHistory.time??0)-lastProposalAttempt<1)return;
  lastProposalAttempt=directionHistory.time??0;
  const kept=distanceProposal&&proposalBase===fingerprint;
  try {
    const size=[sourceWidth(),sourceHeight()],values=distanceSetting().values,histories=[...directionHistory.tracks.values()],now=directionHistory.time??0;
    if(force&&!histories.length)throw new Error('아직 추적 기록이 없습니다. 영상이 재생되며 사람이 잡힌 뒤 다시 눌러 주세요.');
    const base={boundary:lines.boundary,entry_direction:lines.entry_direction,queue_start:lines.queue_start};
    const initial=initialQueueDirection(base,histories,now,['5','10','15'].map(k=>values[k]),1.7,size);
    if((kept||liveAuto())&&!force&&initial.people<Math.max(proposalSupport+2,1.25*proposalSupport))return;
    const proposal=suggestAutomaticDistanceLines(size,base,values,false,initial);
    // Count right away with the provisional lines so queue and wait are shown;
    // the user fixes them with apply.
    Object.assign(lines,JSON.parse(JSON.stringify(proposal)));autoDistanceKeys=[...distanceKeys];autoLive=true;lastProposalError=null;
    distanceProposal=null;proposalBase=fingerprint;proposalSupport=initial.people;$('distance-mode').value='user_defined';updateDistanceLabels();remember();
    $('proposal-status').textContent='임시 자동 거리선으로 집계 중 · 시작선에서 이어진 '+initial.people+'명 기준(키 1.7m 가정, 원근 반영, 실측 아님). 더 긴 줄이 보이면 갱신되며 ‘제안 적용’을 누르면 고정됩니다.';render();applyCurrentCalibration();
  } catch(error) {
    lastProposalError=error.message;
    if(!force&&(kept||liveAuto()))return;
    if(!(kept||liveAuto())){distanceProposal=null;proposalBase=null;proposalSupport=0;}
    tell('거리선 제안 보류 · '+error.message);
  }
}async function applyCurrentCalibration() {
  // Before '분석 시작' the lines (drawn or auto-restored) stay in the page only:
  // the running line-setup job never receives them, so nothing is counted and no CSV starts.
  if(!analysisMode){remember();$('calibration-state').textContent='기준선 저장됨 · ‘분석 시작’을 눌러야 적용·집계됩니다.';render();return;}
  if(!jobBusy||!jobId||streamStale)return;
  if(calibrationPosting){applyQueued=true;return;}
  calibrationPosting=true;render();
  try {
    const result=await api('/api/jobs/'+jobId+'/calibration',{calibration:makeDraft(),expected_revision:requestedRevision});
    requestedRevision=result.requested_revision;$('calibration-state').textContent='설정 '+requestedRevision+' 적용 대기 · 추적은 계속됩니다.';remember();
  } catch(error){message('설정 적용 실패: '+error.message);}
  finally {calibrationPosting=false;render();if(applyQueued){applyQueued=false;applyCurrentCalibration();}}
}
$('apply-calibration').addEventListener('click',applyCurrentCalibration);
$('apply-proposal').addEventListener('click',async()=>{
  if(liveAuto()){autoLive=false;remember();$('proposal-status').textContent='거리선 고정됨 · 자동 이동하지 않습니다.';render();return;}
  if(!distanceProposal||proposalBase!==proposalFingerprint()){distanceProposal=null;maybePropose(true);return;}
  Object.assign(lines,JSON.parse(JSON.stringify(distanceProposal)));autoDistanceKeys=[...distanceKeys];
  distanceProposal=null;proposalBase=null;points=[];$('distance-mode').value='user_defined';updateDistanceLabels();remember();
  await applyCurrentCalibration();
});
let registration=null;
function registerSource(){
  // One upload per video, shared by the automatic preview and 분석 시작; a failed one is retried.
  const hash=sourceHash,selected=file;
  if(registration?.hash===hash)return registration.promise;
  const promise=(async()=>{
    const known=await api('/api/sources/'+hash);
    if(known.registered)return;
    const upload=await fetch('/api/sources/upload',{method:'POST',headers:{'Content-Type':'application/octet-stream','X-Video-Sha256':hash,'X-Video-Name':encodeURIComponent(selected.name)},body:selected});
    const result=await upload.json();if(!upload.ok)throw new Error(result.error||'영상 전달 실패');
  })();
  registration={hash,promise};
  promise.catch(()=>{if(registration?.promise===promise)registration=null;});
  return promise;
}
function previewFingerprint(){return JSON.stringify([sourceHash,lines.boundary,lines.entry_direction,lines.queue_start,distanceKeys.map(key=>$('distance-'+key).value)]);}
function maybeAutoPreview(){
  // Shown without a button once the three base lines are set; tried once per set of lines.
  if(isStream||!ready||!sourceHash||jobBusy||demoStarting||!lines.boundary||!lines.entry_direction||!lines.queue_start||distanceKeys.some(key=>lines[key]))return;
  const key=previewFingerprint();
  if(previewKey===key)return;
  previewKey=key;startPreview(false);
}
async function startPreview(force){
  if(isStream||!ready||!sourceHash||jobBusy||demoStarting)return;
  if(!lines.boundary||!lines.entry_direction||!lines.queue_start){message('입퇴장선·입장 방향·대기 시작선을 먼저 지정하세요.');return;}
  if(distanceKeys.some(key=>lines[key])){message('거리선이 이미 있습니다. 자동 제안을 다시 받으려면 거리선을 지우세요.');return;}
  previewKey=previewFingerprint();
  const token=generation;demoStarting=true;previewFailed=false;render();
  try{
    $('proposal-status').textContent='5/10/15m 거리선 자동 산정 준비 중 · 영상을 로컬 분석 서버로 전달하는 중입니다.';
    await registerSource();
    if(token!==generation)return;
    // The window ends just after the frame on screen, so the people standing there decide the lines.
    const origin=Number.isFinite(video.currentTime)?video.currentTime:0,duration=Number.isFinite(video.duration)?video.duration:origin+PREVIEW_TAIL_S;
    const end=Math.min(duration,Math.max(origin,Math.min(PREVIEW_LEAD_S,duration))+PREVIEW_TAIL_S),start=Math.max(0,end-PREVIEW_LEAD_S-PREVIEW_TAIL_S);
    const calibration=makeDraft();calibration.lines={};calibration.distance_setting.auto_generated_lines=[];calibration.csv_export={enabled:false};
    const request={calibration,max_seconds:end,demonstration:true,loop:false,...(start>0?{start_seconds:start}:{})};
    let job;
    // A preview left over from a page reload is being stopped; wait for it briefly.
    for(let attempt=0;;attempt++){
      try{job=await api('/api/jobs',request);break;}
      catch(error){if(attempt>=10||!/already running/.test(error.message))throw error;await new Promise(resolve=>setTimeout(resolve,500));if(token!==generation)return;}
    }
    jobId=job.id;jobBusy=true;previewJob=true;previewOrigin=origin;analysisMode=false;requestedRevision=0;appliedRevision=0;latestRow=null;resetMetrics();
    directionHistory=createDirectionHistory();distanceProposal=null;lastProposalAttempt=-Infinity;lastProposalError=null;pollFailures=0;
    try{sessionStorage.setItem('queue-model-job',JSON.stringify({id:jobId,sourceHash,demonstration:true,preview:true}));}catch{}
    $('proposal-status').textContent='5/10/15m 거리선 자동 산정 중 · 화면은 멈춘 채 '+clock(start)+'–'+clock(end)+' 구간을 뒤에서 집계 없이 추적합니다.';
    message('거리선 자동 산정을 위해 짧은 구간만 추적합니다. 분석·CSV는 시작되지 않습니다.');pollJob();
  }catch(error){previewKey=null;previewFailed=true;message('거리선 자동 산정을 시작하지 못했습니다 · '+error.message);$('proposal-status').textContent='자동 산정 실패 · '+error.message;}
  finally{demoStarting=false;render();}
}
function finishPreview(state){
  previewJob=false;jobId=null;latestRow=null;
  try{sessionStorage.removeItem('queue-model-job');}catch{}
  if(liveAuto()){
    // The automatic lines are kept as they are; drawing over them replaces them.
    autoLive=false;remember();
    const text='5/10/15m 자동 거리선을 표시했습니다 (키 1.7m 가정·원근 반영, 실측 아님). 맞지 않으면 거리선을 지우고 직접 그리거나 다른 장면에서 ‘임의 거리선 자동 제안’을 누르세요.';
    $('proposal-status').textContent=text;message(text);
  } else {
    const reason=state.status==='failed'?(state.error||'추적 실패'):lastProposalError||'추적 구간에서 대기 인원을 찾지 못했습니다.';
    previewFailed=true;
    const text='5/10/15m 자동 산정 실패 · '+reason+' 대기 시작선에 2명 이상 서 있는 장면으로 옮기면 자동으로 다시 산정합니다. 거리선을 직접 그려도 됩니다.';
    $('proposal-status').textContent=text;message(text);
  }
  $('tracked-boxes').replaceChildren();$('job-state').textContent='대기';
  $('demo-state').textContent='분석 전 · 기준선 6개가 정해지면 ‘분석 시작’을 누르세요 (집계·CSV 없음)';
  if(Number.isFinite(previewOrigin))video.currentTime=previewOrigin;
  render();
}

$('connect-stream').addEventListener('click',()=>startStream(false));
async function startStream(full=false){
  if(demoStarting||(jobBusy&&!full))return;
  if(full&&!linesComplete()){message('기준선 6개를 모두 정하고 거리선을 고정한 뒤 분석을 시작하세요.');return;}
  if(full){
    // A live stream has no beginning to rewind to: the CSV starts once the
    // complete lines are applied to the running connection.
    analysisMode=true;await applyCurrentCalibration();message('분석을 시작했습니다. 기준선이 적용된 시점부터 CSV를 기록합니다.');render();return;
  }
  const address=$('stream-url').value.trim();
  if(!/^rtsps?:\/\/|^https?:\/\//i.test(address)){message('RTSP·RTSPS·HTTP(S) 영상 주소를 입력하세요.');return;}
  ++generation;clearVideo();isStream=true;file={name:'CCTV'};demoStarting=true;render();
  try{
    csvSession=null;const calibration=makeDraft();csvSession=calibration.csv_export;calibration.lines={};calibration.distance_setting.auto_generated_lines=[];analysisMode=false;
    const job=await api('/api/streams',{url:address,calibration});
    jobId=job.id;sourceHash=job.source_key;jobBusy=true;demoAttempted=true;pollFailures=0;
    try{sessionStorage.setItem('queue-live-job',JSON.stringify({id:jobId,sourceHash}));}catch{}
    message('CCTV 연결 중입니다. 첫 영상이 도착하면 기준선을 설정할 수 있습니다.');pollJob();
  }catch(error){jobBusy=false;message(error.message);$('analysis-reason').textContent=error.message;}
  finally{demoStarting=false;render();}
}
async function resumeLiveJob(){
  const token=generation;
  try{
    const saved=JSON.parse(sessionStorage.getItem('queue-live-job')||'null');if(!saved)return;
    const state=await api('/api/jobs/'+saved.id);
    if(token!==generation||file||jobBusy)return;
    if(state.source_type!=='stream'||!['starting','running','stopping'].includes(state.status)){sessionStorage.removeItem('queue-live-job');return;}
    isStream=true;file={name:'CCTV'};sourceHash=saved.sourceHash;jobId=saved.id;jobBusy=true;demoAttempted=true;
    render();pollJob();
  }catch{try{sessionStorage.removeItem('queue-live-job');}catch{}}
}
async function startDemo(full=false){
  if(demoStarting||!ready||!sourceHash||(jobBusy&&!full))return;
  if(full&&!linesComplete()){message('기준선 6개를 모두 정하고 거리선을 고정한 뒤 분석을 시작하세요.');return;}
  demoStarting=true;demoAttempted=true;render();const token=generation;
  try {
    if(full)await stopAndWait();
    await registerSource();
    if(token!==generation)return;
    csvSession=null;const initial=makeDraft();
    if(full)csvSession=initial.csv_export;
    else {initial.lines={};initial.distance_setting.auto_generated_lines=[];initial.csv_export={enabled:false};}
    if(full&&initial.csv_export.enabled&&(!initial.csv_export.restroom_id||!initial.csv_export.video_id||!initial.csv_export.capture_start))throw new Error('CSV 저장 정보와 촬영 시작시각을 입력하세요.');
    if(full&&$('demo-loop').checked&&initial.csv_export.enabled&&initial.csv_export.capture_time_kind!=='virtual')throw new Error('반복 재생 CSV는 모의 시각을 선택하세요.');
    const job=await api('/api/jobs',{calibration:initial,max_seconds:null,demonstration:true,loop:$('demo-loop').checked});
    jobId=job.id;jobBusy=true;analysisMode=full;requestedRevision=0;appliedRevision=0;latestRow=null;resetMetrics();
    directionHistory=createDirectionHistory();distanceProposal=null;lastProposalAttempt=-Infinity;pollFailures=0;
    try{sessionStorage.setItem('queue-model-job',JSON.stringify({id:jobId,sourceHash,demonstration:true,csv:csvSession,analysis:full}));}catch{}
    if(!full&&Object.keys(lines).length)await applyCurrentCalibration();
    message(full?'분석을 처음부터 시작했습니다. 기준선이 적용된 상태로 집계하고 CSV를 기록합니다.':'선 설정용 추적 중입니다(집계·CSV 없음). 기준선 6개를 모두 정하고 거리선을 고정한 뒤 ‘분석 시작’을 누르세요.');pollJob();
  } catch(error){jobBusy=false;$('analysis-reason').textContent=error.message;message(error.message);}
  finally {demoStarting=false;render();}
}
resumeLiveJob();
