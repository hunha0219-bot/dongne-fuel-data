"""Refresh with python import_fuel.py or pass a downloaded Opinet daily CSV."""
import csv
import json
import re
import subprocess
import sys
import tempfile
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

PORTAL = "https://www.data.go.kr/download/"
ROOT = Path(__file__).resolve().parent


def get_json(url, params):
    raw = subprocess.check_output(["curl", "-fsSL", "--retry", "2", "--max-time", "120",
                                   url + "?" + urlencode(params, doseq=True)])
    return json.loads(raw)


def get_daily(path):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome")
        page = browser.new_page(locale="ko-KR", timezone_id="Asia/Seoul")
        page.goto("https://www.opinet.co.kr/")
        page.get_by_text("우리동네 싼 주유소 Top5", exact=False).first.wait_for()
        page.goto("https://www.opinet.co.kr/user/opdown/opDownload.do")
        page.on("dialog", lambda dialog: dialog.accept() if dialog.type == "confirm" else dialog.dismiss())
        with page.expect_download(timeout=120000) as result:
            page.locator('a[href="javascript:fn_Download(6);"]').click()
        result.value.save_as(path)
        browser.close()


def road_key(address):
    # Include the municipality to disambiguate identically named roads.
    words = address.split("(", 1)[0].replace(",", " ").split()
    if len(words) < 3:
        return None
    province = words[0][:2]
    for full, short in [("충청북", "충북"), ("충청남", "충남"), ("경상북", "경북"), ("경상남", "경남"), ("전라북", "전북"), ("전라남", "전남")]:
        if words[0].startswith(full):
            province = short
    road = re.search(r'([^\s]+(?:로|길))\s*(\d+(?:-\d+)?)(?!\d)', " ".join(words[1:]))
    if road:
        municipality = "" if province == "세종" else words[1]
        if municipality and municipality in road.group(1):
            return None
        return province, municipality, road[1], road[2]


def refresh(path):
    meta = get_json(PORTAL + "columList.json", dict(pk=15129441, ext="JSON"))
    count = int(meta["totalCount"])
    table = meta["tableVO"]
    places = get_json(PORTAL + "standard.json", dict(publicDataPk=15129441, page=1, perPage=count,
                      totalCount=count, svcTableNm=table["svcTableNm"], colNmList=table["colNmList"]))
    if len(places) != count:
        raise ValueError("Incomplete coordinate file")
    points = defaultdict(set)
    for place in places:
        key = road_key(place["LCTN_ROAD_NM"] or "")
        try:
            lat, lon = float(place["LAT"]), float(place["LOT"])
        except (TypeError, ValueError):
            continue
        if key and 33 <= lat <= 39 and 124 <= lon <= 132:
            points[key].add((round(lat, 5), round(lon, 5)))
    with path.open(encoding="cp949", newline="") as f:
        records = [r for r in csv.DictReader(f) if r["기간"] and r["번호"].startswith("A")]
    day = max(r["기간"] for r in records)
    date = datetime.strptime(day, "%Y%m%d").date().isoformat()
    regions = defaultdict(list)
    seen = set()
    for r in records:
        if r["기간"] != day or not r["휘발유"].isdigit() or int(r["휘발유"]) <= 0:
            continue
        if r["번호"] in seen:
            raise ValueError("Duplicate station")
        seen.add(r["번호"])
        parts = r["지역"].split()
        province, district = parts[0], " ".join(parts[1:])
        if province == "전남광주":
            province = "광주" if district in {"동구", "서구", "남구", "북구", "광산구"} else "전남"
        if province == "세종시":
            province, district = "세종", "세종시"
        matches = points.get(road_key(r["주소"]), set())
        coords = next(iter(matches)) if len(matches) == 1 else None
        regions[province + " " + district].append([r["상호"], r["주소"], int(r["휘발유"]), coords])
    if len({k.split()[0] for k in regions}) != 17 or len(seen) < 8000:
        raise ValueError("Incomplete nationwide price file")
    payload = dict(date=date, regions=dict(sorted(regions.items())))
    dest = ROOT / "fuel-prices.json"
    if dest.exists() and json.loads(dest.read_text(encoding="utf-8"))["date"] > date:
        raise ValueError("Older price file")
    tmp = dest.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(dest)
    print(date, len(seen), len(regions), sum(bool(r[3]) for rows in regions.values() for r in rows))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(folder) / "daily.csv"
        if len(sys.argv) == 1:
            get_daily(path)
        refresh(path)

