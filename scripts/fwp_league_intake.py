#!/usr/bin/env python3
"""Read-only FWP Division One South intake and validation.

This deliberately NEVER writes the published results or programme files.
GitHub Actions must supply FWP_API_KEY as an encrypted repository secret.
"""
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

API = "https://api.footballwebpages.co.uk/v2/"
COMPETITION = 10
TIVERTON = 180
OUTPUT = Path("staging/fwp")
USER_AGENT = "TivertonTownDataEngine/0.1"


def get_json(endpoint):
    key = os.environ.get("FWP_API_KEY", "")
    if not key:
        raise RuntimeError("FWP_API_KEY is not set. No request attempted.")
    request = urllib.request.Request(
        API + endpoint,
        headers={
            "FWP-API-Key": key,
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
    )
    with urllib.request.urlopen(request, timeout=35) as response:
        if response.status != 200:
            raise RuntimeError("FWP returned HTTP " + str(response.status))
        return json.load(response)



def shape(value, depth=0):
    # Record only field names, counts and non-sensitive scalar metadata.
    if depth >= 5: return type(value).__name__
    if isinstance(value, dict):
        return {k: shape(v, depth+1) for k,v in value.items()}
    if isinstance(value, list):
        return {"count": len(value), "example_schema": shape(value[0], depth+1) if value else None}
    return type(value).__name__


def union_schema(rows):
    return {k:sorted({type(row[k]).__name__ for row in rows if isinstance(row,dict) and k in row}) for k in sorted({k for row in rows if isinstance(row,dict) for k in row})}

def slim_fwp(team):
    lineup=team.get("line-up",[])
    goals=team.get("goals",[])
    def player(p):
        if not isinstance(p,dict): return str(p)
        return {k:v for k,v in p.items() if k in ("id","name","full-name","short-name","first-name","last-name") and isinstance(v,(int,str))}
    return {"line_up_count":len(lineup),"line_up_union":union_schema(lineup),
            "player_union":union_schema([x.get("player",{}) for x in lineup]),
            "shirt_numbers":[x.get("shirt") for x in lineup],
            "lineup_order":[x.get("sort") for x in lineup],
            "goals":[{"minute":x.get("minute"),"description":x.get("description"),"player":player(x.get("player"))} for x in goals],
            "other_row_fields":{k:union_schema([x[k] for x in lineup if isinstance(x.get(k),dict)]) for k in union_schema(lineup) if k!="player" and any(isinstance(x.get(k),dict) for x in lineup)}}

def sl_probe():
    from urllib.parse import urlencode
    d="2026-12-26"
    params={"withEvents":1,"period":"Custom","startDate":d+"T00:00:00.000Z","endDate":d+"T23:59:59.999Z","limit":100,"status":"any"}
    req=urllib.request.Request("https://api.southern-football-league.co.uk/matches?"+urlencode(params),headers={"Accept":"application/json","X-TENANT-ID":"sfl","Origin":"https://www.southern-football-league.co.uk","Referer":"https://www.southern-football-league.co.uk/live","User-Agent":USER_AGENT})
    with urllib.request.urlopen(req,timeout=35) as rsp:
        doc=json.load(rsp)
    matches=[m for m in doc.get("items",[]) if str(m.get("_id") or m.get("id"))=="6a5a1da9ce9ef452b61f45ea"]
    if len(matches)!=1: return {"status":"not-found-or-ambiguous","count":len(matches)}
    m=matches[0]
    ev=m.get("events") or []
    return {"status":m.get("status"),"score":m.get("score"),"match_schema":union_schema([m]),"event_count":len(ev),"event_types":{k:sum(x.get("eventType")==k for x in ev) for k in sorted(set(str(x.get("eventType")) for x in ev))},"event_union":union_schema(ev),"attendance":m.get("attendance"),"referee_present":bool(m.get("referee")),"lineup_like_fields":[k for k in m if any(s in k.lower() for s in ["lineup","starting","squad","bench","teamSheet".lower()])]}

def main():
    data = get_json("match.json?match=584240")
    match = data.get("match", data)
    if not isinstance(match, dict):
        raise RuntimeError("Unexpected match payload")
    # Single limited authenticated request; no key or raw payload logged.
    fields = {"id","date","time","name","short","score","half-time-score","attendance","referee","venue","full-name","home-team","away-team","status","competition"}
    def summary(v, depth=0):
        if depth>3: return None
        if isinstance(v, dict):
            return {k: summary(x,depth+1) for k,x in v.items() if k in fields and not isinstance(x,list)}
        if isinstance(v,(str,int,float,bool)) or v is None: return v
        return type(v).__name__
    r={"probe":"FWP match endpoint 584240","http":200,"retrieved_utc":datetime.now(timezone.utc).isoformat(),"schema":shape(data),"summary":summary(match),"published":False}
    r["fwp_teams"]={s:slim_fwp(match.get(s,{})) for s in ("home-team","away-team")}
    try: r["southern_league"]=sl_probe()
    except Exception as exc: r["southern_league"]={"status":"unavailable","error_type":type(exc).__name__}
    OUTPUT.mkdir(parents=True,exist_ok=True)
    (OUTPUT/"match-probe.json").write_text(json.dumps(r,indent=2,ensure_ascii=False)+"\n")
    print(json.dumps(r,indent=2,ensure_ascii=False))
    return 0
if __name__=="__main__":
    try:
        sys.exit(main())
    except (RuntimeError, ValueError, KeyError, urllib.error.URLError) as exc:
        print("FWP match probe failed safely: "+str(exc),file=sys.stderr)
        sys.exit(1)
