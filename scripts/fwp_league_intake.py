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
