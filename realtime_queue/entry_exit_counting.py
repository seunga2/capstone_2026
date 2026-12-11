"""Entry/exit counting on tracker output, without retraining the detector.

Three interchangeable counters share one geometry (the user's finite entry line
and entry arrow, both in source pixels):

* GateCounter            two virtual lines parallel to the entry line, offset
                          by a fraction of each person's own body height; a
                          person counts once when seen settled on the far side
                          after having been settled on the near side.
* GateCounter(relink=…)  as above, and a track that disappears and is replaced
                          by a new ID close by, shortly after, keeps the old
                          track's side, so a mid-door ID switch neither loses
                          nor doubles the passage.
* OccupancyCounter       counts people standing just inside the line; rises
                          are entries and falls are exits (no identities).

All distances are relative to body height so no camera-specific pixel values
are used; the tunable values live in config['rules'] with the defaults below.
"""
import math
from collections import deque

DEFAULTS={'entry_gate_body_heights':.25,'entry_gate_settle_s':.2,
          'entry_relink_s':1.5,'entry_relink_body_heights':1.,
          'entry_gate_lateral_body_heights':.5,'entry_occupancy_depth_body_heights':1.5,
          'entry_occupancy_smooth_s':1.,'entry_door_zone_body_heights':.6,
          'exit_leave_body_heights':1.,'exit_origin_body_heights':.6}


def _rule(config,key):
    value=(config.get('rules') or {}).get(key)
    return float(value) if isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value) else DEFAULTS[key]


class _Geometry:
    def __init__(self,config):
        width,height=config['reference_size']
        boundary=config.get('boundary');direction=config.get('entry_direction')
        if not boundary or not direction:raise ValueError('entry line and arrow are required')
        # Calibration is normalized; work in pixels so body heights are comparable.
        self.a=(boundary[0][0]*width,boundary[0][1]*height);self.b=(boundary[1][0]*width,boundary[1][1]*height)
        self.length=math.dist(self.a,self.b)
        self.ux=((self.b[0]-self.a[0])/self.length,(self.b[1]-self.a[1])/self.length)
        head=(direction[1][0]*width,direction[1][1]*height)
        self.sign=1 if self._cross(head)>0 else -1

    def _cross(self,p):
        return (self.ux[0]*(p[1]-self.a[1])-self.ux[1]*(p[0]-self.a[0]))

    def signed(self,p):
        """Distance from the entry line; positive on the inside (arrow head) side."""
        return self._cross(p)*self.sign

    def along(self,p):
        """Position along the entry line in pixels (0 at its first end)."""
        return (p[0]-self.a[0])*self.ux[0]+(p[1]-self.a[1])*self.ux[1]

    def segment_distance(self,p):
        """Euclidean distance to the finite entry line."""
        u=min(max(self.along(p),0.),self.length)
        return math.dist(p,(self.a[0]+u*self.ux[0],self.a[1]+u*self.ux[1]))

    def within(self,p,slack):
        return -slack<=self.along(p)<=self.length+slack


def _observations(row):
    for o in row.get('tracked_persons') or []:
        box=o['xyxy']
        if box[3]>box[1] and box[2]>box[0]:
            yield o['id'],((box[0]+box[2])/2,box[3]),box[3]-box[1]


class GateCounter:
    def __init__(self,config,relink=False):
        self.g=_Geometry(config);self.relink=relink
        self.gate=_rule(config,'entry_gate_body_heights');self.settle=_rule(config,'entry_gate_settle_s')
        self.lateral=_rule(config,'entry_gate_lateral_body_heights')
        self.relink_s=_rule(config,'entry_relink_s');self.relink_r=_rule(config,'entry_relink_body_heights')
        self.forget=float((config.get('rules') or {}).get('forget_track_s',60.))
        self.tracks={};self.lost={};self.entries=0;self.exits=0;self.relinked=0;self.last_t=None

    def reset(self):
        self.tracks.clear();self.lost.clear()

    def _zone(self,p,h):
        d=self.g.signed(p)
        if not self.g.within(p,self.lateral*h):return None
        if d>=self.gate*h:return 1
        if d<=-self.gate*h:return -1
        return 0

    def update(self,t,observations,reset=False):
        """observations: iterable of (track_id, footpoint, body_height). Returns events."""
        if reset:self.reset()
        events=[];seen=set()
        fresh=[]
        for identity,p,h in observations:
            seen.add(identity)
            state=self.tracks.get(identity)
            if state is None:
                state=self.tracks[identity]={'side':None,'candidate':None,'since':t,'h':h,'p':p,'t':t,'first':True}
                fresh.append(identity)
            state['h']=.8*state['h']+.2*h if not state.get('first') else h
            zone=self._zone(p,state['h'])
            if zone in (-1,1):
                if zone!=state['candidate']:state['candidate']=zone;state['since']=t
                if t-state['since']+1e-9>=self.settle:
                    if state['side'] is not None and zone!=state['side']:
                        kind='entry' if zone==1 else 'exit'
                        if kind=='entry':self.entries+=1
                        else:self.exits+=1
                        events.append({'type':kind,'track_id':identity,'time_s':t,'relinked':state.get('relinked_from')})
                    state['side']=zone
            elif zone is None:state['candidate']=None
            state['p']=p;state['t']=t;state['first']=False
        if self.relink and fresh:
            # Greedy nearest match of each new ID to a recently lost one.
            pairs=[]
            for identity in fresh:
                new=self.tracks[identity]
                for old_id,old in self.lost.items():
                    gap=t-old['t'];reach=self.relink_r*max(old['h'],new['h'])
                    distance=math.dist(old['p'],new['p'])
                    if 0<gap<=self.relink_s and distance<=reach:pairs.append((distance,identity,old_id))
            used=set()
            for distance,identity,old_id in sorted(pairs):
                if identity in used or old_id in used:continue
                used.update((identity,old_id));old=self.lost.pop(old_id);new=self.tracks[identity]
                if new['side'] is None:new['side']=old['side']
                new['relinked_from']=old_id;self.relinked+=1
        for identity,state in list(self.tracks.items()):
            if identity in seen:continue
            if state['side'] is not None:self.lost[identity]=state
            del self.tracks[identity]
        self.lost={k:v for k,v in self.lost.items() if t-v['t']<=max(self.relink_s,0)}
        self.last_t=t
        return events


class OccupancyCounter:
    """Entries/exits from rises and falls of people just inside the line."""
    def __init__(self,config):
        self.g=_Geometry(config)
        self.depth=_rule(config,'entry_occupancy_depth_body_heights');self.window=_rule(config,'entry_occupancy_smooth_s')
        self.lateral=_rule(config,'entry_gate_lateral_body_heights')
        self.samples=deque();self.level=None;self.entries=0;self.exits=0

    def reset(self):
        self.samples.clear();self.level=None

    def update(self,t,observations,reset=False):
        if reset:self.reset()
        count=0
        for identity,p,h in observations:
            d=self.g.signed(p)
            if 0<d<=self.depth*h and self.g.within(p,self.lateral*h):count+=1
        self.samples.append((t,count))
        while self.samples and t-self.samples[0][0]>self.window:self.samples.popleft()
        values=sorted(c for _,c in self.samples);level=values[len(values)//2]
        events=[]
        if self.level is not None and level!=self.level:
            kind='entry' if level>self.level else 'exit'
            for _ in range(abs(level-self.level)):
                events.append({'type':kind,'time_s':t})
            if kind=='entry':self.entries+=abs(level-self.level)
            else:self.exits+=abs(level-self.level)
        self.level=level
        return events


class DoorCounter:
    """Doorway counting when the inside is not visible.

    A person is counted entering when they came from outside and their track
    ends at the doorway (or is seen settled past the line) and no new track
    takes over close by within entry_relink_s. A person is counted leaving when
    their track starts at the doorway (or inside) and then moves at least
    exit_leave_body_heights away on the outside. A new ID that appears close
    to a just-lost track inherits its history, so an ID switch at the door
    neither invents nor doubles a passage. A track lost right next to another
    visible person is treated as hidden, not as entered.
    """
    def __init__(self,config):
        self.g=_Geometry(config)
        self.gate=_rule(config,'entry_gate_body_heights');self.settle=_rule(config,'entry_gate_settle_s')
        self.lateral=_rule(config,'entry_gate_lateral_body_heights')
        self.door=_rule(config,'entry_door_zone_body_heights');self.leave=_rule(config,'exit_leave_body_heights')
        # A leaving person must first be seen this close to the doorway.
        self.exit_origin=_rule(config,'exit_origin_body_heights')
        self.relink_s=_rule(config,'entry_relink_s');self.relink_r=_rule(config,'entry_relink_body_heights')
        self.tracks={};self.lost={};self.entries=0;self.exits=0;self.relinked=0;self.hidden=0

    def reset(self):
        # Without continuity nobody's origin is known; pending losses are dropped.
        self.tracks.clear();self.lost.clear()

    def _in_door(self,p,h,depth=None):
        return self.g.within(p,self.lateral*h) and self.g.signed(p)>=-(self.door if depth is None else depth)*h

    def _origin(self,p,h):
        return 'door' if self._in_door(p,h,self.exit_origin) else 'outside'

    def _event(self,events,kind,identity,t,state):
        if kind=='entry':self.entries+=1
        else:self.exits+=1
        events.append({'type':kind,'track_id':identity,'time_s':t,'lineage':state['lineage']})

    def update(self,t,observations,reset=False):
        if reset:self.reset()
        events=[];seen={}
        for identity,p,h in observations:seen[identity]=(p,h)
        # New IDs first take over a recently lost track nearby (closest first).
        fresh=[i for i in seen if i not in self.tracks]
        pairs=[]
        for identity in fresh:
            p,h=seen[identity]
            for old_id,old in self.lost.items():
                gap=t-old['t'];distance=math.dist(old['p'],p)
                if 0<gap<=self.relink_s and distance<=self.relink_r*max(old['h'],h):pairs.append((distance,identity,old_id))
        used=set()
        for _,identity,old_id in sorted(pairs):
            if identity in used or old_id in used:continue
            used.update((identity,old_id));state=self.lost.pop(old_id);state['pending']=False
            self.tracks[identity]=state;self.relinked+=1
        for identity,(p,h) in seen.items():
            state=self.tracks.get(identity)
            if state is None:
                door=self._in_door(p,h)
                state=self.tracks[identity]={'origin':self._origin(p,h),'lineage':identity,
                                             'h':h,'inside_since':None,'door':door}
            else:
                # A gross jump (ID switch or picture cut) breaks the history:
                # the person's origin is re-read from where they are now.
                if math.dist(state['p'],p)>max(state['h'],h)*max(2.5,3*(t-state['t'])):
                    state.update(origin=self._origin(p,h),lineage=identity,inside_since=None,h=h)
                state['h']=.8*state['h']+.2*h
            d=self.g.signed(p);hh=state['h'];within=self.g.within(p,self.lateral*hh)
            state['door']=self._in_door(p,hh)
            if within and d>=self.gate*hh:
                if state['inside_since'] is None:state['inside_since']=t
                if state['origin']=='outside' and t-state['inside_since']+1e-9>=self.settle:
                    self._event(events,'entry',identity,t,state);state['origin']='door'
            else:state['inside_since']=None
            if state['origin']=='door' and d<0 and self.g.segment_distance(p)>=self.leave*hh:
                self._event(events,'exit',identity,t,state);state['origin']='outside'
            state['p']=p;state['t']=t
        for identity in [i for i in self.tracks if i not in seen]:
            state=self.tracks.pop(identity)
            if state['origin']=='outside' and state['door']:
                near=any(math.dist(state['p'],q)<=self.relink_r*.5*max(state['h'],hq) for q,hq in seen.values())
                if near:self.hidden+=1;state['pending']=False
                else:state['pending']=True
            else:state['pending']=False
            self.lost[identity]=state
        for identity,state in list(self.lost.items()):
            if t-state['t']>self.relink_s:
                if state['pending']:self._event(events,'entry',identity,state['t'],state)
                del self.lost[identity]
        return events


def row_observations(row):
    return list(_observations(row))
