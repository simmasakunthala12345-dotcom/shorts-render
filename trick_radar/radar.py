# Trick Radar (design: E:\mb_builds\shorts_v1\research\TRICK_RADAR_1129.md). Runs ONLY on GitHub Actions (trick_radar.yml, every 4 h).
# Official feeds (feedparser) + hash/diff of the relevant section of 5 no-feed pages -> new items -> keyword + India rules -> score.
# State in R2: s2work/trick_radar/seen.json ; output: s2work/trick_radar/candidates_YYYYMMDD.json (merged by id, sorted by score)
# + s2work/trick_radar/status.json (per-source HTTP code / counts). Respects robots.txt, polite User-Agent, ETag/Last-Modified.
# Never prints secrets (the repo is public: logs show titles and counts only).
import os, re, json, time, hashlib, calendar, datetime as dt, urllib.parse as up, urllib.robotparser as rp
import requests
try:
    import feedparser, boto3                  # the laptop imports judge() only (no feedparser there)
    from botocore.config import Config
except ImportError: feedparser = None
from bs4 import BeautifulSoup

UA = "Mozilla/5.0 (compatible; trick-radar/1.0; +https://github.com)"
BUCKET = "eduorbex-media"; PFX = "s2work/trick_radar/"
NOW = time.time(); TODAY = time.strftime("%Y%m%d", time.gmtime(NOW + 5.5 * 3600))   # IST day
MAX_AGE_D = 14       # items older than this are ignored (first run would otherwise surface whole archives)
SEEN_KEEP_D = 90

FEEDS = [  # key, url, source name, Indian source (R1)
    ("wabetainfo", "https://wabetainfo.com/feed/", "WABetaInfo", False),
    ("rbi_press", "https://www.rbi.org.in/pressreleases_rss.xml", "RBI press release", True),
    ("rbi_notif", "https://www.rbi.org.in/notifications_rss.xml", "RBI notification", True),
    ("google", "https://blog.google/rss/", "Google Keyword", False),
    ("google_in", "https://blog.google/intl/en-in/rss/", "Google India blog", True),
    ("chrome", "https://chromereleases.googleblog.com/feeds/posts/default", "Chrome Releases", False),
    ("openai", "https://openai.com/news/rss.xml", "OpenAI news", False),
    ("samsung_in", "https://news.samsung.com/in/feed", "Samsung Newsroom India", True),
    ("apple", "https://www.apple.com/newsroom/rss-feed.rss", "Apple Newsroom", False),
    ("android_dev", "https://android-developers.googleblog.com/feeds/posts/default", "Android Developers blog", False),
    ("meta", "https://about.fb.com/news/feed/", "Meta newsroom", False),
]
TRENDS = "https://trends.google.com/trending/rss?geo=IN"   # demand signal only (no candidates)
PAGES = [  # key, url, source name, Indian source
    ("whatsapp_blog", "https://blog.whatsapp.com/", "WhatsApp blog", False),
    ("certin", "https://www.cert-in.org.in/s2cMainServlet?pageid=PUBWEL01", "CERT-In", True),
    ("sanchar_saathi", "https://www.sancharsaathi.gov.in/", "Sanchar Saathi (DoT)", True),
    ("npci", "https://www.npci.org.in/", "NPCI", True),   # robots.txt disallows bots on 29 Nov -> skipped automatically
    ("chatgpt_notes", "https://help.openai.com/en/articles/6825453-chatgpt-release-notes", "ChatGPT release notes", False),
]

# ---------------- keyword rules (design section C) ----------------
def rx(words): return re.compile(r"(?i)(?<![a-z0-9])(" + "|".join(words) + r")(?![a-z0-9])")
MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december"
KEEP = rx(["new feature", "now available", "rolling out", "roll(s|ing)? out", "launch(es|ed)?", "introduc(es|ing|ed)", "you can now", "how to", "tips?",
           "hidden", "settings?", "free", "at no cost", "students?", "scams?", "fraud", "fake", "phishing", "malware", "advisory", "update immediately",
           "critical", "vulnerabilit(y|ies)", "alerts?", "deadline", "last date", "mandatory", "from \\d{1,2} (" + MONTHS + ")", "from (" + MONTHS + ") \\d{1,2}",
           "rules?", "limits?", "UPI", "Aadhaar", "DigiLocker", "SIM", "OTP", "KYC", "caller name", "CNAP", "IMEI", "lost phone", "WhatsApp", "Gemini",
           "ChatGPT", "Pixel", "Galaxy", "iPhone", "Chrome", "Maps", "Pay", "Photos", "security"])
DROP = rx(["auctions?", "repo", "reverse repo", "treasury bills?", "government stock", "securities", "money market", "monetary penalty", "penalty on",
           "earnings", "quarterly results", "partnership with", "sponsorship", "award finalists", "F1", "enterprise", "admin console", "API pricing",
           "developer preview", "state government", "variable rate", "SDL", "T-bill", "OMO", "liquidity", "weekly statistical", "money supply",
           "lending rate", "forex", "sovereign gold bond redemption", "cut-off", "API", "APIs", "developers?", "SDK", "for Healthcare", "scientists?",
           "Business", "Workspace", "Cloud", "Vertex", "researchers?", "startups?", "Clinicians", "Codex", "ChatGPT Work", "for Sales", "for Teams", "for Education admins", "investors?", "funding", "acquires", "acquisition", "board of directors"])
CHROME_OK = re.compile(r"(?i)(chrome for android|chrome stable for ios|stable channel update for desktop)")
SEC = rx(["scams?", "fraud", "phishing", "malware", "vulnerabilit(y|ies)", "security", "advisory", "alerts?", "fake", "exploit(ed)?", "mule"])
RBI_OK = rx(["fraud", "mules?", "digital", "electronic banking", "UPI", "cards?", "mandates?", "customers?", "KYC", "complaints?", "ombudsman", "deposit insurance"])
IN_TEXT = re.compile(r"(?i)(?<![a-z])(india|indian|hindi|telugu|upi|aadhaar|jio|airtel|bsnl|all regions|globally|worldwide|all countries|every country)(?![a-z])|₹|\bRs\.?\s?\d")
BIG_APP = rx(["WhatsApp", "YouTube", "Instagram", "Gmail", "Chrome", "Google Pay", "Maps", "ChatGPT", "Gemini", "Android", "Google Photos", "Google account"])
SEC_APP = rx(["iPhone", "iOS", "Android", "Windows", "Samsung", "Galaxy", "Chrome", "WhatsApp", "Firefox", "Edge", "macOS"])
FAIL = rx(["US only", "U\\.S\\. only", "only in the US", "in the U\\.?S\\.? only", "UK and US", "US and UK", "select US", "English \\(US\\)", "Google Fi",
           "Google Health Premium", "Pixel 11 only"])
LOSS = rx(["scams?", "fraud", "fake", "phishing", "malware", "stolen", "lost", "block", "protect(s|ion)?", "refund", "free", "at no cost", "cashback",
           "save", "charges?", "fees?", "limits?", "money", "mules?", "KYC", "vulnerabilit(y|ies)", "update now", "update immediately", "deposit insurance"])
HOWTO = rx(["how to", "tips?", "ways to", "steps?", "turn on", "settings?", "hidden", "you can now", "trick"])
FEAT = rx(["new feature", "now available", "rolling out", "roll(s|ing)? out", "launch(es|ed)?", "introduc(es|ing|ed)", "new ways?", "comes? to", "now in"])
REACH25 = rx(["WhatsApp", "UPI", "banks?", "every phone", "all phones", "SIM", "Aadhaar", "OTP", "KYC", "mobile number", "all users", "cards?", "customers?", "mobile connections?"])
REACH18 = rx(["Android", "Google account", "Gmail", "Chrome", "YouTube", "Maps", "Google Pay", "Gemini", "ChatGPT", "Instagram", "Photos", "Facebook", "Meta AI"])
REACH12 = rx(["Samsung", "Galaxy", "iPhone", "iOS", "Apple", "Windows", "One UI", "iPad", "Mac"])
REACH5 = rx(["Pixel"])
URG = rx(["deadline", "last date", "update now", "update immediately", "critical", "actively exploited", "exploited in the wild", "mandatory",
          "with effect from", "w\\.e\\.f", "effective from", "from \\d{1,2} (" + MONTHS + ")", "from (" + MONTHS + ") \\d{1,2}", "comments? (are )?(invited|by|until)",
          "scam wave", "retire", "retiring", "discontinue", "shutting down", "before \\d{1,2} (" + MONTHS + ")"])
BETA = rx(["beta", "testing", "coming soon", "under development", "in development", "future update", "working on"])
AI = rx(["ChatGPT", "Gemini", "AI", "Copilot", "Meta AI", "GPT"])
MYTH = rx(["myth", "really", "truth"])

def text_of(*parts): return " ".join(p for p in parts if p)
def theme_of(t, indian, src):
    if SEC.search(t): return "scam_shields"
    if MYTH.search(t): return "app_myths"
    if rx(["free", "at no cost", "students?"]).search(t): return "free_india" if indian and src not in ("Samsung Newsroom India", "Google India blog") else "free_bigtech"
    if AI.search(t): return "ai_tricks"
    if indian and src in ("RBI press release", "RBI notification", "CERT-In", "Sanchar Saathi (DoT)", "NPCI"): return "free_india"
    return "hidden_settings"

def judge(it, trend_terms):
    """keyword + India rules + score. Returns the candidate dict or (None, reason)."""
    t = text_of(it["title"], it.get("summary", "")[:500]); title = it["title"]; src = it["source"]
    sec = bool(SEC.search(t))
    if it["key"].startswith("rbi") and not RBI_OK.search(title): return None, "rbi_noise"
    if it["key"] == "chrome" and not CHROME_OK.search(title): return None, "chrome_noise"   # beta/dev/ChromeOS/extended channels
    if DROP.search(t) and not sec: return None, "drop_word"
    if not KEEP.search(t) and it["key"] not in ("whatsapp_blog", "sanchar_saathi", "chatgpt_notes"): return None, "no_keep_word"
    # India relevance
    fail = FAIL.search(t)
    if it["indian"]: india = "R1"
    elif fail and not sec: return None, "india_fail"
    elif IN_TEXT.search(t): india = "R2"
    elif BIG_APP.search(t): india = "R3"
    elif sec and SEC_APP.search(t): india = "R3s"
    else: return None, "not_india"
    # score
    age_h = (NOW - it["ts"]) / 3600 if it.get("ts") else None
    nov = 28 if age_h is not None and age_h < 48 else 20 if age_h is not None and age_h < 168 else 10
    use = 30 if LOSS.search(t) else 25 if HOWTO.search(t) else 20 if FEAT.search(t) else 5
    reach = 25 if REACH25.search(t) else 18 if REACH18.search(t) else 12 if REACH12.search(t) else 5 if REACH5.search(t) else 3
    if it["key"] == "certin" and not SEC_APP.search(t): use, reach = 5, 0          # enterprise products (Mitel, Cisco...) -> near zero
    if it["key"] in ("whatsapp_blog", "chatgpt_notes"): use = max(use, 20)   # official release notes = a real feature
    urg = 15 if URG.search(t) else 0
    low = t.lower(); trend = [w for w in trend_terms if len(w) >= 4 and w in low]
    if trend: urg = min(15, urg + 5)
    score = nov + use + reach + urg
    beta = bool(BETA.search(title)) or (it["key"] == "wabetainfo" and not it.get("official_url"))
    if beta: score = min(score, 70)
    status = "advisory" if (it["key"] == "certin" or (sec and not it["key"].startswith("rbi"))) else "rule" if it["key"].startswith("rbi") else "beta" if beta else "rolling_out"
    return {"id": it["id"], "date_found": time.strftime("%Y-%m-%d", time.gmtime(NOW)), "date": it.get("date", ""), "title": title,
            "url": it["url"], "official_url": it.get("official_url", it["url"] if it["key"] != "wabetainfo" else ""),
            "early_url": it["url"] if it["key"] == "wabetainfo" else "", "source": src, "theme": theme_of(t, it["indian"], src), "status": status,
            "india_rule": india, "score": score, "score_parts": {"novelty": nov, "useful": use, "reach": reach, "urgency": urg},
            "trending": trend[:3], "summary": re.sub(r"\s+", " ", it.get("summary", ""))[:400],
            "note": "novelty not checked against Indian coverage; verify on the official page before scripting"}, None

# ---------------- fetching ----------------
S = requests.Session(); S.headers["User-Agent"] = UA
_robots = {}; DIAG = []
def allowed(url):
    host = re.match(r"https?://[^/]+", url).group(0)
    if host not in _robots:
        r = rp.RobotFileParser()
        try:
            x = S.get(host + "/robots.txt", timeout=20)
            if x.status_code == 200: r.parse(x.text.splitlines())
            elif x.status_code in (401, 403): r.disallow_all = True
            else: r.allow_all = True
        except Exception: r.allow_all = True
        _robots[host] = r
    return _robots[host].can_fetch(UA, url)

def get(url, cache=None, timeout=40):
    h = {}
    if cache:
        if cache.get("etag"): h["If-None-Match"] = cache["etag"]
        if cache.get("modified"): h["If-Modified-Since"] = cache["modified"]
    return S.get(url, headers=h, timeout=timeout)

def strip(html): return re.sub(r"\s+", " ", BeautifulSoup(html or "", "html.parser").get_text(" ")).strip()
def ts_of(e):
    for k in ("published_parsed", "updated_parsed"):
        if e.get(k): return calendar.timegm(e[k])
    return None
def sha(s): return hashlib.sha1(s.encode("utf-8")).hexdigest()[:16]
def tkey(title): return sha(" ".join(re.findall(r"[a-z0-9]+", title.lower())[:12]))
def parse_date(s):
    for f in ("%B %d, %Y", "%B  %d, %Y", "%d-%m-%Y"):
        try: return calendar.timegm(time.strptime(re.sub(r"\s+", " ", s.strip()), f))
        except Exception: pass
    return None

def feed_items(key, url, src, indian, st, cache):
    if not allowed(url): st["status"] = "robots_disallow"; return []
    r = get(url, cache.get(url)); st["http"] = r.status_code
    if r.status_code == 304: return []
    if r.status_code != 200: return []
    cache[url] = {"etag": r.headers.get("ETag", ""), "modified": r.headers.get("Last-Modified", "")}
    f = feedparser.parse(r.content); out = []
    if not f.entries: st["diag"] = f"{r.headers.get('Content-Type', '')[:40]} len={len(r.content)} bozo={bool(f.bozo)} head={r.text[:60]!r}"
    for e in f.entries:
        link = e.get("link", "")
        if not link or not e.get("title"): continue
        summ = strip(e.get("summary", "") or (e.get("content") or [{}])[0].get("value", ""))
        it = {"key": key, "id": sha(link), "title": strip(e.title), "url": link, "source": src, "indian": indian, "summary": summ, "ts": ts_of(e)}
        if it["ts"]: it["date"] = time.strftime("%Y-%m-%d", time.gmtime(it["ts"]))
        if key == "wabetainfo":   # official WhatsApp blog link inside the post, if any
            html = " ".join(c.get("value", "") for c in e.get("content", [])) + e.get("summary", "")
            m = re.search(r"https?://blog\.whatsapp\.com/[a-z0-9\-]{6,}", html)
            if m: it["official_url"] = m.group(0)
        out.append(it)
    return out

# ---- page extractors: return list of (item_id, title, url, ts) for the relevant section; the section hash is kept too ----
def x_whatsapp(html, url):
    d = up.unquote(html.replace("\\u0025", "%").replace("\\/", "/")); out = []
    dates = [(m.start(), m.group(0)) for m in re.finditer(r"(" + MONTHS.title() + r") \d{1,2}, 20\d\d", d)]
    for slug in dict.fromkeys(re.findall(r"blog\.whatsapp\.com/([a-z0-9\-]{12,})", d)):
        pos = d.find("blog.whatsapp.com/" + slug); prev = [s for p, s in dates if p < pos]
        out.append(("wa:" + slug, slug.replace("-", " ").capitalize(), "https://blog.whatsapp.com/" + slug, parse_date(prev[-1]) if prev else None))
    return out

def x_certin(html, url):
    out = []
    for pid, par, code in dict.fromkeys(re.findall(r"pageid=(\w+)&(?:amp;)?(\w+)=(CI[A-Z]{2}-\d{4}-\d{4})", html)):
        out.append(("certin:" + code, "CERT-In " + code, f"https://www.cert-in.org.in/s2cMainServlet?pageid={pid}&{par}={code}", None))
    return out

def certin_detail(it):
    try:
        if not allowed(it["url"]): return
        r = get(it["url"]); txt = [l.strip() for l in BeautifulSoup(r.text, "html.parser").get_text("\n").splitlines() if l.strip()]
        code = it["title"].split()[-1]; i = next(j for j, l in enumerate(txt) if l == code)
        it["title"] = f"CERT-In {code}: {txt[i + 1]}"
        blk = " ".join(txt[i + 1:i + 40]); it["summary"] = blk[:600]
        m = re.search(r"Original Issue Date:\s*([A-Za-z]+\s+\d{1,2},\s*\d{4})", blk)
        if m: it["ts"] = parse_date(m.group(1)); it["date"] = time.strftime("%Y-%m-%d", time.gmtime(it["ts"]))
        else: DIAG.append(f"certin {code}: no issue date")
    except Exception as e: DIAG.append(f"certin detail {it['title'][-14:]}: {type(e).__name__} http={locals().get('r') and r.status_code}")

def x_sanchar(html, url):
    s = BeautifulSoup(html, "html.parser")
    return [("ss:" + sha(h.get_text(" ", strip=True)), "Sanchar Saathi service: " + h.get_text(" ", strip=True), url, None)
            for h in s.select("h3.citizen-centric-card-heading")]

def x_chatgpt(html, url):
    s = BeautifulSoup(html, "html.parser")
    for t in s(["script", "style", "noscript"]): t.decompose()
    lines = [l.strip() for l in s.get_text("\n").splitlines() if l.strip()]; out = []
    for i, l in enumerate(lines[:-1]):
        if re.fullmatch(r"(" + MONTHS.title() + r") \d{1,2}, 20\d\d", l):
            title = lines[i + 1]
            if len(title) < 150: out.append(("oai:" + sha(l + title), "ChatGPT release notes " + l + ": " + title, url, parse_date(l)))
    return out

def x_generic(html, url):
    return [("pg:" + sha(url), "Page changed: " + url, url, None)]
EXTRACT = {"whatsapp_blog": x_whatsapp, "certin": x_certin, "sanchar_saathi": x_sanchar, "chatgpt_notes": x_chatgpt, "npci": x_generic}

def page_items(key, url, src, indian, st, pstate):
    if not allowed(url): st["status"] = "robots_disallow"; return []
    r = get(url); st["http"] = r.status_code
    if r.status_code != 200: return []            # fetch error: keep the old hash/list untouched
    ext = EXTRACT[key](r.text, url); st["section_items"] = len(ext)
    if not ext: st["status"] = "section_not_found"; return []   # layout changed / JS only -> keep old state
    h = sha("\n".join(i[0] for i in ext)); old = pstate.get(key); first = old is None
    extra = {}
    if key == "sanchar_saathi":
        m = re.search(r"Last Updated On:\s*</strong>\s*([0-9\-: ]+)", r.text); extra["last_updated"] = m.group(1).strip() if m else ""
    pstate[key] = {"hash": h, "ids": [i[0] for i in ext], "last_ok": time.strftime("%F %T", time.gmtime()), **extra}
    st["changed"] = (not first) and old.get("hash") != h; st["first_seen"] = first
    known = set(old.get("ids", [])) if old else set()
    out = []
    for iid, title, u, ts in ext:
        if iid in known: continue
        if first and not ts and key != "certin": continue   # first sight: undated sections are a baseline only (CERT-In dates come from details)
        it = {"key": key, "id": sha(iid), "title": title, "url": u, "source": src, "indian": indian, "summary": "", "ts": ts}
        if ts: it["date"] = time.strftime("%Y-%m-%d", time.gmtime(ts))
        out.append(it)
    if key == "certin":                           # newest first, details for at most 8 new codes per run
        out.sort(key=lambda i: i["title"][-9:], reverse=True); out = out[:8 if not first else 12]
        for it in out: certin_detail(it); time.sleep(2)
        if first: out = [i for i in out if i.get("ts")]
    return out

# ---------------- R2 ----------------
def s3():
    e = os.environ
    return boto3.client("s3", endpoint_url=e["CF_R2_ENDPOINT"], aws_access_key_id=e["CF_R2_ACCESS_KEY_ID"],
                        aws_secret_access_key=e["CF_R2_SECRET_ACCESS_KEY"], region_name="auto", config=Config(signature_version="s3v4"))
def r2_json(c, key, default):
    try: return json.loads(c.get_object(Bucket=BUCKET, Key=PFX + key)["Body"].read())
    except Exception: return default
def r2_put(c, key, obj):
    c.put_object(Bucket=BUCKET, Key=PFX + key, Body=json.dumps(obj, ensure_ascii=False, indent=1).encode("utf-8"), ContentType="application/json")

def main():
    c = s3()
    seen = r2_json(c, "seen.json", {"items": {}, "titles": {}, "pages": {}, "cache": {}})
    for k in ("items", "titles", "pages", "cache"): seen.setdefault(k, {})
    status = {"run_utc": time.strftime("%F %T", time.gmtime()), "sources": {}}
    trend_terms = []
    try:
        if allowed(TRENDS):
            f = feedparser.parse(S.get(TRENDS, timeout=30).content); trend_terms = [e.title.lower() for e in f.entries if e.get("title")]
    except Exception: pass
    status["trends"] = len(trend_terms)
    items = []
    for key, url, src, ind in FEEDS:
        st = status["sources"].setdefault(key, {})
        try: got = feed_items(key, url, src, ind, st, seen["cache"])
        except Exception as e: st["error"] = type(e).__name__; got = []
        st["items"] = len(got); items += got; time.sleep(1)
    for key, url, src, ind in PAGES:
        st = status["sources"].setdefault(key, {})
        try: got = page_items(key, url, src, ind, st, seen["pages"])
        except Exception as e: st["error"] = type(e).__name__; got = []
        st["items"] = len(got); items += got; time.sleep(1)
    new, reasons, cands, rejected = 0, {}, [], []
    for it in items:
        if it["id"] in seen["items"]: continue
        tk = tkey(it["title"])
        if tk in seen["titles"]: seen["items"][it["id"]] = NOW; continue
        seen["items"][it["id"]] = NOW; seen["titles"][tk] = NOW
        if it.get("ts") and NOW - it["ts"] > MAX_AGE_D * 86400: reasons["too_old"] = reasons.get("too_old", 0) + 1; continue
        new += 1; c_, why = judge(it, trend_terms)
        status["sources"][it["key"]]["new"] = status["sources"][it["key"]].get("new", 0) + 1
        if c_: cands.append(c_); status["sources"][it["key"]]["cand"] = status["sources"][it["key"]].get("cand", 0) + 1
        else: reasons[why] = reasons.get(why, 0) + 1; rejected.append(f"{why}: [{it['source']}] {it['title'][:90]}")
    cut = NOW - SEEN_KEEP_D * 86400
    for k in ("items", "titles"): seen[k] = {i: t for i, t in seen[k].items() if t >= cut}
    day = r2_json(c, f"candidates_{TODAY}.json", {"date": TODAY, "items": []})
    have = {i["id"] for i in day["items"]}; day["items"] += [x for x in cands if x["id"] not in have]
    day["items"].sort(key=lambda x: -x["score"]); day["updated_utc"] = status["run_utc"]
    if cands or not have: r2_put(c, f"candidates_{TODAY}.json", day)
    r2_put(c, "seen.json", seen)
    status.update({"fetched": len(items), "new": new, "candidates_this_run": len(cands), "dropped": reasons, "day_file": f"candidates_{TODAY}.json", "day_total": len(day["items"]), "diag": DIAG[:20], "rejected_sample": rejected[:80]})
    r2_put(c, "status.json", status)
    print("sources:")
    for k, v in status["sources"].items(): print(f"  {k:<15} {json.dumps(v)}")
    for d_ in DIAG[:10]: print("  diag:", d_)
    print(f"fetched {len(items)} | new {new} | candidates this run {len(cands)} | dropped {reasons} | day file {len(day['items'])} items")
    for x in day["items"][:15]: print(f"  {x['score']:>3} [{x['source']}] {x['title'][:110]}")

if __name__ == "__main__":
    main()
