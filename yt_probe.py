"""Diagnostic only: compares ways of detecting a YouTube LIVE. Sends no alerts,
changes no state. Run it from the 'YouTube probe' workflow while the channel is
live (or about to go live) and read the log.

Env: YOUTUBE_API_KEY (secret), YT_CHANNEL (handle like @name, or UC... id),
     PROBE_MINUTES (how long to keep polling, default 1), PROBE_INTERVAL (seconds).
"""
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

import requests

KEY = os.environ.get("YOUTUBE_API_KEY", "")
CHANNEL = os.environ.get("YT_CHANNEL", "").strip()
MINUTES = int(os.environ.get("PROBE_MINUTES", "1") or 1)
INTERVAL = int(os.environ.get("PROBE_INTERVAL", "60") or 60)
API = "https://www.googleapis.com/youtube/v3"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
units = 0


def now():
    return datetime.now(timezone.utc).strftime("%H:%M:%S")


def safe(text):
    return str(text).replace(KEY, "***") if KEY else str(text)


def api(path, **params):
    """One API call. Returns (json or None, error text or None)."""
    global units
    params["key"] = KEY
    try:
        r = requests.get(f"{API}/{path}", params=params, timeout=20)
    except requests.RequestException as e:
        return None, safe(e)
    units += 1  # playlistItems/videos/channels cost 1 unit each
    if r.status_code != 200:
        return None, f"HTTP {r.status_code}: {safe(r.text[:300])}"
    return r.json(), None


def resolve_channel():
    if re.fullmatch(r"UC[\w-]{22}", CHANNEL):
        return CHANNEL
    handle = CHANNEL if CHANNEL.startswith("@") else "@" + CHANNEL
    data, err = api("channels", part="id", forHandle=handle)
    if err or not data.get("items"):
        sys.exit(f"Could not resolve channel {CHANNEL}: {err or 'no result'}")
    return data["items"][0]["id"]


def method_api(cid):
    """Uploads playlist -> videos.list. 2 units per check."""
    pl = "UU" + cid[2:]
    data, err = api("playlistItems", part="contentDetails", playlistId=pl, maxResults=10)
    if err:
        return None, f"playlistItems error: {err}", []
    ids = [i["contentDetails"]["videoId"] for i in data.get("items", [])]
    if not ids:
        return False, "uploads playlist empty", []
    vids, err = api("videos", part="snippet,liveStreamingDetails", id=",".join(ids))
    if err:
        return None, f"videos error: {err}", ids
    live, notes = [], []
    for v in vids.get("items", []):
        lbc = v["snippet"].get("liveBroadcastContent")
        d = v.get("liveStreamingDetails", {})
        if lbc in ("live", "upcoming"):
            notes.append(f"{v['id']} {lbc} start={d.get('actualStartTime')} sched={d.get('scheduledStartTime')}")
        if lbc == "live":
            live.append(v["id"])
    return bool(live), "; ".join(notes) or "no live/upcoming among latest 10", ids


def method_scrape(cid):
    try:
        r = requests.get(f"https://www.youtube.com/channel/{cid}/live", headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"}, timeout=20)
    except requests.RequestException as e:
        return None, safe(e)
    html = r.text
    canon = re.search(r'<link rel="canonical" href="([^"]+)"', html)
    canon = canon.group(1) if canon else "none"
    blocked = "confirm you" in html and "not a bot" in html
    consent = "consent.youtube.com" in r.url
    live_flag = bool(re.search(r'"isLiveNow"\s*:\s*true', html))
    return live_flag, f"http={r.status_code} canonical={canon} isLiveNow={live_flag} botwall={blocked} consent={consent}"


def method_rss(cid):
    try:
        r = requests.get(f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}", headers={"User-Agent": UA}, timeout=20)
        if r.status_code != 200:
            return None, f"http={r.status_code}", []
        ns = {"a": "http://www.w3.org/2005/Atom", "y": "http://www.youtube.com/xml/schemas/2015"}
        root = ET.fromstring(r.content)
        items = [(e.find("y:videoId", ns).text, e.find("a:published", ns).text) for e in root.findall("a:entry", ns)[:5]]
        return True, "latest: " + ", ".join(f"{v}@{p}" for v, p in items), [v for v, _ in items]
    except Exception as e:  # noqa: BLE001
        return None, safe(e), []


def main():
    if not KEY or not CHANNEL:
        sys.exit("Set the YOUTUBE_API_KEY secret and the channel input.")
    cid = resolve_channel()
    print(f"[{now()}] channel {CHANNEL} -> {cid}")
    first_seen = {}
    end = time.time() + MINUTES * 60
    n = 0
    while True:
        n += 1
        a_live, a_note, a_ids = method_api(cid)
        s_live, s_note = method_scrape(cid)
        r_ok, r_note, r_ids = method_rss(cid)
        print(f"[{now()}] check {n}")
        print(f"  API    live={a_live} | {a_note}")
        print(f"  SCRAPE live={s_live} | {s_note}")
        print(f"  RSS    ok={r_ok} | {r_note}")
        for name, val in (("API", a_live), ("SCRAPE", s_live)):
            if val and name not in first_seen:
                first_seen[name] = now()
                print(f"  >>> {name} first saw LIVE at {first_seen[name]}")
        if time.time() + INTERVAL > end:
            break
        time.sleep(INTERVAL)
    print(f"[{now()}] done. API quota used this run: ~{units} units. First seen: {first_seen or 'never live'}")


if __name__ == "__main__":
    main()
