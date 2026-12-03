"""Per-camera ByteTrack identities, PPE association and temporal region rules."""
from types import SimpleNamespace
import numpy as np


def inside(point, points):
    x,y=point;result=False
    for index,a in enumerate(points):
        b=points[index-1]
        if (a.y > y) != (b.y > y) and x < (b.x-a.x)*(y-a.y)/(b.y-a.y)+a.x:
            result=not result
    return result


class ProtectionEngine:
    def __init__(self):
        self.tracker=None
        self.last_time=None
        self.candidates={}
        self.cooldowns={}

    def reset(self):
        self.tracker=None;self.last_time=None;self.candidates.clear();self.cooldowns.clear()

    def track(self, detections, shape, timestamp, maximum_gap):
        from ultralytics.engine.results import Boxes
        from ultralytics.trackers.byte_tracker import BYTETracker
        if self.last_time is not None and timestamp-self.last_time > maximum_gap:
            self.reset()
        self.last_time=timestamp
        if self.tracker is None:
            self.tracker=BYTETracker(SimpleNamespace(track_high_thresh=.1,track_low_thresh=.05,
                new_track_thresh=.1,track_buffer=15,match_thresh=.8,fuse_score=True))
        people=[d for d in detections if d['class_name']=='person']
        array=np.array([[*d['bbox'],d['score'],0] for d in people],dtype=np.float32).reshape(-1,6)
        tracks=self.tracker.update(Boxes(array,shape[:2]).numpy())
        result=[]
        for track in tracks:
            result.append({'bbox':[float(v) for v in track[:4]],'track_id':int(track[4]),'score':float(track[5])})
        return result

    def evaluate(self, people, detections, width, height, timestamp, configuration, maximum_gap=2):
        rules=configuration.rules;events=[];active=set()
        for person in people:
            x1,y1,x2,y2=person['bbox'];w,h=x2-x1,y2-y1
            if w<12 or h<40: continue
            foot=((x1+x2)/2/width,y2/height)
            work=[r for r in configuration.regions if r.kind=='work']
            in_work=not work or any(inside(foot,r.points) for r in work)
            checks=[]
            complete=x1>2 and y1>2 and x2<width-2 and y2<height-2
            if complete and in_work:
                for enabled,label,kind,title,low,high in (
                    (rules.helmet,'Safety helmet','helmet','疑似未佩戴安全帽',0,.35),
                    (rules.vest,'Reflective Vest','vest','疑似未穿反光衣',.2,.85)):
                    equipped=any(d['class_name']==label and x1 <= (d['bbox'][0]+d['bbox'][2])/2 <= x2
                        and y1+low*h <= (d['bbox'][1]+d['bbox'][3])/2 <= y1+high*h for d in detections)
                    if enabled and not equipped: checks.append((kind,title,'',rules.confirmSeconds))
            for region in configuration.regions:
                if not inside(foot,region.points): continue
                if rules.zone and region.kind=='danger':checks.append(('zone','人员进入禁入区域',region.id,rules.confirmSeconds))
                if rules.dwell:checks.append(('dwell','人员区域滞留',region.id,rules.dwellSeconds))
            for kind,title,region_id,duration in checks:
                key=(person['track_id'],kind,region_id);active.add(key)
                candidate=self.candidates.get(key)
                if candidate is None or timestamp-candidate['last']>maximum_gap:
                    candidate={'since':timestamp,'last':timestamp,'samples':0};self.candidates[key]=candidate
                candidate['last']=timestamp;candidate['samples']+=1
                if candidate['samples']>=3 and timestamp-candidate['since']>=duration and timestamp-self.cooldowns.get(key,-1e12)>=rules.cooldown:
                    self.cooldowns[key]=timestamp
                    events.append({'kind':kind,'title':title,'track_id':person['track_id'],
                        'bbox':person['bbox'],'region_id':region_id,'duration_seconds':timestamp-candidate['since'],
                        'sample_count':candidate['samples'],'rules':rules.dict()})
        self.candidates={key:value for key,value in self.candidates.items() if key in active}
        self.cooldowns={key:value for key,value in self.cooldowns.items() if timestamp-value<3600}
        return events
