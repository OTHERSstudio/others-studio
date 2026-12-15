"""YouTube RSS에서 새 영상을 읽어 data.json에 더한다 (API 키 필요 없음).
새 쇼츠·본편은 앞에 붙이고, 비공개로 바뀌거나 삭제된 영상은 목록에서 뺀다.
게스트 한마디·사진은 data.json에서 직접 고친다."""
import json, re, sys, urllib.error, urllib.parse, urllib.request, xml.etree.ElementTree as ET
from pathlib import Path

FEEDS = {
    "talk_ep": "https://www.youtube.com/feeds/videos.xml?playlist_id=PLOoG-sWxO1Gc",
    "talk_short": "https://www.youtube.com/feeds/videos.xml?playlist_id=PLIlqwvUrpIzA",
    "mix": "https://www.youtube.com/feeds/videos.xml?channel_id=UCFxGOEGvmcwmqoBukHeNJaw",
}
NS = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}
ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data.json"


def feed(url):
    """RSS를 읽는다. 유튜브가 잠깐 503 등을 내면 몇 번 다시 시도하고, 그래도 안 되면 이번엔 건너뛴다."""
    import time
    root = None
    for i in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "others-archive/1.0"})
            with urllib.request.urlopen(req, timeout=30) as r:
                root = ET.fromstring(r.read())
            break
        except Exception as e:
            print(f"feed 실패({i + 1}/3): {e}")
            time.sleep(5 * (i + 1))
    if root is None:
        return []
    out = []
    for e in root.findall("a:entry", NS):
        out.append({
            "id": e.find("yt:videoId", NS).text,
            "title": e.find("a:title", NS).text or "",
            "link": e.find("a:link", NS).get("href", ""),
            "published": (e.find("a:published", NS).text or "")[:10],
        })
    return out


GONE_CODES = {400, 401, 403, 404}  # oEmbed: 401 비공개, 404 삭제, 403 퍼가기 막힘(사이트에서 재생 불가)


def status(video_id):
    """'ok' / 'gone' / 'unknown'. 네트워크 오류·제한(429 등)은 unknown이라 지우지 않는다."""
    url = "https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(f"https://www.youtube.com/watch?v={video_id}", safe="")
    req = urllib.request.Request(url, headers={"User-Agent": "others-archive/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return "ok" if r.status == 200 else "unknown"
    except urllib.error.HTTPError as e:
        return "gone" if e.code in GONE_CODES else "unknown"
    except Exception:
        return "unknown"


def prune(d):
    """비공개·삭제된 쇼츠는 지우고, 본편이 사라진 게스트는 ep를 비운다(다시 공개되면 RSS로 돌아온다)."""
    G, S = d["guests"], d["shorts"]
    ids = [s["id"] for s in S] + [g["ep"] for g in G if g.get("ep")]
    st = {i: status(i) for i in ids}
    gone = {i for i, v in st.items() if v == "gone"}
    if not any(v == "ok" for v in st.values()):
        print("prune: 확인 실패, 건너뜀"); return []
    if len(gone) > max(3, len(ids) // 3):
        print(f"prune: {len(gone)}개가 한꺼번에 사라짐, 이상해서 건너뜀"); return []
    removed = [f"쇼츠 {s['title']}" for s in S if s["id"] in gone]
    d["shorts"] = [s for s in S if s["id"] not in gone]
    for g in G:
        if g.get("ep") in gone:
            removed.append(f"본편 {g['en']}"); g.pop("ep")
    return removed


def guest_for(title, guests, series):
    t = title.lower()
    for g in guests:
        if g["series"] == series and any(m.lower() in t for m in g.get("match", [])):
            return g
    return None


def name_from(title):
    m = re.search(r"OTHERS\s?(?:talk|mix)\s*:\s*(.+)$", title, re.I)
    return (m.group(1) if m else title).strip()


def main():
    d = json.loads(DATA.read_text())
    before = json.dumps(d, ensure_ascii=False, sort_keys=True)
    G, S = d["guests"], d["shorts"]
    known = {s["id"] for s in S} | {g.get("ep") for g in G} | {g.get("teaser") for g in G}
    added = []

    def add_episode(v, series):
        nm = name_from(v["title"])
        g = guest_for(nm, G, series)
        if g and not g.get("ep"):
            g["ep"] = v["id"]; g.setdefault("date", v["published"]); added.append(v["title"]); return
        if g:
            return
        en, ko = nm, ""
        m = re.match(r"(.+?)\s*\((.+)\)$", nm)
        if m:
            en, ko = m.group(1).strip(), m.group(2).strip()
        key = re.sub(r"[^a-z0-9]", "", en.lower()) or v["id"]
        g = {"key": key, "series": series, "en": en, "ko": ko, "ep": v["id"], "date": v["published"], "match": [x for x in (en, ko) if x]}
        first = next((i for i, x in enumerate(G) if x["series"] == series), len(G))
        G.insert(first, g); added.append(v["title"])

    def add_short(v, series):
        title = v["title"].split(" - OTHERS")[0].strip()
        g = guest_for(v["title"], G, series)
        S_series = [i for i, s in enumerate(S) if s["series"] == series]
        pos = S_series[0] if S_series else len(S)
        S.insert(pos, {"id": v["id"], "title": title, "guest": g["key"] if g else "", "series": series})
        added.append(v["title"])

    for v in reversed(feed(FEEDS["talk_ep"])):
        if v["id"] not in known: add_episode(v, "talk"); known.add(v["id"])
    for v in reversed(feed(FEEDS["talk_short"])):
        if v["id"] not in known: add_short(v, "talk"); known.add(v["id"])
    for v in reversed(feed(FEEDS["mix"])):
        if v["id"] in known: continue
        known.add(v["id"])
        if "/shorts/" in v["link"]: add_short(v, "mix")
        elif re.search(r"OTHERSmix\s*:", v["title"], re.I): add_episode(v, "mix")
        # 티저·기타 영상은 건너뜀

    removed = prune(d)
    if json.dumps(d, ensure_ascii=False, sort_keys=True) != before:
        import datetime
        d["updated"] = datetime.date.today().isoformat()
        DATA.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n")
    print("added:", len(added)); [print(" -", a) for a in added]
    print("removed:", len(removed)); [print(" -", a) for a in removed]


if __name__ == "__main__":
    sys.exit(main())
