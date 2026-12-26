"""Test confirmed full-time fallback without contacting external services."""
import sys
from pathlib import Path
from datetime import datetime,timezone
from copy import deepcopy
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from update_online import merge_official_finals,standings_from_results
def fixture(home,away,h,a,status,competition="onesouth"):
    return dict(home=home,away=away,score=dict(home=h,away=a),status=status,competition=competition)
day="2026-12-26"
payload=dict(status="ok",matchday=dict(date=day,status="ok",source="Southern League public match API",
    checkedAt=datetime.now(timezone.utc).isoformat(),
    featured=fixture("Tiverton Town","Willand Rovers",3,2,"FullTime"),
    matches=[fixture("Falmouth Town","Exmouth Town",1,1,"SecondHalf"),
             fixture("Bideford AFC","Barnstaple Town",0,0,"NotKickedOff"),
             fixture("Tiverton Town","Willand Rovers",3,2,"FullTime"),
             fixture("Weymouth FC","Portland United",2,1,"FullTime","premiercentral")]))
out=merge_official_finals([],payload,day)
assert out==[dict(date=day,home="Tiverton Town",away="Willand Rovers",score="3-2")]
assert merge_official_finals(out,payload,day)==out
other=deepcopy(payload); other["matchday"]["matches"][0]["status"]="FullTime"
out2=merge_official_finals(out,other,day)
assert len(out2)==2
assert sum(r["p"] for r in standings_from_results(out2))==4
assert merge_official_finals(out2,other,day)==out2
conflict=deepcopy(other); conflict["matchday"]["featured"]["score"]["home"]=4
try: merge_official_finals(out2,conflict,day)
except RuntimeError: pass
else: raise AssertionError("Conflicting pair must stop publication")
stale=deepcopy(payload); stale["matchday"]["checkedAt"]="2026-01-01T00:00:00Z"
try: merge_official_finals(out2,stale,day)
except RuntimeError: pass
else: raise AssertionError("Stale collector must stop publication")
print("PASS: full time only; featured, aliases, same-day incremental, duplicate and stale protection")
