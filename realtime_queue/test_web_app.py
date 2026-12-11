import threading
import unittest
import json
import os
from pathlib import Path
import shutil
import subprocess
from urllib.error import HTTPError
from urllib.request import urlopen

from web_app import Handler, ThreadingHTTPServer


class WebAppTest(unittest.TestCase):
    def test_queue_only_overlay_excludes_passers_pending_and_duplicates(self):
        node=shutil.which('node')
        if not node:self.skipTest('Node.js is required for the rendered overlay check')
        root=Path(__file__).resolve().parent
        script=r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const source=fs.readFileSync(process.argv[1],'utf8'),ctx=vm.createContext({});
vm.runInContext(source.split('// End pure automatic-line geometry.')[0],ctx);
const select=row=>JSON.parse(JSON.stringify(ctx.queueDisplayPeople(row)));
const person=id=>({id,xyxy:[id*20,10,id*20+15,80],confidence:.9});
const row={time_s:1,tracked_persons:[1,2,3,4,5,6].map(person),analysis:{queue_estimate:{
  status:'collecting_evidence',candidate_track_ids:[1,2,3,4,5],confirmed_track_ids:[1],
  moving_track_ids:[3],pending_track_ids:[4],suppressed_duplicate_track_ids:[5]}}};
assert.deepStrictEqual(select(row).map(p=>p.id),[1,2]);
assert.deepStrictEqual(select(row).map(p=>p.queue_display_state),['confirmed','estimated']);
const group={children:[],replaceChildren(){this.children=[];},append(x){this.children.push(x);}};
const count={textContent:''};ctx.$=id=>id==='tracked-boxes'?group:count;
ctx.latestRow=row;ctx.isStream=false;ctx.video={currentTime:1,videoWidth:1000};ctx.element=(tag,attributes,text)=>({tag,attributes,text});
ctx.liveSize=[1000,1000];
vm.runInContext(source.slice(source.indexOf('function sourceWidth()'),source.indexOf('function sourceHeight()')),ctx);
vm.runInContext(source.slice(source.indexOf('function showBoxes()'),source.indexOf('function showAnalysis(')),ctx);
ctx.showBoxes();assert.strictEqual(count.textContent,'2명');
assert.deepStrictEqual(group.children.filter(x=>x.tag==='rect').map(x=>x.attributes['data-track-id']),[1,2]);
assert.deepStrictEqual(group.children.filter(x=>x.tag==='text').map(x=>x.text),['대기 ID 1','대기 추정 ID 2']);
ctx.video.currentTime=2;ctx.showBoxes();assert.strictEqual(group.children.length,0);assert.strictEqual(count.textContent,'—');
ctx.isStream=true;ctx.showBoxes();assert.strictEqual(count.textContent,'2명');
assert.strictEqual(group.children.filter(x=>x.tag==='rect').length,2);
assert.strictEqual(select({tracked_persons:[person(6)]}),null);
assert.strictEqual(select({analysis:{queue_estimate:{status:'unknown',candidate_track_ids:[6]}},tracked_persons:[person(6)]}),null);
const duplicate=JSON.parse(JSON.stringify(row));duplicate.tracked_persons.push(person(2));
assert.deepStrictEqual(select(duplicate).map(p=>p.id),[1]);
const empty={analysis:{queue_estimate:{status:'provisional_estimate',candidate_track_ids:[]}},tracked_persons:[person(6)]};
assert.deepStrictEqual(select(empty),[]);
if(process.argv[2]){
  const rows=fs.readFileSync(process.argv[2],'utf8').trim().split(/\r?\n/).map(JSON.parse);
  let hidden=0,shown=0;
  for(const frame of rows){
    const q=frame.analysis?.queue_estimate,visible=select(frame);
    if(!q||!['collecting_evidence','provisional_estimate'].includes(q.status)){assert.strictEqual(visible,null);continue;}
    const expected=[...(q.candidate_track_ids||[])].sort((a,b)=>a-b);
    assert.deepStrictEqual(visible.map(p=>p.id).sort((a,b)=>a-b),expected);
    hidden+=(frame.tracked_persons||[]).length-visible.length;shown+=visible.length;
  }
  assert(hidden>0&&shown>0);console.log(JSON.stringify({frames:rows.length,hidden_observations:hidden,shown_observations:shown,last_visible:select(rows.at(-1))?.length}));
}
'''
        command=[node,'-e',script,str(root/'web/app.js')]
        fixture=os.environ.get('CCTV_QUEUE_OVERLAY_REPLAY')
        if fixture:command.append(fixture)
        result=subprocess.run(command,capture_output=True,text=True,encoding='utf-8')
        self.assertEqual(result.returncode,0,result.stderr)
        if result.stdout:print(result.stdout.strip())

    def test_calibration_page_and_assets_are_served_without_source_exposure(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        base = f'http://127.0.0.1:{server.server_port}'
        try:
            with urlopen(base + '/') as response:
                self.assertEqual(response.status, 200)
                page = response.read().decode('utf-8')
                for tool in ('boundary', 'entry_direction', 'queue_start', '5', '10', '15'):
                    self.assertIn(f'data-tool="{tool}"', page)
                self.assertIn('value="measured"', page)
                self.assertIn('value="user_defined"', page)
                for distance in ('5', '10', '15'):
                    self.assertIn(f'id="distance-{distance}"', page)
                self.assertIn('id="save" class="primary" disabled', page)
                self.assertIn("object-src 'none'", response.headers['Content-Security-Policy'])
            for asset, mime in (('/app.js', 'javascript'), ('/style.css', 'text/css')):
                with urlopen(base + asset) as response:
                    self.assertEqual(response.status, 200)
                    self.assertIn(mime, response.headers['Content-Type'])
                    self.assertTrue(response.read())
            for forbidden in ('/run_model.py', '/web_app.py', '/../run_model.py', '/missing'):
                with self.assertRaises(HTTPError) as error:
                    urlopen(base + forbidden)
                self.assertEqual(error.exception.code, 404)
        finally:
            server.shutdown()
            server.server_close()
            worker.join()


if __name__ == '__main__':
    unittest.main()
