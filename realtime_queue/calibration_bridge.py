"""Translate web calibration and count observed finite-line crossings only.

Geometric counting and heuristic queue/wait estimates, not a learned model.
User lines are normalized, never relocated; missing ROIs are never invented.
"""
import copy
import math
from collections import deque
from numbers import Real
from statistics import median
from entry_exit_counting import DoorCounter


def _number(value):
    return isinstance(value,Real) and not isinstance(value,bool) and math.isfinite(value)


def _cross(a, b, p):
    return (b[0]-a[0])*(p[1]-a[1])-(b[1]-a[1])*(p[0]-a[0])


def _distance(p, line):
    return _cross(*line, p)/math.dist(*line)


def _intersects(a, b, line):
    c, d = line
    # Opposite sides plus the finite-segment condition; no infinite-line count.
    if _cross(c,d,a)*_cross(c,d,b) > 0 or _cross(a,b,c)*_cross(a,b,d) > 0:
        return False
    return all(max(min(a[i],b[i]),min(c[i],d[i])) <=
               min(max(a[i],b[i]),max(c[i],d[i]))+1e-12 for i in (0,1))


def normalize_web_calibration(draft,allow_incomplete=False):
    if draft.get('schema_version') not in (1,2) or draft.get('coordinate_space') != 'source_pixels':
        raise ValueError('Unsupported web calibration schema/coordinate space')
    size = draft.get('reference_size')
    if not isinstance(size,list) or len(size)!=2 or any(type(v) is not int or v<=0 for v in size):
        raise ValueError('reference_size must be [width, height]')
    raw = draft.get('lines')
    if not isinstance(raw,dict):
        raise ValueError('Web calibration lines must be an object')
    lines = {}
    for key, pair in raw.items():
        if key not in ('boundary','entry_direction','queue_start','5','10','15'):
            raise ValueError('Unknown calibration line: '+key)
        if not isinstance(pair,list) or len(pair)!=2:
            raise ValueError('Each line requires two endpoints')
        normalized=[]
        for point in pair:
            if not isinstance(point,list) or len(point)!=2 or any(not _number(v) for v in point):
                raise ValueError('Invalid line coordinates')
            if any(not 0<=point[i]<=size[i] for i in (0,1)):
                raise ValueError('Line coordinates are outside the source image')
            normalized.append([point[i]/size[i] for i in (0,1)])
        if math.dist(*normalized)<1e-6:
            raise ValueError('Line endpoints must differ')
        lines[key]=normalized
    missing=[key for key in ('boundary','entry_direction') if key not in lines]
    if missing and not allow_incomplete:
        raise ValueError('Entry/exit configuration missing: '+', '.join(missing))
    boundary=lines.get('boundary');direction=lines.get('entry_direction')
    entry_issue=None
    if boundary and math.dist(*boundary)<.01:entry_issue='Entry/exit boundary is too short'
    elif boundary and direction and (_distance(direction[0],boundary)*_distance(direction[1],boundary)>=0 or not _intersects(*direction,boundary)):
        entry_issue='Entry direction must cross the finite entry/exit segment'
    if entry_issue:
        # Entry/exit counting is not part of the reported result, so an unusable
        # entry arrow must not block queue/wait analysis in an interactive session.
        if not allow_incomplete:raise ValueError(entry_issue)
        boundary=direction=None
    elif missing:entry_issue='Entry/exit configuration missing: '+', '.join(missing)
    for field,minimum in (('initial_inside',0),('available_stalls',1),('average_stall_use_s',1)):
        value=draft.get(field)
        if value is not None and (not _number(value) or value<minimum or (field!='average_stall_use_s' and type(value) is not int)):
            raise ValueError('Invalid '+field)
    include_internal=draft.get('include_internal_wait',False)
    if type(include_internal) is not bool:
        raise ValueError('include_internal_wait must be a boolean')
    distance=copy.deepcopy(draft.get('distance_setting'))
    if distance is not None:
        if not isinstance(distance,dict) or distance.get('mode') not in ('measured','user_defined'):
            raise ValueError('Distance mode must be measured or user_defined')
        values=distance.get('values',{})
        if not isinstance(values,dict):raise ValueError('Distance values must be an object')
        meters=[values.get(key) for key in ('5','10','15')]
        if any(not _number(m) or m<=0 for m in meters) or not meters[0]<meters[1]<meters[2]:
            raise ValueError('Distance values must be positive and strictly increasing')
        if meters[2]>15:raise ValueError('Maximum distance reference must not exceed 15m')
        if distance.get('reference')!='queue_start' or distance.get('origin_m')!=0 or distance.get('units')!='m':
            raise ValueError('Distance values must reference queue_start at 0m')
        generated=distance.get('auto_generated_lines',[])
        if not isinstance(generated,list) or any(key not in ('5','10','15') or key not in lines for key in generated):
            raise ValueError('Invalid automatic distance line metadata')
        if generated and (distance['mode']!='user_defined' or distance.get('scale_basis')!='image_extent_arbitrary'):
            raise ValueError('Automatic distance lines must be labelled arbitrary, not measured')
    return {'reference_size':copy.deepcopy(size),'boundary':boundary,
            'entry_direction':direction,'entry_exit_issue':entry_issue,'initial_inside':draft.get('initial_inside'),
            'available_stalls':draft.get('available_stalls'),
            'average_stall_use_s':draft.get('average_stall_use_s'),
            'include_internal_wait':include_internal,
            'web_calibration':{'lines':lines,'distance_setting':distance,
                               'missing_distance_lines':[key for key in ('queue_start','5','10','15') if key not in lines],
                               'source_video_sha256':draft.get('video_sha256')}}


def queue_analysis_ready(config):
    """An engine is useful once entry lines or the queue start line exist."""
    lines=(config.get('web_calibration') or {}).get('lines') or {}
    return bool((config.get('boundary') and config.get('entry_direction')) or lines.get('queue_start'))


def _in_polygon(point, polygon):
    """Inclusive polygon test; exact shared boundaries enter the nearer band."""
    inside=False
    for a,b in zip(polygon,polygon[1:]+polygon[:1]):
        if abs(_cross(a,b,point))<=1e-10 and all(min(a[i],b[i])-1e-10<=point[i]<=max(a[i],b[i])+1e-10 for i in (0,1)):
            return True
        if (a[1]>point[1])!=(b[1]>point[1]):
            cut=a[0]+(point[1]-a[1])*(b[0]-a[0])/(b[1]-a[1])
            if point[0]<cut:inside=not inside
    return inside


def _segment_distance(point,a,b):
    edge=tuple(b[i]-a[i] for i in (0,1))
    u=max(0.,min(1.,sum((point[i]-a[i])*edge[i] for i in (0,1))/sum(v*v for v in edge)))
    return math.dist(point,tuple(a[i]+u*edge[i] for i in (0,1)))


def observed_distance_occupancy(config, observations):
    """Current tracked feet between user cross-sections, never confirmed waiters.

    Adjacent endpoints define the corridor sides. No metric interpolation or
    extrapolation beyond the last reference line is performed. A constant-width
    image-space guard beyond that line detects overflow without assigning metres.
    """
    calibration=config.get('web_calibration') or {}
    setting=calibration.get('distance_setting')
    lines=calibration.get('lines',{})
    def unknown(reason,transient=False):
        # Transient means one frame's observations were unusable, not that the
        # user geometry changed; queue history is held rather than erased.
        return {'status':'unknown','reason':reason,'transient':transient,'bands':None,'within':None,
                'observed_people':None,'reached_m':None,'distance_mode':setting.get('mode') if isinstance(setting,dict) else None,
                'queue_people':None,'expected_wait_s':None}
    required=('queue_start','5','10','15')
    missing=[key for key in required if key not in lines]
    if missing:return unknown('Distance reference lines missing: '+', '.join(missing))
    if not setting:return unknown('Distance values/mode are not configured')
    values=[setting['values'][key] for key in ('5','10','15')]
    sections=[lines[key] for key in required]
    origin=tuple(sum(p[i] for p in sections[0])/2 for i in (0,1))
    target=tuple(sum(p[i] for p in sections[-1])/2 for i in (0,1))
    axis=tuple(target[i]-origin[i] for i in (0,1))
    cuts=[]
    for line in sections:
        edge=tuple(line[1][i]-line[0][i] for i in (0,1))
        offset=tuple(line[0][i]-origin[i] for i in (0,1))
        den=_cross((0,0),axis,edge)
        if abs(den)<1e-10:return unknown('Reference lines must cross the start-to-last-line axis')
        t=_cross((0,0),offset,edge)/den
        u=_cross((0,0),offset,axis)/den
        if not -1e-9<=u<=1+1e-9:return unknown('A finite reference line does not span the corridor axis')
        cuts.append(t)
    if any(cuts[i+1]-cuts[i]<=1e-6 for i in range(3)):
        return unknown('Distance lines must be ordered away from queue_start')
    for i,line in enumerate(sections):
        if any(_intersects(*line,other) for other in sections[i+1:]):
            return unknown('Distance reference lines must not intersect or touch')
    # Match endpoint orientation internally without moving the user's lines.
    aligned=[sections[0]]
    for section in sections[1:]:
        previous=aligned[-1]
        direct=sum(math.dist(previous[i],section[i]) for i in (0,1))
        reverse=sum(math.dist(previous[i],section[1-i]) for i in (0,1))
        aligned.append(section if direct<=reverse else list(reversed(section)))
    polygons=[]
    for a,b in zip(aligned,aligned[1:]):
        if _intersects(a[0],b[0],[a[1],b[1]]):
            return unknown('Corridor side edges intersect; check reference endpoints')
        polygons.append([a[0],a[1],b[1],b[0]])
    counts=[0,0,0];seen=set();excluded=0;reached=0;included_ids=[]
    queue_ids=[];beyond_ids=[];at_limit_ids=[];track_thresholds={}
    last=aligned[-1];edge=tuple(last[1][i]-last[0][i] for i in (0,1))
    guard_den=_cross((0,0),edge,axis)
    width,height=config['reference_size']
    pixel_sections=[[(p[0]*width,p[1]*height) for p in pair] for pair in aligned]
    side_edges=[(a[i],b[i]) for a,b in zip(pixel_sections,pixel_sections[1:]) for i in (0,1)]
    pixel_axis=(axis[0]*width,axis[1]*height)
    pixel_edge=(edge[0]*width,edge[1]*height)
    guard_width=abs(_cross((0,0),pixel_edge,pixel_axis))/math.hypot(*pixel_axis)
    edge_margin=config.get('rules',{}).get('queue_edge_margin_box_widths',1.)
    border_ids=[];support_thresholds={};unlocated_ids=[]
    # Trackers may predict a box a fraction of a pixel past the frame edge.
    # One such person must not invalidate every other observation's geometry.
    edge_tolerance=float(config.get('rules',{}).get('footpoint_edge_tolerance_px',2.))
    for observation in observations:
        identity=observation.track_id
        if identity is None or identity in seen:return unknown('Missing or duplicate track identity',True)
        seen.add(identity)
        box=observation.box
        if len(box)!=4 or any(not _number(v) for v in box) or box[0]>=box[2] or box[1]>=box[3]:
            return unknown('Invalid observed box',True)
        foot=((box[0]+box[2])/2,box[3])
        if not (-edge_tolerance<=foot[0]<=width+edge_tolerance and -edge_tolerance<=foot[1]<=height+edge_tolerance):
            # The visible feet are outside the frame: location unknown, so the
            # person is neither counted nor allowed to link others.
            unlocated_ids.append(identity);continue
        point=(min(max(foot[0],0.),width)/width,min(max(foot[1],0.),height)/height)
        band=next((i for i,polygon in enumerate(polygons) if _in_polygon(point,polygon)),None)
        offset=tuple(point[i]-last[0][i] for i in (0,1))
        guard_u=_cross((0,0),offset,axis)/guard_den
        guard_t=_cross((0,0),edge,offset)/guard_den
        beyond=band is None and guard_t>1e-9 and -1e-9<=guard_u<=1+1e-9
        border=False
        if band is None and not beyond:
            # Strict distance counts retain their original geometry. Border
            # evidence is admitted only to the connected slow-dwell queue test.
            excluded+=1
            forward=_distance(point,sections[0])*_distance(target,sections[0])>=-1e-12
            # Cross-section endpoints establish distance, not an exact queue
            # silhouette. Nearby support still needs long dwell and connection.
            slack=max(max(0.,edge_margin)*min(box[2]-box[0],.5*(box[3]-box[1])),
                      config.get('rules',{}).get('queue_support_body_heights',.85)*(box[3]-box[1]))
            pixel_point=((box[0]+box[2])/2,box[3])
            gap=min(_segment_distance(pixel_point,a,b) for a,b in side_edges)
            if guard_t>=0:gap=min(gap,max(-guard_u,guard_u-1,0)*guard_width)
            border=forward and slack>0 and gap<=slack
            if not border:continue
        if not _number(observation.confidence) or observation.confidence<config['confidence']:
            return unknown('Unreliable observation inside the distance corridor',True)
        if border:
            border_ids.append(identity)
            support_thresholds[identity]=max((value for value,line in zip(values,sections[1:])
                if _distance(point,line)*_distance(origin,line)<=1e-12),default=0)
            continue
        queue_ids.append(identity)
        if border:border_ids.append(identity)
        elif beyond:beyond_ids.append(identity)
        else:counts[band]+=1;included_ids.append(identity)
        threshold=0
        for value,line in zip(values,sections[1:]):
            if _distance(point,line)*_distance(origin,line)<=1e-12:threshold=max(threshold,value)
        track_thresholds[identity]=threshold
        if not border:reached=max(reached,threshold)
        if threshold>=values[-1]:at_limit_ids.append(identity)
    totals=[];running=0
    for count in counts:running+=count;totals.append(running)
    return {'status':'observed_only','distance_mode':setting['mode'],
            'label':'User-defined metres' if setting['mode']=='user_defined' else 'User-supplied measured metres',
            'bands':[{'from_m':low,'to_m':high,'observed_people':count} for low,high,count in zip([0]+values[:-1],values,counts)],
            'within':{format(value,'g'):total for value,total in zip(values,totals)},
            'observed_people':running,'excluded_outside_corridor':excluded,'reached_m':reached,
            'observed_track_ids':included_ids,
            'queue_candidate_track_ids':queue_ids,'beyond_max_track_ids':beyond_ids,
            'beyond_max_people':len(beyond_ids),'at_or_beyond_max_track_ids':at_limit_ids,
            'track_reached_m':track_thresholds,'max_reference_m':values[-1],
            'queue_border_candidate_track_ids':border_ids,
            'unlocated_track_ids':unlocated_ids,
            'edge_tolerance_px':edge_tolerance,
            'support_track_reached_m':support_thresholds,
            'queue_border_policy':'Nearby body-scale support requires long low-motion dwell and start connection before queue admission; raw distance bins unchanged',
            'boundary_convention':'[start,first], (first,second], (second,last]',
            'corridor':'Adjacent user reference endpoints joined by straight sides',
            'scope':'Current observed tracks only; not confirmed queue occupancy or hidden people',
            'queue_people':None,'expected_wait_s':None,'interpolation':'none',
            'overflow_guard':'Final-line width continued along corridor axis in image space; no distance beyond max is inferred'}


def queue_congestion(config,distance_counts,queue):
    """Cap queue distance at the final reference; never classify raw passers."""
    setting=(config.get('web_calibration') or {}).get('distance_setting') or {}
    values=[setting.get('values',{}).get(key) for key in ('5','10','15')]
    result={'status':'unknown','label':'미산정','level':None,'reached_m':None,
            'limit_m':values[-1],'distance_mode':setting.get('mode'),
            'at_or_beyond_max':None,'overflow_candidate_track_ids':[]}
    if distance_counts['status']!='observed_only':return result
    candidates=set(queue.get('distance_evidence_track_ids',queue.get('candidate_track_ids',[])))
    thresholds={**distance_counts.get('support_track_reached_m',{}),**distance_counts.get('track_reached_m',{})}
    limit_ids={identity for identity in candidates if thresholds.get(identity,0)>=values[-1]}
    # A positive confirmed threshold remains observable when other queue counts
    # are pending. Absence is not asserted while observations are uncertain.
    if not limit_ids and queue.get('queue_people_estimate') is None:return result
    reached=max((thresholds.get(identity,0) for identity in candidates),default=0)
    index=sum(reached>=value for value in values)
    result.update(status='provisional_estimate',label=('여유','보통','혼잡','매우 혼잡')[index],
                  level=('clear','moderate','congested','very_congested')[index],
                  reached_m=min(reached,values[-1]),at_or_beyond_max=bool(limit_ids),
                  overflow_candidate_track_ids=sorted(limit_ids))
    return result


class CorridorQueueEstimator:
    """Provisional slow-dwell candidates, not independently verified waiters."""
    def __init__(self,config):
        rules=config['rules']
        self.confirm=rules.get('waiting_confirm_s',3.)
        self.window=rules.get('motion_window_s',1.)
        self.min_span=rules.get('motion_min_span_s',.3)
        self.slow=rules.get('slow_speed_body_heights_s',.35)
        self.gap=rules['max_observation_gap_s']
        self.grace=rules.get('occlusion_grace_s',1.5)
        self.link_gap=rules.get('queue_link_body_heights',1.5)
        self.lateral_gap=rules.get('queue_lateral_body_heights',.75)
        self.advance_duration=rules.get('queue_advance_grace_s',2.)
        self.advance_speed=rules.get('queue_advance_speed_body_heights_s',1.5)
        self.walk_span=rules.get('queue_walk_min_span_s',1.)
        self.walk_speed=rules.get('queue_walk_net_speed_body_heights_s',.15)
        self.rejoin_gap=rules.get('queue_rejoin_gap_s',.75)
        self.walk_displacement=rules.get('queue_walk_min_displacement_body_heights',.25)
        # A queue member that shuffles forward and stops again is re-admitted
        # after a shorter dwell than a newcomer, if it stops within this memory.
        self.member_memory=float(rules.get('queue_member_memory_s',0.))
        self.member_rejoin=float(rules.get('queue_member_rejoin_dwell_s',self.confirm))
        # Slow people just beside the drawn corridor that link to the queue.
        self.border_confirm=float(rules.get('queue_border_confirm_s',self.confirm))
        self.handover_until=-math.inf
        width,height=config['reference_size']
        lines=(config.get('web_calibration') or {}).get('lines',{})
        self.start=[(p[0]*width,p[1]*height) for p in lines.get('queue_start',[])]
        end=[(p[0]*width,p[1]*height) for p in lines.get('15',[])]
        self.axis=None
        if len(self.start)==len(end)==2:
            delta=tuple(sum(p[i] for p in end)/2-sum(p[i] for p in self.start)/2 for i in (0,1))
            length=math.hypot(*delta)
            if length>0:self.axis=tuple(v/length for v in delta)
        self.tracks={};self.lost={};self.duplicate_pairs={}

    @staticmethod
    def _motion(history):
        """Body-normalized travel using equal source-time bins, not frame count.

        Per-frame box jitter otherwise accumulates faster at high camera FPS.
        Median positions suppress small alternating localization errors without
        changing track identity, calibration or observations used for crossing.
        """
        buckets={}
        for t,point,height in history:
            buckets.setdefault(math.floor(t/.2+1e-9),[]).append((t,point,height))
        samples=[(median(s[0] for s in values),
                  (median(s[1][0] for s in values),median(s[1][1] for s in values)),
                  median(s[2] for s in values)) for values in buckets.values()]
        if len(samples)<2:return 0.,0.,0.
        span=samples[-1][0]-samples[0][0]
        path=sum(math.dist(a[1],b[1])/((a[2]+b[2])/2) for a,b in zip(samples,samples[1:]))
        net=math.dist(samples[-1][1],samples[0][1])/((samples[-1][2]+samples[0][2])/2)
        return span,path,net

    def _unique_members(self,t,identities,observations,preferred=()):
        """Suppress persistent near-identical queue boxes, not all overlapping people."""
        boxes={o.track_id:o for o in observations}
        ordered=sorted(identities,key=lambda identity:(identity not in preferred,self.tracks[identity]['slow_since']
            if self.tracks[identity]['slow_since'] is not None else t,-boxes[identity].confidence,identity))
        kept=[];duplicates=[]
        active={key:value for key,value in self.duplicate_pairs.items() if t-value[1]<=self.rejoin_gap}
        for identity in ordered:
            box=boxes[identity].box;state=self.tracks[identity];_,point,height=state['history'][-1]
            duplicate=False
            for other in kept:
                b=boxes[other].box;_,p,h=self.tracks[other]['history'][-1]
                intersection=max(0,min(box[2],b[2])-max(box[0],b[0]))*max(0,min(box[3],b[3])-max(box[1],b[1]))
                union=(box[2]-box[0])*(box[3]-box[1])+(b[2]-b[0])*(b[3]-b[1])-intersection
                key=tuple(sorted((identity,other)));previous=self.duplicate_pairs.get(key)
                overlap_min=.4 if previous and t-previous[1]<=self.rejoin_gap else .5
                if not (union and intersection/union>=overlap_min and .8<=height/h<=1.25
                        and math.dist(point,p)<=.15*min(height,h)):continue
                since=previous[0] if previous and t-previous[1]<=self.rejoin_gap else t
                duration=(previous[2] if previous and t-previous[1]<=self.rejoin_gap else 0.)
                if previous and t-previous[1]<=self.gap:duration+=t-previous[1]
                active[key]=(since,t,duration)
                if duration+1e-9>=.5:
                    duplicates.append(identity);duplicate=True;break
            if not duplicate:kept.append(identity)
        self.duplicate_pairs=active
        return sorted(kept),sorted(duplicates)

    def _connected(self,identities,retained=()):
        """Start connection plus currently observed, mature prior queue members.

        A missing head is not evidence that everyone still standing behind it
        has left. Retained anchors must pass this frame's motion/geometry tests.
        """
        connected=set(retained).intersection(identities)
        for identity in identities:
            _,point,height=self.tracks[identity]['history'][-1]
            a,b=self.start;edge=tuple(b[i]-a[i] for i in (0,1))
            u=max(0.,min(1.,sum((point[i]-a[i])*edge[i] for i in (0,1))/sum(v*v for v in edge)))
            nearest=tuple(a[i]+u*edge[i] for i in (0,1))
            if math.dist(point,nearest)<=self.link_gap*height:connected.add(identity)
        # Expand in rounds so observation order cannot affect membership.
        while True:
            added=set()
            for identity in set(identities)-connected:
                _,point,height=self.tracks[identity]['history'][-1]
                for other in connected:
                    _,previous,other_height=self.tracks[other]['history'][-1]
                    scale=max(height,other_height)
                    delta=tuple(point[i]-previous[i] for i in (0,1))
                    lateral=abs(delta[0]*self.axis[1]-delta[1]*self.axis[0])
                    if math.hypot(*delta)<=self.link_gap*scale and lateral<=self.lateral_gap*scale:
                        added.add(identity);break
            if not added:return connected
            connected.update(added)

    def update(self,t,observations,distance_counts,reset=False):
        # A single unusable observation frame is not a scene change. Hold the
        # queue history; per-track gap limits still expire stale evidence.
        held=(not reset and distance_counts['status']!='observed_only'
              and distance_counts.get('transient') and self.axis is not None)
        if not held and (reset or distance_counts['status']!='observed_only' or self.axis is None):
            self.tracks.clear();self.lost.clear();self.duplicate_pairs.clear()
        if distance_counts['status']!='observed_only' or self.axis is None:
            return {'status':'unknown','queue_people_estimate':None,'candidate_people':None,
                    'reason':distance_counts.get('reason') or 'Queue start/direction unavailable',
                    'history_held':bool(held),
                    'label':'Heuristic connected queue estimate'}
        unlocated=sorted(distance_counts.get('unlocated_track_ids',[]))
        current=set(distance_counts.get('queue_candidate_track_ids',distance_counts['observed_track_ids']))
        evidence=current | set(distance_counts.get('queue_border_candidate_track_ids',[]))
        # An unlocated foot is treated like a short occlusion of that track.
        all_visible={o.track_id for o in observations}-set(unlocated)
        for identity,state in list(self.tracks.items()):
            if identity not in evidence:
                # A visible departure from the corridor differs from disappearance.
                if state.get('member') and identity not in all_visible:
                    self.lost.setdefault(identity,t+self.grace)
                if identity not in all_visible and t-state['last_t']<=self.rejoin_gap:continue
                del self.tracks[identity]
        self.lost={identity:until for identity,until in self.lost.items() if t<until and identity not in all_visible}
        # A replacement ID must not erase a nearby disappeared walker's dwell
        # requirement. This is conservative uncertainty, not identity matching:
        # do not merge IDs, counts, hidden people or crossing trajectories.
        missing_walkers=[state['history'][-1] for identity,state in self.tracks.items()
            if identity not in all_visible and state.get('walked') and state['history']
            and 0<t-state['last_t']<=self.rejoin_gap]
        walk_rechecks=set()
        for observation in observations:
            if observation.track_id in self.tracks or observation.track_id not in evidence:continue
            box=observation.box;point=((box[0]+box[2])/2,box[3]);height=max(box[3]-box[1],1.)
            if any(.8<=height/old_height<=1.25 and math.dist(point,old_point)<=.5*min(height,old_height)
                   for _,old_point,old_height in missing_walkers):walk_rechecks.add(observation.track_id)
        # Only right after a source blackout (black frames) the tracker may re-number
        # standing people. A new ID at a vanished member's exact spot and size takes
        # over that member's state; outside this window IDs are never merged.
        handed=[]
        if t<=self.handover_until:
            vanished={identity:state for identity,state in self.tracks.items()
                      if identity not in all_visible and state.get('member') and state['history']}
            for observation in sorted(observations,key=lambda o:o.track_id):
                identity=observation.track_id
                if identity in self.tracks or identity not in evidence or not vanished:continue
                box=observation.box;point=((box[0]+box[2])/2,box[3]);height=max(box[3]-box[1],1.)
                match=min(((math.dist(point,state['history'][-1][1]),old) for old,state in vanished.items()
                           if .67<=height/state['history'][-1][2]<=1.5
                           and math.dist(point,state['history'][-1][1])<=.5*min(height,state['history'][-1][2])),default=None)
                if match is None:continue
                self.tracks[identity]=self.tracks.pop(match[1]);vanished.pop(match[1]);self.lost.pop(match[1],None)
                handed.append(identity)
        candidates=[];pending=[];moving=[];advancing=[];slow_observed=[];post_walk_pending=[]
        for observation in observations:
            identity=observation.track_id
            if identity not in evidence:continue
            box=observation.box;point=((box[0]+box[2])/2,box[3]);height=max(box[3]-box[1],1.)
            state=self.tracks.get(identity)
            rejoin=False
            if state is not None and self.gap<t-state['last_t']<=self.rejoin_gap and (state['member'] or state.get('walked')):
                _,previous,previous_height=state['history'][-1]
                rejoin=(math.dist(point,previous)<=.5*max(height,previous_height)
                        and .67<=height/previous_height<=1.5)
            if state is None or (t-state['last_t']>self.gap and not rejoin):
                state={'history':deque(),'last_t':t,'slow_since':None,'floor':t,'candidate':False,
                       'member':False,'advance_since':None,'travel':deque(),'walked':identity in walk_rechecks,
                       'id_change_recheck':identity in walk_rechecks}
                self.tracks[identity]=state
            elif rejoin and state.get('walked'):
                # Preserve the known walk, never count the invisible gap as dwell.
                state['history'].clear();state['travel'].clear()
                state['slow_since']=None;state['floor']=t;state['candidate']=False
            state['last_t']=t;history=state['history'];history.append((t,point,height))
            travel=state['travel'];travel.append((t,point,height))
            while len(travel)>1 and t-travel[1][0]>=self.confirm:travel.popleft()
            while len(history)>1 and t-history[1][0]>=self.window:history.popleft()
            span=t-history[0][0]
            if span+1e-9<self.min_span:
                pending.append(identity)
                if state.get('walked'):post_walk_pending.append(identity)
                continue
            # Pixel motion divided by local body height compensates partly for scale.
            # It is not a metric speed or a perspective calibration.
            motion_span,path,window_net=self._motion(history)
            speed=path/motion_span if motion_span>0 else 0.
            travel_span=t-travel[0][0]
            travel_motion_span,_,net=self._motion(travel)
            # Net progress is stable under sampling noise; dividing by raw
            # zigzag path length can make a steady passer look stationary.
            sustained_walk=(travel_span>=self.walk_span and speed>.1 and travel_motion_span>0
                            and net/travel_motion_span>self.walk_speed)
            if speed>self.slow or sustained_walk:
                delta=tuple(point[i]-history[0][1][i] for i in (0,1))
                displacement=math.hypot(*delta)
                toward_start=-sum(delta[i]*self.axis[i] for i in (0,1))
                if (state['member'] and state['candidate'] and speed<=self.advance_speed and displacement>0
                        and toward_start/displacement>=.8):
                    if state['advance_since'] is None:state['advance_since']=t
                    if t-state['advance_since']<=self.advance_duration:
                        candidates.append(identity);advancing.append(identity);continue
                if state['member']:state['member_left_t']=t
                state['slow_since']=None;state['floor']=t;state['candidate']=False;moving.append(identity)
                state['member']=False;state['advance_since']=None
                # Box jitter or height change can exceed the slow path speed while
                # the feet stay put. Only real travel requires the post-walk dwell.
                if speed>2*self.slow or max(window_net,net)>=self.walk_displacement:state['walked']=True
                continue
            state['advance_since']=None
            if state['slow_since'] is None:state['slow_since']=max(history[0][0],state['floor'])
            confirm=self.confirm
            if state.get('walked'):
                left=state.get('member_left_t')
                if left is not None and t-left<=self.member_memory:confirm=self.member_rejoin
            elif identity not in current:confirm=self.border_confirm
            state['candidate']=t-state['slow_since']+1e-9>=confirm
            if state.get('walked') and not state['candidate']:
                pending.append(identity);post_walk_pending.append(identity);continue
            if state['candidate']:state['walked']=False;state['id_change_recheck']=False
            slow_observed.append(identity)
            if state['candidate']:candidates.append(identity)
            else:pending.append(identity)
        # Outside tracks must mature before linking; they are never counted.
        # A standing person already linked to the queue stays linked while still
        # slow and visible, even before the 3 s confirmation; otherwise one
        # occluded or re-identified head person disconnects everyone behind.
        retained=[identity for identity in dict.fromkeys(candidates+slow_observed) if self.tracks[identity]['member']]
        connected=self._connected(candidates+[identity for identity in pending
            if identity in current and identity not in post_walk_pending],retained)
        # A paused walker can change the count only if, once confirmed, it would
        # link to the start-connected queue. One far from it is not uncertainty
        # about the current queue; it still cannot be counted or link others.
        reach=self._connected(candidates+pending,retained) if post_walk_pending else set()
        post_walk_unlinked=sorted(set(post_walk_pending)-reach)
        post_walk_pending=[identity for identity in post_walk_pending if identity in reach]
        # Distance reach is an observed lower bound, not an exact queue count.
        # Use connected low-motion tracks after the motion window is available;
        # do not require the separate three-second population confirmation.
        support=set(candidates)-current
        admitted=current | support
        distance_evidence=sorted(set(slow_observed+advancing) & connected & admitted)
        _,duplicates=self._unique_members(t,sorted(evidence & all_visible & set(self.tracks)),observations,
                                         preferred=set(distance_evidence))
        duplicates=sorted(set(duplicates) & set(distance_evidence))
        distance_evidence=sorted(set(distance_evidence)-set(duplicates))
        disconnected=sorted(set(candidates+pending)-connected)
        bridge_ids=sorted(identity for identity in candidates if identity in connected and identity not in current)
        confirmed=[identity for identity in candidates if identity in distance_evidence]
        # The displayed count and distance use the same observed queue members.
        # Longer dwell confirms stationary newcomers; observed walkers must
        # complete that dwell before contributing to count, distance or links.
        candidates=distance_evidence
        pending=[identity for identity in pending if identity in connected and identity in current and identity not in candidates]
        advancing=[identity for identity in advancing if identity in connected and identity in current]
        moving=[identity for identity in moving if identity in current]
        disconnected=[identity for identity in disconnected if identity in current]
        for identity,state in self.tracks.items():
            if identity in all_visible:state['member']=identity in candidates
        # A broken start connection cannot establish that the visible queue is empty.
        # A hidden member whose spot is now taken by a counted (re-identified)
        # person is not added again.
        visible_feet=[self.tracks[identity]['history'][-1] for identity in candidates]
        occluded=sorted(identity for identity in self.lost if identity not in candidates and identity in self.tracks
            and self.tracks[identity]['history'] and not any(
                math.dist(self.tracks[identity]['history'][-1][1],point)<=.5*max(height,self.tracks[identity]['history'][-1][2])
                for _,point,height in visible_feet))
        uncertain=bool(pending or post_walk_pending or self.lost or unlocated or (disconnected and not candidates))
        return {'status':'collecting_evidence' if uncertain else 'provisional_estimate',
                'queue_people_estimate':None if uncertain else len(candidates),
                # Members hidden for at most occlusion_grace_s (never seen leaving)
                # still stand in the queue; the minimum keeps them instead of dipping.
                'candidate_people':len(candidates)+len(occluded),'candidate_track_ids':candidates,
                'occluded_member_people':len(occluded),'occluded_member_track_ids':occluded,
                'confirmed_people':len(confirmed),'confirmed_track_ids':confirmed,
                'retained_anchor_track_ids':sorted(set(retained)&set(candidates)),
                'support_member_track_ids':sorted(set(candidates)-current),
                'suppressed_duplicate_track_ids':duplicates,
                'distance_evidence_track_ids':distance_evidence,
                'distance_evidence_min_span_s':self.min_span,
                'pending_track_ids':pending,'moving_track_ids':moving,
                'post_walk_pending_track_ids':sorted(post_walk_pending),
                'post_walk_unlinked_track_ids':post_walk_unlinked,
                'id_change_recheck_track_ids':sorted(identity for identity in post_walk_pending
                    if self.tracks[identity].get('id_change_recheck')),
                'disconnected_track_ids':disconnected,'advancing_track_ids':advancing,
                'border_candidate_track_ids':[], 'connection_only_track_ids':sorted(set(bridge_ids)-set(candidates)),
                'temporarily_missing_track_ids':sorted(self.lost),
            'blackout_handover_track_ids':sorted(handed),
                'unlocated_track_ids':unlocated,
                'label':'Observed start-connected low-motion queue; sustained walkers excluded; queue intent not verified',
                'waiting_confirm_s':self.confirm,'slow_speed_body_heights_s':self.slow,
                'scope':'Core corridor plus nearby long-dwell connected queue support; distant, moving and disconnected people excluded'}


def service_start_estimates(config,inside,external):
    """Use the repository's original waiting-time criteria unchanged."""
    from cctv.usage import queue_estimates
    return queue_estimates(config,inside,external)


def distance_wait_estimate(config,distance_counts,queue):
    """Original distance-band labels from connected low-motion observations.

    Ranges are not point estimates. Confirmed positive distance thresholds
    remain valid lower bounds when other members are still unconfirmed.
    """
    result={'expected_wait_s':None,'display':'미산정','status':'unknown',
            'method':'distance_bands','include_internal_wait':False,
            'lower_bound_s':None,'upper_bound_s':None,'missing':['stable_queue_evidence']}
    if distance_counts['status']!='observed_only':return result
    setting=config['web_calibration']['distance_setting']
    values=[setting['values'][key] for key in ('5','10','15')]
    thresholds={**distance_counts.get('support_track_reached_m',{}),**distance_counts.get('track_reached_m',{})}
    evidence=queue.get('distance_evidence_track_ids',queue.get('candidate_track_ids',[]))
    reached=max((thresholds.get(identity,0) for identity in evidence),default=0)
    band=sum(reached>=value for value in values)
    # A minimum (still-confirming) queue still gets its distance band as a lower bound.
    if band==0 and queue.get('queue_people_estimate') is None and not queue.get('candidate_track_ids'):return result
    result.update(display=('5분 미만','5분 이상','10분 이상','15분 이상')[band],
                  status='distance_band_estimate',lower_bound_s=(0,300,600,900)[band],
                  upper_bound_s=300 if band==0 else None,missing=[],
                  evidence_track_ids=list(evidence),
                  distance_mode=setting['mode'],reached_m=min(reached,values[-1]),
                  provisional=queue.get('queue_people_estimate') is None)
    if result['provisional'] and band==0:
        # Uncertain members may extend past 5 m: shown, but with no upper bound.
        result.update(status='provisional_distance_band',upper_bound_s=None)
    return result


class LineCrossingEngine:
    """Count finite boundary crossings in their first observed source frame."""
    def __init__(self, config):
        self.config=copy.deepcopy(config)
        # Queue analysis needs only the queue/distance lines; finite-line entry
        # counting runs only when a valid boundary and direction were given.
        self.boundary=self.config.get('boundary') if self.config.get('entry_direction') else None
        self.inside_sign=1 if self.boundary and _distance(self.config['entry_direction'][1],self.boundary)>0 else -1
        rules=self.config['rules']
        self.confirm=0.
        self.margin=0.
        self.max_gap=float(rules['max_observation_gap_s'])
        self.forget=float(rules['forget_track_s'])
        self.rearm_body_heights=rules.get('crossing_rearm_body_heights',.12)
        self.short_gap=rules.get('crossing_short_gap_s',.75)
        self.tracks={};self.entries=0;self.exits=0;self.last_time=None
        # 'doorway' (shipped config): people usually vanish into a dark doorway
        # before their feet pass the line, so an entry is counted when a track
        # coming from outside ends at the door. 'finite_line' is the older rule.
        self.method=rules.get('entry_exit_method','finite_line')
        if self.method not in ('doorway','finite_line'):raise ValueError('Unknown entry_exit_method')
        self.door=DoorCounter(self.config) if self.boundary and self.method=='doorway' else None
        self.last_output=None;self.blank_since=None;self.blank_offset=0.;self.last_blank_t=None;self.last_real_t=None
        self.complete=True;self.uncertainty=set()
        self.queue_estimator=CorridorQueueEstimator(self.config)
        self.crossing_counts={key:0 for key in ('candidate_crossings','confirmed','unconfirmed_origin',
                            'unconfirmed_destination','returned_to_origin','interrupted_by_source_reset',
                            'suppressed_boundary_jitter','short_gap_crossings','suppressed_box_extent_change',
                            'suppressed_track_jump')}
        self.recent_crossings=deque(maxlen=16)
        # Line-independent recent observations. When queue/distance lines are
        # applied or changed mid-run, the new estimator replays them so dwell
        # evidence observed before the lines existed is not discarded.
        self.queue_replay=deque()
        self.queue_replay_s=float(rules.get('waiting_confirm_s',3.))+float(rules.get('motion_window_s',1.))+2.

    def replay_queue_history(self,frames):
        """Rebuild queue dwell evidence from recent frames under this config."""
        for t,observations in frames:
            self.queue_estimator.update(t,observations,observed_distance_occupancy(self.config,observations),False)
            self.queue_replay.append((t,observations))

    def _resolve_crossing_probe(self,state,outcome,t):
        probe=state.pop('crossing_probe',None)
        if probe is None:return False
        self.crossing_counts[outcome]+=1
        self.recent_crossings.append({**probe,'outcome':outcome,'resolved_at_s':t})
        if outcome in ('unconfirmed_destination','interrupted_by_source_reset'):
            self.complete=False;self.uncertainty.add('unconfirmed_crossing')
        return True

    def _short_gap_matches(self,state,p,body_height,t,observations,identity):
        """Conservative same-ID continuity only; never merge a new identity."""
        gap=t-state['last_t']
        width,height=self.config['reference_size']
        before=(state['point'][0]*width,state['point'][1]*height)
        after=(p[0]*width,p[1]*height)
        old_height=state['reference_height'];scale=max(body_height,old_height)
        line=[(a[0]*width,a[1]*height) for a in self.boundary]
        if not (gap<=self.short_gap and .67<=body_height/old_height<=1.5
                and math.dist(before,after)<=scale*min(.75,2*gap)
                and max(_segment_distance(point,*line) for point in (before,after))<=scale):return False
        for other in observations:
            if other.track_id==identity:continue
            box=other.box
            if len(box)!=4 or any(not _number(v) for v in box):continue
            point=((box[0]+box[2])/2,box[3]);other_height=box[3]-box[1]
            if other_height>0 and math.dist(point,after)<.3*min(body_height,other_height):return False
        return True

    def consume(self,result):
        t=result['source_time_s']
        if not _number(t) or (self.last_time is not None and t<=self.last_time):
            raise ValueError('Source time must increase')
        # A black/blank source frame shows nobody. People do not vanish, so the last
        # result is held (marked) for a short while and time stays continuous;
        # tracks, dwell and crossings are left untouched.
        if result.get('source_blank') and getattr(self,'last_output',None) is not None and not result.get('counter_reset_required'):
            hold=float(self.config['rules'].get('source_blank_hold_s',3.))
            if self.blank_since is None:self.blank_since=t
            if t-self.blank_since<=hold and t-self.last_time<=self.max_gap:
                self.last_time=t;self.last_blank_t=t
                held=copy.deepcopy(self.last_output)
                held['snapshot']['source_time_s']=t;held['entry_exit_events']=[]
                held['source_blank']=True;held['queue_estimate']['source_blank_held']=True
                return held
        source_reset=bool(result.get('counter_reset_required') or (self.last_time is not None and t-self.last_time>self.max_gap))
        # The queue estimator sees held blank time as if it never passed, so dwell and
        # rejoin limits continue from the last real picture.
        if self.last_blank_t is not None:
            self.blank_offset+=self.last_blank_t-self.last_real_t;self.last_blank_t=None
            self.queue_estimator.handover_until=t-self.blank_offset+float(self.config['rules'].get('blackout_handover_s',1.))
        self.last_real_t=t
        if source_reset:
            for state in self.tracks.values():self._resolve_crossing_probe(state,'interrupted_by_source_reset',t)
            if self.door:self.door.reset()
            self.tracks.clear();self.complete=False;self.uncertainty.add('source_continuity_lost')
        self.last_time=t
        for state in self.tracks.values():
            if t-state['last_t']>self.max_gap:self._resolve_crossing_probe(state,'unconfirmed_destination',t)
        self.tracks={identity:state for identity,state in self.tracks.items() if t-state['last_t']<=self.forget}
        events=[];line_events=[];seen=set();duplicates=set();observations=[]
        for observation in result['observations']:
            identity=observation.track_id
            if identity in seen:duplicates.add(identity)
            seen.add(identity);observations.append(observation)
        if duplicates:
            self.complete=False;self.uncertainty.add('duplicate_track_ids')
            for identity in duplicates:self.tracks.pop(identity,None)
        width,height=self.config['reference_size'];door_points=[]
        for observation in observations:
            identity=observation.track_id
            if identity is None or identity in duplicates:continue
            box=observation.box
            if len(box)!=4 or any(not _number(v) for v in box) or box[0]>=box[2] or box[1]>=box[3]:
                self.tracks.pop(identity,None);self.complete=False;self.uncertainty.add('invalid_observation');continue
            p=((box[0]+box[2])/(2*width),box[3]/height)
            if not all(0<=v<=1 for v in p) or not _number(observation.confidence) or observation.confidence<self.config['confidence']:
                self.tracks.pop(identity,None);self.complete=False;self.uncertainty.add('unreliable_observation');continue
            if self.boundary is None:continue
            door_points.append((identity,((box[0]+box[2])/2,box[3]),box[3]-box[1]))
            distance=_distance(p,self.boundary)
            pixel_point=(p[0]*width,p[1]*height)
            pixel_line=[(a[0]*width,a[1]*height) for a in self.boundary]
            body_height=box[3]-box[1]
            pixel_distance=_distance(pixel_point,pixel_line)
            side=0 if abs(distance)<=1e-12 else (1 if distance>0 else -1)
            state=self.tracks.get(identity)
            reference_height=state['reference_height'] if state else body_height
            clearance=max(2.,max(body_height,reference_height)*self.rearm_body_heights)
            bridged=False
            if state and t-state['last_t']>self.max_gap:
                self.complete=False;self.uncertainty.add('track_observation_gap')
                bridged=self._short_gap_matches(state,p,body_height,t,observations,identity)
                if not bridged:self.tracks.pop(identity);state=None
            crossed=bool(state and _intersects(state['point'],p,self.boundary))
            if state and crossed:
                old_box=state.get('box',box);scale=max(body_height,state['body_height'])
                top_motion=math.dist(((old_box[0]+old_box[2])/2,old_box[1]),
                                     ((box[0]+box[2])/2,box[1]))
                extent_change=(abs(body_height-state['body_height'])>=.35*scale
                               and top_motion<=.05*scale)
                displacement=math.dist(pixel_point,(state['point'][0]*width,state['point'][1]*height))
                # Reject only gross relocation; tolerate fast motion and small boxes.
                track_jump=displacement>scale*max(2.5,3*(t-state['last_t']))
                if extent_change or track_jump:
                    reason='suppressed_track_jump' if track_jump else 'suppressed_box_extent_change'
                    self.crossing_counts[reason]+=1
                    if side and state['side'] and side!=state['side']:
                        self.crossing_counts['candidate_crossings']+=1
                    self.complete=False;self.uncertainty.add('discontinuous_track_crossing' if track_jump else 'ambiguous_box_extent_crossing')
                    # Reset the origin even when relocation lands exactly ON the
                    # line; a later tiny step cannot complete that false crossing.
                    state=None
            if state is None:
                clearance=max(2.,body_height*self.rearm_body_heights)
                self.tracks[identity]={'side':side,'armed_side':side if abs(pixel_distance)>=clearance else 0,
                    'point':p,'last_t':t,'touch':False,'body_height':body_height,
                    'reference_height':body_height,'destination':None,'box':list(box)}
                continue
            if side==0:
                # Touch alone does not count. Preserve the originating side.
                state['touch']=crossed
            else:
                raw_crossing=state['side'] and side!=state['side'] and (crossed or state['touch'])
                if raw_crossing:self.crossing_counts['candidate_crossings']+=1
                if raw_crossing and state['armed_side'] and side!=state['armed_side']:
                    kind='entry' if side==self.inside_sign else 'exit'
                    if self.door is None:
                        if kind=='entry':self.entries+=1
                        else:self.exits+=1
                    (events if self.door is None else line_events).append({'type':kind,'track_id':identity,'time_s':t,
                                   'frame':result['source_frame_index'],'mode':'finite_line_crossing',
                                   'continuity':'short_same_id_gap' if bridged else 'direct_observation'})
                    self.crossing_counts['confirmed']+=1
                    if bridged:self.crossing_counts['short_gap_crossings']+=1
                    self.recent_crossings.append({'track_id':identity,'crossed_at_s':t,
                        'resolved_at_s':t,'outcome':'confirmed','from_point':list(state['point']),
                        'to_point':list(p)})
                    state['armed_side']=0;state['destination']=side
                elif raw_crossing and not state['armed_side']:
                    self.crossing_counts['suppressed_boundary_jitter']+=1
                    if state['destination'] is None:
                        self.crossing_counts['unconfirmed_origin']+=1
                        self.complete=False;self.uncertainty.add('unconfirmed_crossing_origin')
                if abs(pixel_distance)>=clearance:
                    if state['destination'] is not None and side!=state['destination']:
                        self.complete=False;self.uncertainty.add('reversal_before_boundary_clearance')
                    state['armed_side']=side;state['destination']=None
                state['side']=side;state['touch']=False
            state['point']=p;state['last_t']=t;state['body_height']=body_height;state['box']=list(box)
            if .67<=body_height/state['reference_height']<=1.5:
                state['reference_height']=.9*state['reference_height']+.1*body_height
        if self.door is not None:
            for event in self.door.update(t,door_points,source_reset):
                if event['type']=='entry':self.entries+=1
                else:self.exits+=1
                events.append({**event,'frame':result['source_frame_index'],'mode':'doorway'})
        initial=self.config.get('initial_inside')
        inside=initial+self.entries-self.exits if initial is not None and self.complete and self.boundary is not None else None
        if inside is not None and inside<0:
            inside=None;self.complete=False;self.uncertainty.add('initial_count_or_crossings_inconsistent')
        distance_counts=observed_distance_occupancy(self.config,observations)
        queue_t=t-self.blank_offset
        if source_reset:self.queue_replay.clear()
        self.queue_replay.append((queue_t,observations))
        while self.queue_replay and queue_t-self.queue_replay[0][0]>self.queue_replay_s:self.queue_replay.popleft()
        queue=self.queue_estimator.update(queue_t,observations,distance_counts,source_reset)
        congestion=queue_congestion(self.config,distance_counts,queue)
        estimates={'internal_waiting_estimate':None,'total_queue_estimate':None,
                   'available_stalls_estimate':None,'expected_wait_s':None}
        estimate=queue['queue_people_estimate']
        include_internal=self.config.get('include_internal_wait',False)
        if include_internal and inside is not None and estimate is not None:
            estimates=service_start_estimates(self.config,inside,estimate)
        wait={'expected_wait_s':estimates['expected_wait_s'],
              'status':'assumption_based_estimate' if estimates['expected_wait_s'] is not None else 'unknown',
              'include_internal_wait':True,
              'display':format(estimates['expected_wait_s']/60,'.1f')+'분' if estimates['expected_wait_s'] is not None else '미산정',
              'method':'legacy: (total_queue_estimate + 1) * average_stall_use_s / available_stalls',
              'label':'User assumptions and heuristic queue; not measured wait time',
              'missing':([] if estimates['expected_wait_s'] is not None else [key for key in ('available_stalls','average_stall_use_s') if self.config.get(key) is None]
                         +(['known_inside_count'] if inside is None else [])
                         +(['stable_queue_evidence'] if estimate is None else []))}
        if not include_internal:
            wait=distance_wait_estimate(self.config,distance_counts,queue)
        counting=self.boundary is not None
        snapshot={'source_time_s':t,'entries':self.entries if counting else None,'exits':self.exits if counting else None,
                  'inside_estimate':inside,'counts_complete':self.complete,
                  'queue_people':None,'waiting_total':None,'expected_wait_s':None,
                  'queue_people_estimate':estimate,**estimates,
                  'expected_wait_label':wait['display'],'wait_mode':'internal' if include_internal else 'distance',
                  'observed_corridor_people':distance_counts['observed_people'],
                  # Entry/exit counting stays computed but is not reported until it is validated.
                  'entry_exit_display':'enabled' if self.config.get('rules',{}).get('entry_exit_counting_enabled') is True else 'not_implemented',
                  'exit_display':'enabled' if self.config.get('rules',{}).get('exit_counting_enabled') is True else 'not_validated',
                  'entry_exit_method':self.method,
                  'measurement_status':'line_crossing; heuristic_queue; wait_'+('uses_user_assumptions' if include_internal else 'distance_bands')}
        output={'status':'line_crossing_only','snapshot':snapshot,'entry_exit_events':events,
                'distance_current':{'reached_m':distance_counts['reached_m'],'status':distance_counts['status'],
                                    'distance_mode':distance_counts['distance_mode'],
                                    'scope':'Farthest observed reference threshold, not measured queue length',
                                    'reason':distance_counts.get('reason')},
                'distance_occupancy':distance_counts,
                'queue_estimate':queue,'queue_congestion':congestion,'wait_estimate':wait,
                'crossing_diagnostics':{**self.crossing_counts,
                    'pending':sum('crossing_probe' in state for state in self.tracks.values()),
                    'footpoint_policy':'bounding_box_bottom_center','count_policy':'immediate_crossing_with_origin_clearance_and_spatial_rearm','side_confirm_s':self.confirm,
                    'rearm_body_heights':self.rearm_body_heights,'short_gap_limit_s':self.short_gap,
                    'boundary_margin_normalized':self.margin,'recent':list(self.recent_crossings),
                    'method':self.method,'finite_line_events':line_events,
                    'doorway':None if self.door is None else {'entries':self.door.entries,'exits':self.door.exits,
                        'relinked':self.door.relinked,'hidden_not_counted':self.door.hidden}},
                'calibration':copy.deepcopy(self.config.get('web_calibration')),
                'uncertainty_reasons':sorted(self.uncertainty)}
        self.last_output=output;self.blank_since=None
        return output
