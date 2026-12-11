"""Learned queue-membership research model; independent of camera IDs/labels.

Only causal bounding-box geometry and motion enter the feature extractor.
Ground-truth actions, poses, frame names and absolute image positions do not.
"""
import io
import hashlib
import json
import pickle
from collections import deque
from pathlib import Path
import numpy as np


class DataUnpickler(pickle.Unpickler):
    def find_class(self,module,name):
        allowed={('numpy','ndarray'):np.ndarray,('numpy','dtype'):np.dtype,
                 ('numpy.core.multiarray','_reconstruct'):np._core.multiarray._reconstruct}
        if (module,name) not in allowed:raise ValueError('Unsupported data constructor: '+module+'.'+name)
        return allowed[(module,name)]


def read_data(path):
    path=Path(path)
    if path.stat().st_size>20*1024*1024:raise ValueError('Oversized data file')
    return DataUnpickler(io.BytesIO(path.read_bytes())).load()


FEATURES=('aspect','relative_height',*[f'neighbor_distance_{i}' for i in range(4)],
          *[f'neighbor_height_ratio_{i}' for i in range(4)],'density_1','density_2','density_4',
          'linearity','net_speed','path_speed','net_path_ratio','relative_speed',
          'neighbor_speed','motion_alignment','height_variation','history_seconds')
POSE_FEATURES=tuple([f'joint_{i}_{axis}' for i in range(17) for axis in ('x','y')]
    +[f'joint_visible_{i}' for i in range(17)]+[f'neighbor_pose_distance_{i}' for i in range(4)]
    +[f'neighbor_shoulder_alignment_{i}' for i in range(4)])


def body_pose_features(joints,boxes):
    """Predicted COCO joint XY only; third-column joint TYPE is not an action.

    Input poses must correspond to the same tracked-box slots in this frame.
    No action, manually labelled orientation or future pose is an input.
    """
    joints=np.asarray(joints,dtype=float);boxes=np.asarray(boxes,dtype=float)
    if joints.shape!=(len(boxes),17,3):raise ValueError('Pose slots must match boxes')
    xy=joints[:,:,:2];visible=np.isfinite(xy).all(axis=2)&np.any(xy!=0,axis=2)
    height=np.maximum(boxes[:,3]-boxes[:,1],1.)
    center=(boxes[:,:2]+boxes[:,2:])/2
    normalized=np.clip((xy-center[:,None,:])/height[:,None,None],-2,2)
    normalized[~visible]=0
    feet=np.column_stack(((boxes[:,0]+boxes[:,2])/2,boxes[:,3]))
    valid=(boxes[:,2]>boxes[:,0])&(boxes[:,3]>boxes[:,1])
    shoulders=normalized[:,6]-normalized[:,5]
    shoulders/=np.maximum(np.linalg.norm(shoulders,axis=1,keepdims=True),1e-6)
    result=np.zeros((len(boxes),len(POSE_FEATURES)),dtype=np.float32)
    for i in range(len(boxes)):
        others=np.flatnonzero(valid&(np.arange(len(boxes))!=i))
        distance=np.linalg.norm(feet[others]-feet[i],axis=1)/((height[others]+height[i])/2)
        others=others[np.lexsort((height[others],distance))][:4]
        pose_distance=np.full(4,4.);alignment=np.zeros(4)
        for j,other in enumerate(others):
            common=visible[i]&visible[other]
            if common.any():pose_distance[j]=np.sqrt(np.mean((normalized[i,common]-normalized[other,common])**2))
            if visible[i,5:7].all() and visible[other,5:7].all():alignment[j]=np.dot(shoulders[i],shoulders[other])
        result[i]=[*normalized[i].reshape(-1),*visible[i].astype(float),*pose_distance,*alignment]
    return result


def causal_features(boxes,times):
    """T,N,4 pixel XYXY boxes, timestamps relative to prediction time.

    Future observations are discarded. Slots must denote the same tracked
    person within this window; the caller must reset windows at camera cuts.
    """
    boxes=np.asarray(boxes,dtype=np.float64);times=np.asarray(times,dtype=np.float64)
    if boxes.ndim!=3 or boxes.shape[2]!=4 or boxes.shape[0]!=len(times):raise ValueError('Expected T,N,4 boxes and T timestamps')
    keep=np.isfinite(times)&(times<=0)&(times>=-3)
    boxes=boxes[keep];times=times[keep]
    if not len(times) or np.any(np.diff(times)<=0):raise ValueError('Causal timestamps must increase')
    n=boxes.shape[1];output=np.zeros((n,len(FEATURES)),dtype=np.float32)
    last=boxes[-1];heights=last[:,3]-last[:,1];widths=last[:,2]-last[:,0]
    valid=np.isfinite(last).all(axis=1)&(heights>0)&(widths>0)
    points=np.column_stack(((last[:,0]+last[:,2])/2,last[:,3]))
    velocity=np.zeros((n,2));path_speed=np.zeros(n);height_cv=np.zeros(n);duration=np.zeros(n)
    for i in np.flatnonzero(valid):
        h=boxes[:,i,3]-boxes[:,i,1];w=boxes[:,i,2]-boxes[:,i,0]
        good=np.isfinite(boxes[:,i]).all(axis=1)&(h>0)&(w>0)
        # Do not join a missing-person interval into an artificial trajectory.
        absent=np.flatnonzero(~good)
        start=absent[-1]+1 if len(absent) else 0
        trace=boxes[start:,i];ts=times[start:];hs=h[start:]
        if len(ts)<2:continue
        dt=ts[-1]-ts[0]
        if dt<=0:continue
        p=np.column_stack(((trace[:,0]+trace[:,2])/2,trace[:,3]))
        velocity[i]=(p[-1]-p[0])/dt;duration[i]=dt
        path_speed[i]=np.linalg.norm(np.diff(p,axis=0),axis=1).sum()/dt/heights[i]
        height_cv[i]=np.std(hs)/max(np.mean(hs),1e-6)
    median_height=np.median(heights[valid]) if valid.any() else 1.
    for i in np.flatnonzero(valid):
        others=np.flatnonzero(valid & (np.arange(n)!=i))
        if len(others):
            distances=np.linalg.norm(points[others]-points[i],axis=1)/((heights[others]+heights[i])/2)
            order=np.lexsort((heights[others],distances));others=others[order];distances=distances[order]
        else:distances=np.empty(0)
        near=others[distances<=4]
        neighbor_dist=np.full(4,8.);ratios=np.zeros(4);k=min(4,len(others))
        if k:neighbor_dist[:k]=distances[:k];ratios[:k]=np.log(heights[others[:k]]/heights[i])
        linearity=0.;alignment=0.
        if len(near)>=2:
            cloud=(points[np.r_[i,near]]-points[i])/heights[i]
            covariance=np.cov(cloud.T);values,vectors=np.linalg.eigh(covariance)
            linearity=(values[-1]-values[0])/max(values.sum(),1e-6)
            if np.linalg.norm(velocity[i])>0:alignment=abs(np.dot(velocity[i],vectors[:,-1]))/np.linalg.norm(velocity[i])
        own_speed=np.linalg.norm(velocity[i])/heights[i]
        neighbor_velocity=np.median(velocity[near],axis=0) if len(near) else np.zeros(2)
        relative=np.linalg.norm(velocity[i]-neighbor_velocity)/heights[i]
        neighbor_speed=np.median(np.linalg.norm(velocity[near],axis=1)/heights[near]) if len(near) else 0.
        output[i]=[widths[i]/heights[i],np.log(heights[i]/median_height),*neighbor_dist,*ratios,
            *[min(np.sum(distances<=radius),10)/10 for radius in (1,2,4)],linearity,
            own_speed,path_speed[i],own_speed/max(path_speed[i],1e-6),relative,neighbor_speed,alignment,height_cv[i],duration[i]]
    return np.clip(np.nan_to_num(output,nan=0,posinf=8,neginf=-8),-8,8),valid


def examples(folder,use_pose=False):
    """CAD research-mirror labels: 0 NA, 1 walk, 2 wait, 3 queue, 4 talk.

    Pose/action labels are exclusively targets, never inputs. Timing assumes
    30FPS because this annotation-only distribution has no per-video FPS.
    """
    folder=Path(folder)
    provenance=json.loads((folder/'provenance.json').read_text(encoding='utf-8'))
    for name in ('annotations.pkl','tracks_normalized.pkl','tracks_normalized_with_person_action_label.pkl'):
        if hashlib.sha256((folder/name).read_bytes()).hexdigest()!=provenance['members'][name]['sha256']:
            raise ValueError('Dataset differs from provenance: '+name)
    if use_pose:
        poses=json.loads((folder/'joints_provenance.json').read_text(encoding='utf-8'))
        for name,expected in poses['members'].items():
            parts=name.split('/')
            if len(parts)!=2 or not parts[0].isdigit() or not parts[1].endswith('.pickle') or not parts[1][:-7].isdigit():raise ValueError('Invalid pose provenance path')
            if hashlib.sha256((folder/'joints'/parts[0]/parts[1]).read_bytes()).hexdigest()!=expected:raise ValueError('Pose data differs from provenance')
    tracks=read_data(folder/'tracks_normalized.pkl')
    actions=read_data(folder/'tracks_normalized_with_person_action_label.pkl')
    xs=[];ys=[];videos=[];clips=[];previous_video=None;previous_frame=None;previous={};next_id=0
    histories={}
    for (video,center),frames in sorted(tracks.items()):
        # Clip starts are not prediction timestamps. Assemble only already-seen
        # frames and predict at the final frame using its aligned action target.
        height,width=(450,800) if video in (15,20,21,22,23,24) else (480,720)
        for frame,normalized in sorted(frames.items()):
            if video!=previous_video or previous_frame is None or frame!=previous_frame+1:
                previous={};histories={}
            pixel=np.asarray(normalized)[:,[1,0,3,2]]*np.array([width,height,width,height])
            good=(pixel[:,2]>pixel[:,0])&(pixel[:,3]>pixel[:,1])&np.isfinite(pixel).all(axis=1)
            current_slots=np.flatnonzero(good);old_ids=sorted(previous)
            scores=np.zeros((len(current_slots),len(old_ids)))
            for i,slot in enumerate(current_slots):
                a=pixel[slot];ah=a[3]-a[1];ap=np.array([(a[0]+a[2])/2,a[3]])
                for j,identity in enumerate(old_ids):
                    b=previous[identity];bh=b[3]-b[1];bp=np.array([(b[0]+b[2])/2,b[3]])
                    intersection=np.prod(np.maximum(0,np.minimum(a[2:],b[2:])-np.maximum(a[:2],b[:2])))
                    union=(a[2]-a[0])*ah+(b[2]-b[0])*bh-intersection
                    if .67<=ah/bh<=1.5 and np.linalg.norm(ap-bp)<=.35*min(ah,bh):scores[i,j]=intersection/max(union,1e-9)
            current={};slot_ids={}
            for i,slot in enumerate(current_slots):
                j=int(np.argmax(scores[i])) if old_ids else -1
                if j>=0 and scores[i,j]>=.25 and int(np.argmax(scores[:,j]))==i:
                    identity=old_ids[j]
                else:next_id+=1;identity=next_id
                current[identity]=pixel[slot];slot_ids[slot]=identity
                history=histories.setdefault(identity,deque());history.append((frame,pixel[slot]))
                while history and frame-history[0][0]>90:history.popleft()
            histories={identity:histories[identity] for identity in current}
            previous=current;previous_frame=frame;previous_video=video
        prediction=max(frames)
        if prediction not in actions[(video,center)]:continue
        indices=list(range(max(1,prediction-90),prediction+1))
        history_boxes=np.zeros((len(indices),len(pixel),4))
        offset=indices[0]
        for slot,identity in slot_ids.items():
            for frame,box in histories[identity]:history_boxes[frame-offset,slot]=box
        features,valid=causal_features(history_boxes,(np.asarray(indices)-prediction)/30.)
        if use_pose:
            poses=read_data(folder/'joints'/str(video)/(str(center)+'.pickle'))
            if prediction not in poses:raise ValueError('Current-frame pose missing; never use future pose')
            features=np.concatenate((features,body_pose_features(poses[prediction],pixel)),axis=1)
        label=np.asarray(actions[(video,center)][prediction]).reshape(-1)
        if len(label)!=len(valid):raise ValueError('Track and target slots differ')
        selected=valid&np.isin(label,[1,2,3,4])
        xs.extend(features[selected]);ys.extend((label[selected]==3).astype(np.int64))
        videos.extend([video]*int(selected.sum()));clips.extend([center]*int(selected.sum()))
    return np.asarray(xs,dtype=np.float32),np.asarray(ys),np.asarray(videos),np.asarray(clips)


class QueueMembershipModel:
    """Portable experimental MLP weights; not enabled in the production counter."""
    def __init__(self,path):
        self.spec=json.loads(Path(path).read_text(encoding='utf-8'))
        full=self.spec.get('full_features',self.spec['features'])
        selected=self.spec['features']
        if (self.spec['schema_version']!=1 or self.spec.get('causal_window_s')!=3 or
                full not in (list(FEATURES),list(FEATURES+POSE_FEATURES)) or not selected or
                selected!=[name for name in full if name in selected] or len(set(selected))!=len(selected)):
            raise ValueError('Unsupported learned model schema')
        self.indices=[full.index(name) for name in selected];self.full_count=len(full)
        self.mean=np.asarray(self.spec['mean']);self.std=np.asarray(self.spec['std'])
        self.layers=[(np.asarray(layer['weight']),np.asarray(layer['bias'])) for layer in self.spec['layers']]
    def predict(self,features):
        x=np.asarray(features)
        if x.shape[-1]==self.full_count:x=x[...,self.indices]
        if x.shape[-1]!=len(self.spec['features']) or not np.isfinite(x).all():raise ValueError('Invalid learned features')
        x=(x-self.mean)/self.std
        if self.spec.get('standardized_clip') is not None:x=np.clip(x,-self.spec['standardized_clip'],self.spec['standardized_clip'])
        for index,(weight,bias) in enumerate(self.layers):
            x=x@weight.T+bias
            if index<len(self.layers)-1:x=np.maximum(x,0)
        return (1/(1+np.exp(-np.clip(x,-40,40)))).reshape(-1)
