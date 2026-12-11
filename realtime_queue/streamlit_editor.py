"""Inline CCv2 canvas; original automatic-line geometry is shared with the web UI."""
from pathlib import Path
import streamlit as st

ROOT = Path(__file__).resolve().parent
GEOMETRY = (ROOT / 'web/app.js').read_text(encoding='utf-8').split('// End pure automatic-line geometry.')[0]
JS = GEOMETRY + r'''
export default function ({parentElement, data, setTriggerValue}) {
  const canvas = parentElement.querySelector('canvas');
  const message = parentElement.querySelector('[role="status"]');
  const select = parentElement.querySelector('select');
  const ctx = canvas.getContext('2d');
  const labels = data.labels, colors = data.colors;
  if (!select.options.length) for (const [key,label] of Object.entries(labels)) {
    const option = document.createElement('option'); option.value=key; option.textContent=label; select.append(option);
  }
  let lines = structuredClone(data.lines), points=[];
  const image = new Image();
  canvas.width=data.size[0]; canvas.height=data.size[1];
  const paint=()=>{
    ctx.drawImage(image,0,0,canvas.width,canvas.height);
    ctx.lineWidth=Math.max(3,canvas.width/400); ctx.font=`bold ${Math.max(18,canvas.width/70)}px sans-serif`;
    for(const [key,pair] of Object.entries(lines)) {
      ctx.strokeStyle=colors[key];ctx.fillStyle=colors[key];ctx.beginPath();ctx.moveTo(...pair[0]);ctx.lineTo(...pair[1]);ctx.stroke();
      ctx.fillText(labels[key], pair[0][0],Math.max(22,pair[0][1]-8));
      if(key==='entry_direction') {
        const [a,b]=pair,angle=Math.atan2(b[1]-a[1],b[0]-a[0]),s=canvas.width/60;
        ctx.beginPath();ctx.moveTo(...b);ctx.lineTo(b[0]-s*Math.cos(angle-.5),b[1]-s*Math.sin(angle-.5));ctx.lineTo(b[0]-s*Math.cos(angle+.5),b[1]-s*Math.sin(angle+.5));ctx.closePath();ctx.fill();
      }
    }
    if(points.length){ctx.fillStyle=colors[select.value];ctx.beginPath();ctx.arc(...points[0],7,0,2*Math.PI);ctx.fill();}
  };
  image.onload=paint; image.src='data:image/jpeg;base64,'+data.jpeg;
  const emit=(generated=null)=>setTriggerValue('edited',{lines,generated,nonce:Date.now()});
  canvas.onclick=e=>{
    const rect=canvas.getBoundingClientRect();
    points.push([Math.max(0,Math.min(canvas.width,(e.clientX-rect.left)*canvas.width/rect.width)),Math.max(0,Math.min(canvas.height,(e.clientY-rect.top)*canvas.height/rect.height))]);
    if(points.length===2){
      if(Math.hypot(points[0][0]-points[1][0],points[0][1]-points[1][1])<2){points=[];message.textContent='서로 다른 두 점을 선택하세요.';return;}
      lines[select.value]=points;points=[];emit();message.textContent=labels[select.value]+' 저장됨';
    } else message.textContent='두 번째 점을 선택하세요.';
    paint();
  };
  select.onchange=()=>{points=[];paint();message.textContent='영상에서 두 점을 선택하세요. 입장 방향은 외부 → 내부입니다.';};
  parentElement.querySelector('[data-action="delete"]').onclick=()=>{delete lines[select.value];points=[];emit();paint();};
  parentElement.querySelector('[data-action="auto"]').onclick=()=>{
    try {
      const history=data.history;
      if(!history?.tracks?.length)throw new Error('먼저 선 설정용 추적을 실행해 관측을 확보하세요.');
      const generated=initialQueueDirection(lines,history.tracks.map(t=>t.samples),history.time_s,['5','10','15'].map(k=>data.values[k]),1.7,data.size);
      Object.assign(lines,suggestAutomaticDistanceLines(data.size,lines,data.values,false,generated));
      emit(['5','10','15']);paint();message.textContent='임의 거리선 제안 저장됨 · 키 1.7m 가정, 실측 아님';
    }catch(error){message.textContent='제안 보류 · '+error.message;}
  };
}
'''

_EDITOR = st.components.v2.component(
    'queue_line_editor',
    html='''<label>그릴 기준선 <select aria-label="그릴 기준선"></select></label>
    <button type="button" data-action="delete">선택 선 지우기</button>
    <button type="button" data-action="auto">관측으로 임의 거리선 제안</button>
    <p role="status" aria-live="polite">영상에서 두 점을 선택하세요. 입장 방향은 외부 → 내부입니다.</p>
    <canvas aria-label="영상 위 기준선 편집. 키보드 입력은 아래 좌표 입력에서 가능합니다."></canvas>''',
    css='''
    canvas {width:100%;height:auto;display:block;cursor:crosshair;border-radius:8px;}
    label,button,select,p {font:inherit;color:var(--st-text-color);}
    select,button {background:var(--st-secondary-background-color);border:1px solid var(--st-border-color);border-radius:6px;padding:8px;margin:0 4px 6px 0;}
    p {font-size:14px;} button {cursor:pointer;}
    ''', js=JS)


def line_editor(jpeg, draft, history, labels, colors, key):
    return _EDITOR(data={'jpeg': jpeg, 'size': draft['reference_size'], 'lines': draft['lines'],
                         'values': draft['distance_setting']['values'], 'history': history,
                         'labels': labels, 'colors': colors},
                   key=key, on_edited_change=lambda: None)
