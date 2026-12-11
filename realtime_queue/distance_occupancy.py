"""Observed queue occupancy between the EXISTING manual reference lines.

No pixel-to-metre conversion, new detector, inferred hidden people or fabricated
per-band waiting time. Candidate people remain separate from confirmed queues.
"""
from distance_demo import evaluate,point,signed,sub

LABEL='Manual reference-line occupancy; real metres require site measurements'
def unavailable(reason):
 return dict(status='unknown',reason=reason,confirmed_bins=None,confirmed_within=None,conditional_candidate_bins=None,conditional_candidate_within=None,label=LABEL)
def occupancy(snapshot,setting,source_key):
 record=dict(interval_end_s=snapshot['source_time_s'],detail=dict(state=snapshot))
 gate=evaluate(record,setting,source_key)
 if gate['reached_m'] is None:return unavailable(gate['reason'])
 geometry=snapshot['queue_geometry'];origin=point(setting['origin']);lines=[setting['lines'][str(m)] for m in (5,10,15)]
 target=tuple(sum(p[i] for p in lines[-1])/2 for i in (0,1));axis=sub(target,origin)
 confirmed=[p for p in geometry['points'] if geometry['version']==1 or p.get('track_id') in geometry['confirmed_roi_ids']]
 candidates=[p for p in geometry.get('candidates',[]) if p.get('included')]
 seen=set();groups=[]
 for observations in (confirmed,candidates):
  bins={'0_to_5':0,'5_to_10':0,'10_to_15':0,'beyond_15':0}
  for observation in observations:
   identity=observation.get('track_id')
   if identity is None or identity in seen:return unavailable('Missing or duplicate identity in queue geometry')
   seen.add(identity);p=point(observation['point'])
   if sum(a*b for a,b in zip(sub(p,origin),axis)) < -1e-12:return unavailable('Observed person is behind the manual origin; check waiting ROI')
   # Exact reference-line points belong to the nearer interval:
   # [origin,5], (5,10], (10,15], then beyond15.
   band=next((i for i,line in enumerate(lines) if signed(p,line)*signed(origin,line)>=-1e-12),3)
   bins[list(bins)[band]]+=1
  within={'5':bins['0_to_5'],'10':bins['0_to_5']+bins['5_to_10'],'15':bins['0_to_5']+bins['5_to_10']+bins['10_to_15']}
  groups.append((bins,within))
 return dict(status='observed_only',reason='Confirmed queues and conditional distance-only candidates are separate; hidden people are not counted',confirmed_bins=groups[0][0],confirmed_within=groups[0][1],conditional_candidate_bins=groups[1][0],conditional_candidate_within=groups[1][1],label=LABEL,source_time_s=snapshot['source_time_s'],boundary_convention='[origin,5], (5,10], (10,15], >15')
