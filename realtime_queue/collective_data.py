"""Download only public CAD annotation/track members from the research mirror.

No code from the archive is executed. The raw dataset stays local, outside Git.
Source: https://github.com/hongluzhou/composer#collective-activity
Original: https://cvgl.stanford.edu/projects/collective/collectiveActivity.html
"""
import argparse
import hashlib
import io
import json
from pathlib import Path
from urllib.request import Request,urlopen
import zipfile

URL='https://drive.usercontent.google.com/download?id=16mFfDa-YfAmSmkiFXExEQCgmK0ywq3hj&export=download&confirm=t'
MEMBERS=('annotations.pkl','tracks_normalized.pkl','tracks_normalized_with_person_action_label.pkl')


class RemoteZip(io.RawIOBase):
    def __init__(self,url=URL):
        self.url=url;self.position=0;self.bytes_read=0;self.cache=None
        with urlopen(Request(url,headers={'Range':'bytes=0-0'}),timeout=30) as response:
            if response.status!=206:raise ValueError('Server must support byte ranges')
            self.length=int(response.headers['Content-Range'].split('/')[-1])
    def seekable(self):return True
    def tell(self):return self.position
    def seek(self,offset,whence=0):
        target=offset if whence==0 else (self.position+offset if whence==1 else self.length+offset)
        if not 0<=target<=self.length:raise ValueError('Invalid archive offset')
        self.position=target;return target
    def read(self,size=-1):
        if size<0:size=self.length-self.position
        size=min(size,self.length-self.position)
        if size<=0:return b''
        if size>16*1024*1024:raise ValueError('Refusing an oversized archive read')
        if self.cache:
            start,data=self.cache
            if start<=self.position and self.position+size<=start+len(data):
                offset=self.position-start;self.position+=size;return data[offset:offset+size]
        end=self.position+size-1
        with urlopen(Request(self.url,headers={'Range':f'bytes={self.position}-{end}'}),timeout=30) as response:
            expected=f'bytes {self.position}-{end}/{self.length}'
            if response.status!=206 or response.headers.get('Content-Range')!=expected:raise ValueError('Incorrect archive range response')
            data=response.read(size)
        if len(data)!=size:raise ValueError('Truncated archive range')
        self.position+=size;self.bytes_read+=size;return data


def download(folder):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    manifest=folder/'provenance.json'
    if manifest.exists():
        value=json.loads(manifest.read_text(encoding='utf-8'))
        if all((folder/name).is_file() and hashlib.sha256((folder/name).read_bytes()).hexdigest()==value['members'][name]['sha256'] for name in MEMBERS):
            return value
        raise ValueError('Existing downloaded members differ; do not overwrite them')
    if any((folder/name).exists() for name in MEMBERS):raise ValueError('Unverified existing files; refusing overwrite')
    remote=RemoteZip()
    result={'dataset':'Collective Activity Dataset','original':'https://cvgl.stanford.edu/projects/collective/collectiveActivity.html',
        'research_mirror':'https://github.com/hongluzhou/composer#collective-activity','archive_url':URL,
        'archive_bytes':remote.length,'members':{},'redistribution':'Raw data excluded from Git; consult original authors for usage terms'}
    with zipfile.ZipFile(remote) as archive:
        for name in MEMBERS:
            info=archive.getinfo('collective/'+name)
            if info.file_size>20*1024*1024:raise ValueError('Oversized data member')
            data=archive.read(info) # zipfile verifies member CRC
            (folder/name).write_bytes(data)
            result['members'][name]={'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()}
    result['downloaded_range_bytes']=remote.bytes_read
    manifest.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    return result


def download_joints(folder):
    folder=Path(folder);manifest=folder/'joints_provenance.json'
    if manifest.exists():return json.loads(manifest.read_text(encoding='utf-8'))
    remote=RemoteZip();result={'source':URL,'members':{}}
    with zipfile.ZipFile(remote) as archive:
        members=[f for f in archive.infolist() if f.filename.startswith('collective/joints/') and f.filename.endswith('.pickle')]
        start=min(f.header_offset for f in members)
        end=max(f.header_offset+30+len(f.filename.encode())+len(f.extra)+f.compress_size for f in members)
        remote.seek(start);data=remote.read(end-start);remote.cache=(start,data)
        for info in members:
            parts=info.filename.split('/')
            if len(parts)!=4 or not parts[2].isdigit() or not parts[3][:-7].isdigit():raise ValueError('Unexpected pose data path')
            if info.file_size>1024*1024:raise ValueError('Oversized pose data member')
            data=archive.read(info);target=folder/'joints'/parts[2]/parts[3]
            target.parent.mkdir(parents=True,exist_ok=True)
            if target.exists() and target.read_bytes()!=data:raise ValueError('Pose data differs; refusing overwrite')
            target.write_bytes(data)
            result['members'][parts[2]+'/'+parts[3]]=hashlib.sha256(data).hexdigest()
    result['downloaded_range_bytes']=remote.bytes_read
    manifest.write_text(json.dumps(result,indent=2),encoding='utf-8');return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=Path(__file__).resolve().parent/'datasets/collective_activity')
    parser.add_argument('--joints',action='store_true',help='Also fetch predicted pose data, not action-label inputs')
    args=parser.parse_args();result=download(args.output)
    if args.joints:
        joints=download_joints(args.output);result={**result,'pose_members':len(joints['members']),'pose_range_bytes':joints['downloaded_range_bytes']}
    print(json.dumps(result,ensure_ascii=False,indent=2))
