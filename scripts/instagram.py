#!/usr/bin/env python3
"""
Prestige Kitchen & Co - Instagram automation, run by GitHub Actions.

    python3 scripts/instagram.py post [--dry-run]   publish every post in posts/ whose time has come
    python3 scripts/instagram.py report             write the weekly stats report to reports/
    python3 scripts/instagram.py stats              save today's numbers to stats/ for the dashboard
    python3 scripts/instagram.py check              check that the token works

Posts
-----
Each post is a folder in posts/ named YYYY-MM-DD_HHMM_<anything> (Istanbul time) holding:
  * the media: one .mp4 (Reel), one .jpg (photo) or several .jpg (carousel, in name order)
  * caption.txt
  * optional post.json, e.g. {"trial": false} to post a Reel normally instead of as a Trial Reel,
    or {"alt_text": "..."} for photos.
Instagram downloads the media straight from this public repo. After publishing, the script writes
posted.json into the folder; the workflow commits it so the post is never published twice.

Secrets: the access token comes from the IG_TOKEN environment variable (a GitHub secret).
"""
import json, os, sys, time, urllib.request, urllib.parse, urllib.error
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG = json.load(open(os.path.join(ROOT, "instagram.json"), encoding="utf-8"))
POSTS = os.path.join(ROOT, "posts")
STORIES = os.path.join(ROOT, "stories")
REPORTS = os.path.join(ROOT, "reports")
API = "https://graph.facebook.com/" + CONFIG["api_version"]
IG_ID = CONFIG["ig_user_id"]
RAW_BASE = "https://raw.githubusercontent.com/%s/%s/" % (CONFIG["repo"], CONFIG["branch"])
IST = timezone(timedelta(hours=3))


def log(msg):
    print("%s  %s" % (datetime.now(IST).strftime("%Y-%m-%d %H:%M"), msg), flush=True)


def token():
    t = os.environ.get("IG_TOKEN", "").strip()
    if not t:
        sys.exit("IG_TOKEN is not set. Add it under Settings > Secrets and variables > Actions.")
    return t


def setup_api():
    """Accept both kinds of token Meta hands out today:
    * Facebook-login tokens (start with EAA) work on graph.facebook.com with the account id in instagram.json;
    * Instagram-login tokens (start with IG, from the app's "API setup with Instagram login")
      only work on graph.instagram.com, and the account id comes from /me."""
    global API, IG_ID
    if token().startswith("IG"):
        API = "https://graph.instagram.com/" + CONFIG["api_version"]
        me = http("GET", "me", {"fields": "user_id,username"})
        IG_ID = str(me.get("user_id") or me["id"])
        log("using an Instagram-login token for @%s" % me.get("username"))


def diagnose():
    """Explain a token that can't reach the account, without printing the token."""
    t = token()
    log("token type: %s" % ("Instagram login (IG...)" if t.startswith("IG") else
                             "Facebook login (EAA...)" if t.startswith("EAA") else "unknown (%d chars)" % len(t)))
    try:
        dbg = http("GET", "debug_token", {"input_token": t}).get("data", {})
        log("token valid: %s, expires: %s, permissions: %s" % (
            dbg.get("is_valid"), dbg.get("expires_at"), ", ".join(dbg.get("scopes", []))))
    except Exception as e:
        log("could not read token details: %s" % str(e)[:200])
    try:
        pages = http("GET", "me/accounts", {"fields": "name,instagram_business_account"}).get("data", [])
        log("Facebook pages this token can see: %s" % (", ".join(
            "%s (instagram %s)" % (p.get("name"), (p.get("instagram_business_account") or {}).get("id", "none"))
            for p in pages) or "none"))
    except Exception as e:
        log("could not list pages: %s" % str(e)[:200])


def http(method, path, params):
    params = dict(params, access_token=token())
    url = path if path.startswith("http") else API + "/" + path
    data = None
    if method == "GET":
        url += "?" + urllib.parse.urlencode(params)
    else:
        data = urllib.parse.urlencode(params).encode()
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data, method=method), timeout=60) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="replace")
            if e.code >= 500 and attempt < 2:
                time.sleep(10)
                continue
            # never echo the URL query: it contains the token
            raise RuntimeError("HTTP %s on %s: %s" % (e.code, path.split("?")[0], body)) from None
        except urllib.error.URLError as e:
            if attempt < 2:
                time.sleep(10)
                continue
            raise RuntimeError("network error on %s: %s" % (path, e.reason)) from None


# ---------------------------------------------------------------- posting
def wait_ready(cid):
    for _ in range(40):  # ~10 minutes
        st = http("GET", cid, {"fields": "status_code,status"})
        if st.get("status_code") == "FINISHED":
            return
        if st.get("status_code") in ("ERROR", "EXPIRED"):
            raise RuntimeError("container %s: %s" % (cid, st))
        time.sleep(15)
    raise RuntimeError("container %s not ready in time" % cid)


def create_reel(url, caption, trial):
    p = {"media_type": "REELS", "video_url": url, "caption": caption, "share_to_feed": "true"}
    if trial:
        del p["share_to_feed"]  # trial reels are not shown to followers
        p["trial_params"] = json.dumps({"graduation_strategy": trial})
        try:
            return http("POST", IG_ID + "/media", p)["id"], "trial reel"
        except RuntimeError as e:
            # Trial Reels need a minimum follower count; fall back to a normal Reel.
            log("   Trial Reel refused (%s); posting as a normal Reel" % str(e)[:200])
            del p["trial_params"]
            p["share_to_feed"] = "true"
    return http("POST", IG_ID + "/media", p)["id"], "reel"


def publish(kind, urls, caption, opts):
    if kind == "story":
        u = urls[0]
        key = "video_url" if u.lower().endswith((".mp4", ".mov")) else "image_url"
        cid = http("POST", IG_ID + "/media", {"media_type": "STORIES", key: u})["id"]
        wait_ready(cid)
        return http("POST", IG_ID + "/media_publish", {"creation_id": cid})["id"], kind
    if kind == "reel":
        trial = opts.get("trial", CONFIG.get("reels_as_trial"))
        if trial is True:
            trial = "SS_PERFORMANCE"
        cid, kind = create_reel(urls[0], caption, trial or None)
    elif kind == "image":
        p = {"image_url": urls[0], "caption": caption}
        if opts.get("alt_text"):
            p["alt_text"] = opts["alt_text"]
        cid = http("POST", IG_ID + "/media", p)["id"]
    else:
        kids = []
        for u in urls[:10]:
            k = http("POST", IG_ID + "/media", {"image_url": u, "is_carousel_item": "true"})["id"]
            wait_ready(k)
            kids.append(k)
        cid = http("POST", IG_ID + "/media",
                   {"media_type": "CAROUSEL", "children": ",".join(kids), "caption": caption})["id"]
    wait_ready(cid)
    return http("POST", IG_ID + "/media_publish", {"creation_id": cid})["id"], kind


def already_on_instagram(caption, since):
    """Guard against double posting: is there already a post with this caption since `since`?"""
    try:
        res = http("GET", IG_ID + "/media", {"fields": "id,caption,timestamp", "limit": 25})
    except RuntimeError as e:
        log("   could not read recent posts for the duplicate check: %s" % e)
        return None
    for m in res.get("data", []):
        ts = datetime.strptime(m["timestamp"], "%Y-%m-%dT%H:%M:%S%z")
        if (m.get("caption") or "").strip() == caption.strip() and ts >= since:
            return m["id"]
    return None


def due_posts():
    now = datetime.now(IST)
    folders = [(n, os.path.join(POSTS, n)) for n in os.listdir(POSTS)]
    if os.path.isdir(STORIES):
        folders += [(n, os.path.join(STORIES, n)) for n in os.listdir(STORIES)]
    for name, d in sorted(folders):
        if not os.path.isdir(d) or name.startswith((".", "_")) or os.path.exists(os.path.join(d, "posted.json")):
            continue
        try:
            when = datetime.strptime(name[:15], "%Y-%m-%d_%H%M").replace(tzinfo=IST)
        except ValueError:
            log("skipping folder with a bad name: " + name)
            continue
        if when <= now:
            yield name, d, when


def cmd_post(dry):
    failed = False
    for name, d, when in due_posts():
        files = sorted(os.listdir(d))
        vids = [f for f in files if f.lower().endswith((".mp4", ".mov"))]
        imgs = [f for f in files if f.lower().endswith((".jpg", ".jpeg"))]
        caption = open(os.path.join(d, "caption.txt"), encoding="utf-8").read().strip() \
            if "caption.txt" in files else ""
        opts = json.load(open(os.path.join(d, "post.json"))) if "post.json" in files else {}
        is_story = os.path.dirname(d) == STORIES
        if is_story and (vids or imgs):
            kind, media = "story", (vids or imgs)[:1]
        elif vids:
            kind, media = "reel", vids[:1]
        elif len(imgs) == 1:
            kind, media = "image", imgs
        elif imgs:
            kind, media = "carousel", imgs
        else:
            log("%s: no media found, skipped" % name)
            continue
        urls = [RAW_BASE + urllib.parse.quote("%s/%s/%s" % (os.path.basename(os.path.dirname(d)), name, f))
                for f in media]
        log("%s: posting %s (%d file%s)%s" % (name, kind, len(media), "" if len(media) == 1 else "s",
                                               " [dry run]" if dry else ""))
        if dry:
            for u in urls:
                log("   would use " + u)
            continue
        try:
            existing = already_on_instagram(caption, when - timedelta(hours=12)) \
                if caption and kind != "story" else None
            if existing:
                media_id, kind = existing, kind + " (found already published)"
            else:
                media_id, kind = publish(kind, urls, caption, opts)
            with open(os.path.join(d, "posted.json"), "w") as f:
                json.dump({"media_id": media_id, "posted_at": datetime.now(IST).isoformat(timespec="seconds"),
                           "kind": kind}, f, indent=2)
            log("%s: published as %s, media id %s" % (name, kind, media_id))
            if not dry:
                break  # one post per run, so a backlog goes out 15 minutes apart instead of all at once
        except Exception as e:
            failed = True
            log("%s: FAILED - %s (will retry on the next run)" % (name, e))
    if failed:
        sys.exit(1)


# ---------------------------------------------------------------- weekly report
def insights(media_id, metrics):
    """Ask for all metrics; if Instagram rejects one, drop it and try again."""
    metrics = list(metrics)
    while metrics:
        try:
            res = http("GET", media_id + "/insights", {"metric": ",".join(metrics)})
            return {m["name"]: (m.get("values") or [{}])[0].get("value", m.get("total_value", {}).get("value"))
                    for m in res.get("data", [])}
        except RuntimeError as e:
            bad = [m for m in metrics if m in str(e)]
            if not bad:
                return {"error": str(e)[:200]}
            metrics = [m for m in metrics if m not in bad]
    return {}


def account_totals(since, until):
    out = {}
    for metric in ("reach", "profile_views", "accounts_engaged", "total_interactions", "website_clicks", "views"):
        try:
            res = http("GET", IG_ID + "/insights", {"metric": metric, "period": "day", "metric_type": "total_value",
                                                    "since": int(since.timestamp()), "until": int(until.timestamp())})
            for m in res.get("data", []):
                out[metric] = m.get("total_value", {}).get("value")
        except RuntimeError:
            pass
    return out


def cmd_report():
    now = datetime.now(IST)
    since = now - timedelta(days=7)
    acct = http("GET", IG_ID, {"fields": "username,followers_count,follows_count,media_count"})

    # follower history, so we can show growth week over week
    os.makedirs(REPORTS, exist_ok=True)
    hist_path = os.path.join(REPORTS, "followers.csv")
    hist = open(hist_path).read().split("\n")[1:] if os.path.exists(hist_path) else []
    hist = [h for h in hist if h.strip()]
    prev = int(hist[-1].split(",")[1]) if hist else None
    with open(hist_path, "a") as f:
        if not hist:
            f.write("date,followers\n")
        f.write("%s,%s\n" % (now.date(), acct.get("followers_count")))

    media = http("GET", IG_ID + "/media", {"fields": "id,caption,media_type,media_product_type,timestamp,permalink,"
                                                     "like_count,comments_count", "limit": 50}).get("data", [])
    rows = []
    for m in media:
        ts = datetime.strptime(m["timestamp"], "%Y-%m-%dT%H:%M:%S%z")
        is_reel = m.get("media_product_type") == "REELS"
        metrics = ["views", "reach", "saved", "shares", "total_interactions"] + \
                  (["ig_reels_avg_watch_time", "reels_skip_rate"] if is_reel else [])
        ins = insights(m["id"], metrics)
        rows.append((ts, m, ins))

    acc = account_totals(since, now)
    fc = acct.get("followers_count")
    growth = "" if prev is None or fc is None else " (%+d since last report)" % (fc - prev)

    L = ["# Instagram weekly report, %s" % now.strftime("%d %b %Y"), "",
         "**@%s**: %s followers%s, %s posts." % (acct.get("username"), fc, growth, acct.get("media_count")), ""]
    if acc:
        names = {"reach": "Accounts reached", "views": "Views", "profile_views": "Profile visits",
                 "accounts_engaged": "Accounts engaged", "total_interactions": "Interactions",
                 "website_clicks": "Link clicks"}
        L += ["## Last 7 days", ""] + ["- %s: %s" % (names[k], v) for k, v in acc.items() if v is not None] + [""]
    else:
        L += ["_Account-level numbers are unavailable; the token probably needs the instagram_manage_insights "
              "permission._", ""]

    def score(r):
        i = r[2]
        return (i.get("views") or 0) + 20 * ((i.get("shares") or 0) + (i.get("saved") or 0))
    week = [r for r in rows if r[0] >= since]
    L += ["## Posts this week", ""]
    if week:
        L += ["| Post | Type | Views | Reach | Likes | Comments | Saves | Shares | Avg watch | Skip rate |",
              "|---|---|---|---|---|---|---|---|---|---|"]
        for ts, m, i in sorted(week, key=score, reverse=True):
            title = (m.get("caption") or "").split("\n")[0][:40].replace("|", "/")
            watch = i.get("ig_reels_avg_watch_time")
            skip = i.get("reels_skip_rate")
            L.append("| [%s](%s) %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
                title or "(no caption)", m.get("permalink"), ts.astimezone(IST).strftime("%d %b"),
                m.get("media_product_type", "").lower(), i.get("views", "-"), i.get("reach", "-"),
                m.get("like_count", "-"), m.get("comments_count", "-"), i.get("saved", "-"), i.get("shares", "-"),
                "%.1fs" % (watch / 1000) if isinstance(watch, (int, float)) else "-",
                "%s%%" % skip if skip is not None else "-"))
        best = max(week, key=score)
        L += ["", "**Best post:** %s, %s views, %s saves, %s shares." % (
            (best[1].get("caption") or "").split("\n")[0][:60], best[2].get("views", "?"),
            best[2].get("saved", "?"), best[2].get("shares", "?"))]
        if any("error" in r[2] for r in week):
            L += ["", "_Some post numbers were unavailable: %s_" % next(r[2]["error"] for r in week if "error" in r[2])]
    else:
        L.append("No posts in the last 7 days.")

    L += competitor_section(since)

    upcoming = [n for n in sorted(os.listdir(POSTS))
                if os.path.isdir(os.path.join(POSTS, n)) and not os.path.exists(os.path.join(POSTS, n, "posted.json"))]
    L += ["", "## Scheduled", "", ("%d post(s) queued, last one %s." % (len(upcoming), upcoming[-1][:10]))
          if upcoming else "**The queue is empty.** Add new folders to posts/ to keep posting."]

    text = "\n".join(L) + "\n"
    path = os.path.join(REPORTS, now.strftime("%Y-%m-%d") + ".md")
    open(path, "w", encoding="utf-8").write(text)
    print(text)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write("report=%s\n" % os.path.relpath(path, ROOT))


def competitor_section(since):
    """Public stats of similar shops via Business Discovery (only works for Business/Creator accounts)."""
    names = CONFIG.get("competitors") or []
    if not names:
        return []
    fields = ("business_discovery.username(%s){username,followers_count,media_count,"
              "media.limit(25){caption,like_count,comments_count,timestamp,permalink,media_product_type,view_count}}")
    rows, missing, posts = [], [], []
    for n in names:
        try:
            bd = http("GET", IG_ID, {"fields": fields % n}).get("business_discovery", {})
        except RuntimeError:
            missing.append(n)
            continue
        week = []
        for m in bd.get("media", {}).get("data", []):
            ts = datetime.strptime(m["timestamp"], "%Y-%m-%dT%H:%M:%S%z")
            if ts >= since:
                eng = (m.get("like_count") or 0) + (m.get("comments_count") or 0)
                week.append((eng, m))
                posts.append((eng, n, m))
        avg = sum(e for e, _ in week) / len(week) if week else 0
        rows.append((n, bd.get("followers_count"), len(week), round(avg)))
    L = ["", "## Competitor watch", ""]
    if rows:
        L += ["| Account | Followers | Posts this week | Avg likes+comments |", "|---|---|---|---|"]
        L += ["| [@%s](https://instagram.com/%s) | %s | %s | %s |" % (n, n, f, c, a) for n, f, c, a in rows]
    if posts:
        L += ["", "**Their best posts this week** (copy the format, not the content):", ""]
        for eng, n, m in sorted(posts, key=lambda x: x[0], reverse=True)[:5]:
            views = (", %s views" % m["view_count"]) if m.get("view_count") else ""
            L.append("- @%s, %s: %s likes+comments%s. [%s](%s)" % (
                n, (m.get("media_product_type") or "").lower(), eng, views,
                ((m.get("caption") or "").split("\n")[0][:70] or "(no caption)").replace("[", "(").replace("]", ")"),
                m.get("permalink")))
    if missing:
        L += ["", "_Could not read: %s (not found, or not a business account). Edit `competitors` in "
              "instagram.json._" % ", ".join("@" + m for m in missing)]
    return L


def cmd_stats():
    """Daily snapshot for the dashboard: account totals, yesterday's account insights,
    per-post lifetime numbers and today's live Stories (their numbers vanish after 24h)."""
    now = datetime.now(IST)
    day_end = now.replace(hour=0, minute=0, second=0, microsecond=0)
    day_start = day_end - timedelta(days=1)
    acct = http("GET", IG_ID, {"fields": "username,followers_count,follows_count,media_count"})
    snap = {"date": str(now.date()), "taken_at": now.isoformat(timespec="minutes"),
            "followers": acct.get("followers_count"), "following": acct.get("follows_count"),
            "posts": acct.get("media_count"), "yesterday": account_totals(day_start, day_end), "media": [], "stories": []}
    for m in http("GET", IG_ID + "/media", {"fields": "id,caption,media_product_type,timestamp,permalink,"
                                                     "like_count,comments_count", "limit": 50}).get("data", []):
        is_reel = m.get("media_product_type") == "REELS"
        ins = insights(m["id"], ["views", "reach", "saved", "shares", "total_interactions"] +
                       (["ig_reels_avg_watch_time", "reels_skip_rate"] if is_reel else []))
        snap["media"].append({"id": m["id"], "title": (m.get("caption") or "").split("\n")[0][:80],
                              "type": (m.get("media_product_type") or "").lower(), "time": m["timestamp"],
                              "link": m.get("permalink"), "likes": m.get("like_count"),
                              "comments": m.get("comments_count"), **ins})
    try:
        for st in http("GET", IG_ID + "/stories", {"fields": "id,timestamp,permalink"}).get("data", []):
            snap["stories"].append({"id": st["id"], "time": st["timestamp"],
                                    **insights(st["id"], ["views", "reach", "replies", "navigation", "link_clicks",
                                                          "shares", "total_interactions"])})
    except RuntimeError as e:
        snap["stories_error"] = str(e)[:200]
    out = os.path.join(ROOT, "stats")
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "%s.json" % now.date()), "w", encoding="utf-8") as f:
        json.dump(snap, f, ensure_ascii=False, indent=1)
    log("stats saved: %s followers, %d posts, %d live stories" % (snap["followers"], len(snap["media"]), len(snap["stories"])))


def stats_catch_up():
    """GitHub sometimes delays or drops scheduled runs. If today's 07:45 snapshot is missing,
    the next post run takes it, so the dashboard never skips a day."""
    now = datetime.now(IST)
    if (now.hour, now.minute) < (7, 45) or os.path.exists(os.path.join(ROOT, "stats", "%s.json" % now.date())):
        return
    log("today's stats snapshot is missing, taking it now")
    try:
        cmd_stats()
    except Exception as e:
        log("stats catch-up FAILED - %s (will retry on the next run)" % e)


def cmd_check():
    try:
        a = http("GET", IG_ID, {"fields": "id,username,media_count,followers_count"})
    except RuntimeError as e:
        log("token can NOT reach account %s: %s" % (IG_ID, str(e)[:200]))
        diagnose()
        sys.exit(1)
    a = http("GET", IG_ID, {"fields": "id,username,media_count,followers_count"})
    log("token works: @%s, %s posts, %s followers" % (a.get("username"), a.get("media_count"), a.get("followers_count")))
    lim = http("GET", IG_ID + "/content_publishing_limit", {"fields": "config,quota_usage"}).get("data", [{}])[0]
    log("publishing quota: %s used of %s per 24h" % (lim.get("quota_usage"), lim.get("config", {}).get("quota_total")))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "post"
    if cmd in ("post", "report", "stats", "check") and not (cmd == "post" and "--dry-run" in sys.argv):
        setup_api()
    if cmd == "post":
        if "--dry-run" not in sys.argv:
            stats_catch_up()
        cmd_post("--dry-run" in sys.argv)
    elif cmd == "report":
        cmd_report()
    elif cmd == "stats":
        cmd_stats()
    elif cmd == "check":
        cmd_check()
    else:
        sys.exit(__doc__)
