#!/usr/bin/env python3
"""Build the online Tiverton Town results centre from public web sources.

Designed for GitHub Actions/Linux. It fetches:
- Football Web Pages match grid + monthly fixture/result pages
- Tivvy Archive league table
Then writes public/data.json, public/data.js, matrix CSV, and formatted XLSX.
"""
from __future__ import annotations

import csv
import html
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from pathlib import Path

import requests
from bs4 import BeautifulSoup
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from league_reconcile import advance_table

ROOT = Path(__file__).resolve().parent
PUBLIC = ROOT / "public"
PUBLIC.mkdir(exist_ok=True)

SOURCE_URL = "https://www.footballwebpages.co.uk/southern-football-league-division-one-south/match-grid"
FIXTURES_BASE_URL = "https://www.footballwebpages.co.uk/southern-football-league-division-one-south/fixtures-results"
LEAGUE_SOURCE_URL = "https://www.tivvyarchive.co.uk/season.php?year=2026"
OFFICIAL_LEAGUE_TABLE_URL = "https://slc-www.southern-football-league.co.uk/tables/div-one-south"

CODES = ["BAR","BID","BIS","BRI","DOR","EXM","FAL","HAR","HUN","LAR","MEL","PAU","POR","SHA","SLI","SPO","SWI","TIV","WES","WEY","WIL","WOR"]
NAMES = {
    "BAR":"Barnstaple Town", "BID":"Bideford", "BIS":"Bishops Cleeve", "BRI":"Bristol Manor Farm",
    "DOR":"Dorchester", "EXM":"Exmouth Town", "FAL":"Falmouth Town", "HAR":"Hartpury", "HUN":"Hungerford",
    "LAR":"Larkhall Athletic", "MEL":"Melksham Town", "PAU":"Paulton Rovers", "POR":"Portland Utd",
    "SHA":"Shaftesbury", "SLI":"Slimbridge AFC", "SPO":"Sporting Club Inkberrow", "SWI":"Swindon SM",
    "TIV":"Tiverton Town", "WES":"Westbury", "WEY":"Weymouth FC", "WIL":"Willand Rovers", "WOR":"Worcester Raiders"
}
ALIASES = {
    "Barnstaple Town":"Barnstaple Town", "Bideford":"Bideford", "Bideford AFC":"Bideford", "Bishops Cleeve":"Bishops Cleeve",
    "Bristol Manor Farm":"Bristol Manor Farm", "Dorchester":"Dorchester", "Dorchester Town":"Dorchester",
    "Exmouth Town":"Exmouth Town", "Falmouth Town":"Falmouth Town", "Hartpury":"Hartpury", "Hartpury FC":"Hartpury",
    "Hungerford":"Hungerford", "Hungerford Town":"Hungerford", "Larkhall Athletic":"Larkhall Athletic",
    "Melksham Town":"Melksham Town", "Paulton Rovers":"Paulton Rovers", "Portland Utd":"Portland Utd",
    "Portland United":"Portland Utd", "Shaftesbury":"Shaftesbury", "Slimbridge AFC":"Slimbridge AFC",
    "Slimbridge":"Slimbridge AFC", "Sporting Club Inkberrow":"Sporting Club Inkberrow", "Swindon SM":"Swindon SM",
    "Swindon Supermarine":"Swindon SM", "Tiverton Town":"Tiverton Town", "Westbury":"Westbury",
    "Westbury United":"Westbury", "Weymouth FC":"Weymouth FC", "Weymouth":"Weymouth FC",
    "Willand Rovers":"Willand Rovers", "Worcester Raiders":"Worcester Raiders"
}
ALIASES_BY_CANON = {}
for alias, canon in ALIASES.items():
    ALIASES_BY_CANON.setdefault(canon, []).append(alias)

MONTHS = ["august","september","october","november","december","january","february","march","april"]
DATE_RE = re.compile(r"(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\s+\d{1,2}(?:st|nd|rd|th)\s+(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+20\d{2}", re.I)
SCORE_RE = re.compile(r"^(\d+)\s*-\s*(\d+)$")
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; TivertonTownResults/1.0)"}


def get(url: str, timeout: int = 30) -> str:
    r = requests.get(url, headers=HEADERS, timeout=timeout)
    r.raise_for_status()
    return r.text


def clean_text(value: str) -> str:
    if value is None:
        return ""
    value = html.unescape(value)
    value = re.sub(r"\s+", " ", value)
    return value.strip()


def parse_match_grid(page: str) -> list[dict]:
    soup = BeautifulSoup(page, "html.parser")
    target = None
    for table in soup.find_all("table"):
        text = table.get_text(" ", strip=True)
        if "BAR" in text and "BID" in text and "WOR" in text:
            target = table
            break
    if target is None:
        raise RuntimeError("Could not find the Southern League Division One South match grid")

    rows = []
    for tr in target.find_all("tr"):
        cells = [clean_text(c.get_text(" ", strip=True)) for c in tr.find_all(["td", "th"])]
        if len(cells) < len(CODES) + 1:
            continue
        home_code = cells[0].upper()
        if home_code not in CODES:
            continue
        for idx, away_code in enumerate(CODES):
            cell = cells[idx + 1]
            m = SCORE_RE.match(cell)
            if m:
                rows.append({"date":"", "home":NAMES[home_code], "away":NAMES[away_code], "score":f"{m.group(1)}-{m.group(2)}"})

    dedup = {(r["home"], r["away"], r["score"]): r for r in rows}
    result = list(dedup.values())
    if not result:
        raise RuntimeError("Match grid found, but no completed scores were present")
    return result


def parse_date(text: str) -> str:
    text = re.sub(r"^(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\s+", "", text, flags=re.I)
    text = re.sub(r"(\d{1,2})(st|nd|rd|th)", r"\1", text, flags=re.I)
    return datetime.strptime(text.strip(), "%d %B %Y").strftime("%Y-%m-%d")


def fixture_in_block(block: str, fixture: dict) -> bool:
    m = SCORE_RE.match(fixture["score"])
    if not m:
        return False
    hs, as_ = map(re.escape, m.groups())
    for ha in ALIASES_BY_CANON.get(fixture["home"], [fixture["home"]]):
        for aa in ALIASES_BY_CANON.get(fixture["away"], [fixture["away"]]):
            pat = (r"(?is)(?<![\w])" + re.escape(ha) + r"(?![\w]).{0,90}?(?<!\d)" + hs +
                   r"(?!\d).{0,35}?(?<!\d)" + as_ + r"(?!\d).{0,90}?(?<![\w])" + re.escape(aa) + r"(?![\w])")
            if re.search(pat, block):
                return True
    return False


def add_dates(results: list[dict]) -> None:
    for month in MONTHS:
        try:
            page = get(f"{FIXTURES_BASE_URL}/{month}", 25)
        except Exception as exc:
            print(f"{month}: unavailable ({exc})")
            continue
        soup = BeautifulSoup(page, "html.parser")
        text = soup.get_text("\n", strip=True)
        matches = list(DATE_RE.finditer(text))
        if not matches:
            print(f"{month}: no date headings recognised")
            continue
        for i, dm in enumerate(matches):
            try:
                iso = parse_date(dm.group(0))
            except ValueError:
                continue
            start = dm.end()
            end = matches[i+1].start() if i+1 < len(matches) else len(text)
            block = text[start:end]
            for fixture in results:
                if not fixture["date"] and fixture_in_block(block, fixture):
                    fixture["date"] = iso


def parse_league_table(page: str) -> list[dict]:
    soup = BeautifulSoup(page, "html.parser")
    heading = None
    for h in soup.find_all(re.compile(r"^h[1-6]$")):
        if clean_text(h.get_text()).lower() == "league table":
            heading = h
            break
    table = heading.find_next("table") if heading else None
    if table is None:
        return []
    header_cells = table.find("tr").find_all(["td", "th"])
    headers = [clean_text(c.get_text()).lower() for c in header_cells]
    required = {"pos", "team", "p", "gd", "pts"}
    if not required.issubset(headers):
        raise RuntimeError("League table headers changed; refusing to guess columns")
    columns = {name: headers.index(name) for name in required}
    out = []
    for tr in table.find_all("tr")[1:]:
        cells = [clean_text(c.get_text(" ", strip=True)) for c in tr.find_all(["td", "th"])]
        if len(cells) <= max(columns.values()):
            continue
        try:
            row = {key: int(cells[columns[key]]) for key in ("pos", "p", "gd", "pts")}
        except ValueError:
            continue
        row["team"] = cells[columns["team"]]
        if row["p"] < 0 or not 0 <= row["pts"] <= 3 * row["p"]:
            raise RuntimeError("Invalid league table points")
        if all(key in headers for key in ("w", "d", "l", "f", "a")):
            wins, draws, losses, gf, ga = [int(cells[headers.index(key)]) for key in ("w", "d", "l", "f", "a")]
            if wins + draws + losses != row["p"] or gf - ga != row["gd"] or wins * 3 + draws != row["pts"]:
                raise RuntimeError("League table arithmetic did not reconcile")
            row.update(w=wins, d=draws, l=losses, gf=gf, ga=ga)
        out.append(row)
    if len(out) != len(CODES) or {r["pos"] for r in out} != set(range(1, len(CODES) + 1)):
        raise RuntimeError("League table is incomplete")
    return sorted(out, key=lambda x: x["pos"])


def parse_official_league_table(page: str) -> list[dict]:
    """Accept only the complete official Division One South table."""
    soup = BeautifulSoup(page, "html.parser")
    names = {"rank":"pos","team":"team","gp":"p","w":"w","d":"d","l":"l","gf":"gf","ga":"ga","gd":"gd","p":"pts"}
    required = set(names.values())
    for table in soup.find_all("table"):
        first = table.find("tr")
        if first is None:
            continue
        headers = [names.get(clean_text(c.get_text()).lower()) for c in first.find_all(["td","th"])]
        if not required.issubset(headers):
            continue
        rows = []
        for tr in table.find_all("tr")[1:]:
            cells = [clean_text(c.get_text(" ", strip=True)) for c in tr.find_all(["td","th"])]
            if len(cells) != len(headers):
                continue
            row = {k: cells[headers.index(k)] for k in required}
            row["team"] = ALIASES.get(row["team"], row["team"])
            for k in required - {"team"}:
                row[k] = int(row[k])
            rows.append(row)
        if len(rows) == 22 and {r["team"] for r in rows} == set(NAMES.values()) and {r["pos"] for r in rows} == set(range(1,23)):
            return sorted(rows, key=lambda r:r["pos"])
    raise RuntimeError("Official Division One South standings not found or incomplete")


def load_previous() -> dict:
    p = PUBLIC / "data.json"
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}


PUBLISHED_ROOT = "https://nickabull.github.io/Tiverton-Town-Get-Results/"
OFFICIAL_COLLECTOR = "https://tivvy-live-collector.nickabull.workers.dev/live"


def standings_from_results(results: list[dict]) -> list[dict]:
    """Reconcile all 22 clubs and reject invalid or duplicate league pairings."""
    totals = {team: dict(team=team, p=0, w=0, d=0, l=0, gf=0, ga=0, gd=0, pts=0)
              for team in NAMES.values()}
    seen = set()
    for row in results:
        home, away, score, day = (row[k] for k in ("home", "away", "score", "date"))
        if home not in totals or away not in totals or home == away or (home, away) in seen or not SCORE_RE.fullmatch(score):
            raise ValueError(f"Invalid or duplicate league pairing: {row}")
        datetime.strptime(day, "%Y-%m-%d")
        seen.add((home, away))
        hg, ag = map(int, SCORE_RE.fullmatch(score).groups())
        for name, gf, ga in ((home, hg, ag), (away, ag, hg)):
            t = totals[name]
            t["p"] += 1
            t["gf"] += gf
            t["ga"] += ga
            t["gd"] += gf - ga
            t["w" if gf > ga else "d" if gf == ga else "l"] += 1
            t["pts"] += 3 if gf > ga else 1 if gf == ga else 0
    rows = sorted(totals.values(), key=lambda r: (-r["pts"], -r["gd"], -r["gf"], r["team"]))
    for pos, row in enumerate(rows, 1):
        row["pos"] = pos
    return rows


def verified_published_snapshot():
    """Recover the last deployed artefact only when its publication report matches."""
    raw = requests.get(PUBLISHED_ROOT + "data.json", headers={"Cache-Control":"no-cache"}, timeout=20)
    report = requests.get(PUBLISHED_ROOT + "verification.json", headers={"Cache-Control":"no-cache"}, timeout=20)
    raw.raise_for_status()
    report.raise_for_status()
    data, proof = raw.json(), report.json()
    if proof.get("status") != "PASS" or proof.get("revision") != hashlib.sha256(raw.content).hexdigest():
        raise RuntimeError("Published snapshot and verification report do not match")
    previous = standings_from_results(data["results"])
    saved = {ALIASES.get(r["team"],r["team"]):r for r in data["leagueTable"]}
    if len(saved) != 22 or proof.get("matches") != len(data["results"]):
        raise RuntimeError("Published baseline is incomplete")
    for row in previous:
        if any(int(saved[row["team"]][k]) != row[k] for k in ("p","w","d","l","gf","ga","gd","pts")):
            raise RuntimeError("Published baseline standings disagree with its results")
    return data


def merge_official_finals(previous, payload, day):
    """Only accept unique, exact Division One South FullTime scores for this date."""
    md = payload["matchday"]
    checked = datetime.fromisoformat(md["checkedAt"].replace("Z","+00:00"))
    now = datetime.now(timezone.utc)
    if (payload.get("status") != "ok" or md.get("status") != "ok" or
        md.get("source") != "Southern League public match API" or
        md.get("date") != day or abs((now - checked).total_seconds()) > 1800):
        raise RuntimeError("Official collector is stale or not for this matchday")
    lookup = {(r["home"],r["away"]):dict(r) for r in previous}
    seen = set()
    fixtures = list(md.get("matches") or [])
    if md.get("featured"):
        fixtures.append(md["featured"])
    for f in fixtures:
        if f.get("competition") != "onesouth" or f.get("status") != "FullTime":
            continue
        home, away = (ALIASES.get(f[k],f[k]) for k in ("home","away"))
        h,a = f["score"]["home"],f["score"]["away"]
        if home not in NAMES.values() or away not in NAMES.values() or home == away or type(h) is not int or type(a) is not int or min(h,a) < 0:
            raise RuntimeError("Invalid official final")
        candidate = dict(date=day,home=home,away=away,score=f"{h}-{a}")
        pair=(home,away)
        if pair in lookup and lookup[pair] != candidate:
            raise RuntimeError(f"Official final conflicts with established result: {candidate}")
        lookup[pair]=candidate
        seen.add(pair)
    print(f"Verified collector finals for {day}: {len(seen)}")
    return list(lookup.values())


def apply_verified_results(results: list[dict]) -> list[dict]:
    """Retain confirmed finals while secondary sources catch up after a match."""
    seed = json.loads((ROOT / "verified-results.json").read_text(encoding="utf-8"))
    lookup = {(r["home"], r["away"]): dict(r) for r in results}
    for fixture in seed["results"]:
        fixture = dict(fixture)
        fixture["home"] = ALIASES.get(fixture["home"], fixture["home"])
        fixture["away"] = ALIASES.get(fixture["away"], fixture["away"])
        if fixture["home"] not in NAMES.values() or fixture["away"] not in NAMES.values():
            raise ValueError("Unrecognised team in verified results")
        if fixture["home"] == fixture["away"] or not SCORE_RE.fullmatch(fixture["score"]):
            raise ValueError("Invalid verified result")
        datetime.strptime(fixture["date"], "%Y-%m-%d")
        lookup[(fixture["home"], fixture["away"])] = {k: fixture[k] for k in ("date", "home", "away", "score")}
    return list(lookup.values())



def merge_verified_tivvy_finals(results: list[dict], fixture_data: dict, match_data: dict) -> list[dict]:
    """Bridge independently verified Tivvy full-time results into the FWP grid.

    The match-centre fixtures are written only on verified official FULL TIME;
    require matching official match details to avoid publishing unverified text.
    Never silently overwrite a disagreeing published score.
    """
    known = {(r["date"], r["home"], r["away"]): dict(r) for r in results}
    details = match_data.get("fixtures") or []
    count = 0
    for item in fixture_data.get("fixtures") or []:
        if item.get("competition") != "SLD1S" or not item.get("result"):
            continue
        day, venue = item.get("date"), item.get("homeAway")
        if not day or venue not in ("H", "A"):
            continue
        opponent = ALIASES.get(item.get("opposition"), item.get("opposition"))
        if opponent not in NAMES.values():
            continue
        full = re.fullmatch(r"[WDL]\s+(\d+)\s*[-–]\s*(\d+)", str(item["result"]).strip())
        if not full:
            continue
        home_score, away_score = map(int, full.groups())
        if max(home_score, away_score) > 30:
            continue
        gf, ga = (home_score, away_score) if venue == "H" else (away_score, home_score)
        verified = [d for d in details if d.get("date") == day
                    and d.get("venue") == venue
                    and ALIASES.get(d.get("opponent"), d.get("opponent")) == opponent
                    and d.get("eventSource", "").startswith("https://www.southern-football-league.co.uk/match/")]
        if len(verified) != 1 or verified[0].get("result") != f"{gf}-{ga}":
            continue
        home = "Tiverton Town" if venue == "H" else opponent
        away = opponent if venue == "H" else "Tiverton Town"
        identity = (day, home, away)
        new_score = f"{home_score}-{away_score}"
        same_clubs = [(k, v) for k, v in known.items() if k[1:] == (home, away)]
        if len(same_clubs) > 1:
            raise RuntimeError(f"Duplicate league home/away pairing in results grid: {home} v {away}")
        if same_clubs:
            existing_key, existing = same_clubs[0]
            if existing.get("score") != new_score:
                raise RuntimeError(f"Official Tivvy result conflicts with existing result for {day}: {home} v {away}")
            if existing_key[0] != day:
                # The independent source sometimes retains the original scheduled
                # date after a rearrangement. For an identical final score and
                # unique home/away pairing, prefer the verified official date.
                print(f"Updated matching final's scheduled date: {home} v {away}, "
                      f"{existing_key[0] or 'unknown'} -> {day}")
                del known[existing_key]
                known[identity] = dict(date=day, home=home, away=away, score=new_score)
        else:
            known[identity] = dict(date=day, home=home, away=away, score=new_score)
            count += 1
    if count:
        print(f"Added {count} published official Tivvy full-time result(s) ahead of the secondary match grid")
    return list(known.values())


def add_published_tivvy_finals(results: list[dict]) -> list[dict]:
    """Use the public Match Centre's verified record; retain existing grid if offline."""
    root = "https://nickabull.github.io/Tiverton-Town-Get-Player-Info/"
    try:
        fixtures = requests.get(root + "match-centre-fixtures-2026-27.json",
                                timeout=20, headers={"Cache-Control": "no-cache"})
        fixtures.raise_for_status()
        details = requests.get(root + "data.json", timeout=20,
                               headers={"Cache-Control": "no-cache"})
        details.raise_for_status()
        return merge_verified_tivvy_finals(results, fixtures.json(), details.json())
    except requests.RequestException as exc:
        print(f"Verified Tivvy results unavailable; retaining FWP grid: {exc}", file=sys.stderr)
        return results


def build_csv(results: list[dict], league: list[dict]) -> None:
    score_lookup = {}
    code_by_name = {v:k for k,v in NAMES.items()}
    for x in results:
        hc, ac = code_by_name.get(x["home"]), code_by_name.get(x["away"])
        if hc and ac:
            score_lookup[(hc, ac)] = x["score"]
    out = PUBLIC / "SFL_Division_One_South_Matrix.csv"
    with out.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["A/H"] + CODES)
        for away in CODES:
            row = [away]
            for home in CODES:
                row.append("" if home == away else score_lookup.get((home, away), ""))
            w.writerow(row)
        w.writerow([])
        w.writerow(["League table"])
        w.writerow(["Pos","Team","P","GD","Pts"])
        for x in league:
            w.writerow([x["pos"],x["team"],x["p"],x["gd"],x["pts"]])


def build_xlsx(results: list[dict], league: list[dict]) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Results Matrix"
    ws.sheet_view.showGridLines = False
    ws.freeze_panes = "B2"

    yellow = "F2C400"; axis_corner = "FF8C42"; tiv_blue = "7FC8F8"; white = "FFFFFF"; grid = "333333"
    auto_p = "9BD18B"; promo_po = "9DC3E6"; releg_po = "F4B183"; releg = "F4A6A6"
    thin = Side(style="thin", color=grid)
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    center = Alignment(horizontal="center", vertical="center")

    score_lookup = {}
    code_by_name = {v:k for k,v in NAMES.items()}
    for x in results:
        hc, ac = code_by_name.get(x["home"]), code_by_name.get(x["away"])
        if hc and ac:
            score_lookup[(hc, ac)] = x["score"]

    ws.cell(1,1,"A/H")
    for i, code in enumerate(CODES, start=2):
        ws.cell(1,i,code); ws.cell(i,1,code)

    max_r = len(CODES) + 1; max_c = len(CODES) + 1
    for row in ws.iter_rows(min_row=1,max_row=max_r,min_col=1,max_col=max_c):
        for cell in row:
            cell.font = Font(name="Arial", size=11)
            cell.alignment = center
            cell.border = border
            cell.fill = PatternFill("solid", fgColor=white)
            cell.number_format = "@"

    for c in range(1,max_c+1):
        ws.cell(1,c).fill = PatternFill("solid", fgColor=yellow); ws.cell(1,c).font = Font(name="Arial", size=11, bold=True)
    for r in range(1,max_r+1):
        ws.cell(r,1).fill = PatternFill("solid", fgColor=yellow); ws.cell(r,1).font = Font(name="Arial", size=11, bold=True)
    ws.cell(1,1).fill = PatternFill("solid", fgColor=axis_corner)

    tiv_idx = CODES.index("TIV") + 2
    ws.cell(1,tiv_idx).fill = PatternFill("solid", fgColor=tiv_blue)
    ws.cell(tiv_idx,1).fill = PatternFill("solid", fgColor=tiv_blue)

    for ai, away in enumerate(CODES, start=2):
        for hi, home in enumerate(CODES, start=2):
            cell = ws.cell(ai,hi)
            if home == away:
                cell.fill = PatternFill("solid", fgColor=yellow)
            elif (home,away) in score_lookup:
                cell.value = score_lookup[(home,away)]
                cell.font = Font(name="Arial", size=11, bold=True)

    for col in range(1,max_c+1):
        ws.column_dimensions[get_column_letter(col)].width = 7.5
    for r in range(1,max_r+1):
        ws.row_dimensions[r].height = 25

    title_row = max_r + 3
    head_row = title_row + 1
    data_row = head_row + 1
    ws.merge_cells(start_row=title_row,start_column=1,end_row=title_row,end_column=7)
    c = ws.cell(title_row,1,"League table")
    c.fill=PatternFill("solid",fgColor=yellow); c.font=Font(name="Arial",size=14,bold=True); c.alignment=center
    ws.cell(head_row,1,"Pos"); ws.merge_cells(start_row=head_row,start_column=2,end_row=head_row,end_column=4); ws.cell(head_row,2,"Team")
    ws.cell(head_row,5,"P"); ws.cell(head_row,6,"GD"); ws.cell(head_row,7,"Pts")
    for col in range(1,8):
        cell=ws.cell(head_row,col); cell.fill=PatternFill("solid",fgColor=yellow); cell.font=Font(name="Arial",size=11,bold=True); cell.alignment=center; cell.border=border

    club_count = len(league)
    for offset, x in enumerate(league):
        r = data_row + offset
        ws.cell(r,1,str(x["pos"])); ws.merge_cells(start_row=r,start_column=2,end_row=r,end_column=4); ws.cell(r,2,x["team"])
        ws.cell(r,5,str(x["p"])); ws.cell(r,6,str(x["gd"])); ws.cell(r,7,str(x["pts"]))
        pos=x["pos"]; fill=None
        if pos==1: fill=auto_p
        elif 2<=pos<=5: fill=promo_po
        elif club_count>=4 and club_count-3<=pos<=club_count-2: fill=releg_po
        elif club_count>=2 and pos>=club_count-1: fill=releg
        for col in range(1,8):
            cell=ws.cell(r,col); cell.font=Font(name="Arial",size=11,bold=(x["team"]=="Tiverton Town")); cell.alignment=center; cell.border=border
            if fill: cell.fill=PatternFill("solid",fgColor=fill)
        ws.cell(r,2).alignment=Alignment(horizontal="left",vertical="center")
        if x["team"]=="Tiverton Town": ws.cell(r,2).fill=PatternFill("solid",fgColor=tiv_blue)
        ws.row_dimensions[r].height=23

    wb.save(PUBLIC / "SFL_Division_One_South_Matrix.xlsx")


def main() -> int:
    prev = load_previous()
    official_fallback = False
    try:
        results = parse_match_grid(get(SOURCE_URL))
        add_dates(results)
    except Exception as exc:
        print(f"Results update failed: {exc}", file=sys.stderr)
        try:
            prev = verified_published_snapshot()
            day = datetime.now(ZoneInfo("Europe/London")).date().isoformat()
            response = requests.get(OFFICIAL_COLLECTOR, params={"date":day},
                                    headers={"Cache-Control":"no-cache"}, timeout=30)
            response.raise_for_status()
            results = merge_official_finals(prev["results"], response.json(), day)
            official_fallback = True
        except Exception as fallback_error:
            print(f"Verified official fallback unavailable: {fallback_error}", file=sys.stderr)
            return 1

    league_source = OFFICIAL_LEAGUE_TABLE_URL
    try:
        league = parse_official_league_table(get(OFFICIAL_LEAGUE_TABLE_URL))
    except Exception as exc:
        print(f"Official league table unavailable: {exc}", file=sys.stderr)
        league_source = LEAGUE_SOURCE_URL
        try:
            league = parse_league_table(get(LEAGUE_SOURCE_URL))
        except Exception as exc:
            print(f"League table update failed: {exc}", file=sys.stderr)
            league = []
    if not league:
        league = prev.get("leagueTable", [])
        league_source = prev.get("leagueSource", "previous data")

    results = apply_verified_results(results)
    results = add_published_tivvy_finals(results)
    if official_fallback:
        # Only the verified published scores and fresh confirmed finals can advance
        # this baseline. Do not allow an old override to amend a past result silently.
        baseline = {(r["home"],r["away"]):r for r in prev["results"]}
        current = {(r["home"],r["away"]):r for r in results}
        if any(current.get(pair) != row for pair,row in baseline.items()):
            raise RuntimeError("Fallback would alter already published historical results")
        if len(current) != len(results):
            raise RuntimeError("Duplicate league pairing in fallback")
        derived = standings_from_results(results)
        # Respect official standings order if all club totals independently agree.
        by_team = {ALIASES.get(r["team"],r["team"]):r for r in league}
        agrees = len(by_team) == 22 and all(
            by_team.get(r["team"]) and all(by_team[r["team"]].get(k) == r[k]
            for k in ("p","w","d","l","gf","ga","gd","pts")) for r in derived)
        if not agrees:
            league = derived
            league_source = "Last verified published results plus Southern League confirmed full-time scores"
        advanced_dates = sorted({r["date"] for pair,r in current.items() if pair not in baseline})
    else:
        league, advanced_dates = advance_table(league, results, ALIASES)
    if advanced_dates:
        print('Standings reconciled with completed results: ' + ', '.join(advanced_dates))
    # An editor-verified official 11 Nov snapshot is the minimum safe table
    # while secondary archive standings lag. It must *never* override a
    # newer completed result or a table with more fixtures played.
    verified_standings_used = False
    snapshot_file = ROOT / "verified-standings-2026-11-11.json"
    if snapshot_file.exists():
        approved = json.loads(snapshot_file.read_text(encoding="utf-8"))
        baseline = approved["asOf"]
        played = approved["matchesPlayed"]
        current_total = sum(int(row["p"]) for row in league) if len(league) == 22 else 0
        distinct_matches = {(x["home"], x["away"]) for x in results}
        newer_result = any(x.get("date", "") > baseline for x in results)
        if not newer_result and len(distinct_matches) <= played and current_total <= 2*played:
            approved_rows = approved["rows"]
            known_clubs = {re.sub(r"[^a-z0-9]", "", ALIASES.get(n, n).lower()) for n in NAMES.values()}
            approved_clubs = {re.sub(r"[^a-z0-9]", "", ALIASES.get(x["team"], x["team"]).lower()) for x in approved_rows}
            if len(approved_rows) != 22 or len(approved_clubs) != 22 or approved_clubs != known_clubs:
                raise RuntimeError("Approved standings club validation failed")
            if sum(int(x["p"]) for x in approved_rows) != 2*played:
                raise RuntimeError("Approved standings P total does not reconcile")
            if any(int(x["p"]) != int(x["w"])+int(x["d"])+int(x["l"]) or
                   int(x["gf"])-int(x["ga"]) != int(x["gd"]) or
                   int(x["pts"]) != 3*int(x["w"])+int(x["d"]) for x in approved_rows):
                raise RuntimeError("Approved standings arithmetic validation failed")
            league = approved_rows
            verified_standings_used = True
            print("Approved 11 Nov league standings applied; auto-expires with next league result")
    # Narrow, independently checked correction for the 28 Nov source lag.
    # Apply only to the exact old values and exact confirmed match score.
    # The full publication gate still checks every club and every statistic.
    if league_source == LEAGUE_SOURCE_URL:
        by_team = {ALIASES.get(x["team"], x["team"]): x for x in league}
        wor, sha = by_team.get("Worcester Raiders"), by_team.get("Shaftesbury")
        confirmed = any(x["date"] == "2026-11-28" and x["home"] == "Worcester Raiders"
                        and x["away"] == "Shaftesbury" and x["score"] == "1-3" for x in results)
        if confirmed and wor and sha and (wor.get("p"), wor.get("ga"), wor.get("gd"),
                sha.get("p"), sha.get("gf"), sha.get("gd")) == (22,29,-9,20,30,-16):
            wor.update(ga=30, gd=-10)
            sha.update(gf=31, gd=-15)
            league_source += " (28 Nov correction cross-checked against FWP final score and standings)"
            print("Applied verified 28 Nov Worcester/Shaftesbury source-lag correction")
    results.sort(key=lambda x: (x.get("date") or "0000-00-00", x.get("home", ""), x.get("away", "")), reverse=True)
    results = sorted(results, key=lambda x: x.get("away", ""))
    results = sorted(results, key=lambda x: x.get("home", ""))
    results = sorted(results, key=lambda x: x.get("date") or "0000-00-00", reverse=True)

    data = {
        "teams":[NAMES[c] for c in CODES],
        "codes":{NAMES[c]:c for c in CODES},
        "results":results,
        "leagueTable":league,
        "updated":datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "source":(OFFICIAL_COLLECTOR if official_fallback else SOURCE_URL),
        "leagueSource":("editor-verified 11 Nov 2026 official standings" if verified_standings_used else league_source),
        "leagueReconciledResultDates":advanced_dates,
        "verifiedLeagueSnapshotAsOf":("2026-11-11" if verified_standings_used else None),
    }
    raw = json.dumps(data, ensure_ascii=False, separators=(",",":"))
    (PUBLIC/"data.json").write_text(raw, encoding="utf-8")
    (PUBLIC/"data.js").write_text("window.SFL_DATA = " + raw + ";\n", encoding="utf-8")
    build_csv(results, league)
    build_xlsx(results, league)
    dated = sum(bool(x.get("date")) for x in results)
    print(f"Success: {len(results)} results ({dated} dated), {len(league)} league rows")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
