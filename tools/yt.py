#!/usr/bin/env python3
"""YouTube-API-Helfer für thinkdeeper / thinkdeeperDE.

Befehle:
  auth-url                     Link zum Anmelden bei Google ausgeben
  exchange "<redirect-URL>"    Code aus der Weiterleitungs-URL gegen Token tauschen (pro Kanal einmal)
  channels                     Verbundene Kanäle anzeigen
  comments [tage]              Unbeantwortete Kommentare der letzten N Tage (Standard 7) als JSON
  reply <channelId> <commentId> "<text>"   Antwort posten (nur nach Freigabe durch Kevin)
  export-secrets               Alle Zugangsdaten als eine Zeile für die Umgebungsvariable YT_SECRETS ausgeben

Zugangsdaten liegen in ~/.yt/ (client.json + token_<channelId>.json) – nie in ein Repo committen.
"""
import json, os, sys, time, urllib.parse, urllib.request, datetime

DIR = os.path.expanduser("~/.yt")


def _load_env_secrets():
    """In geplanten Läufen: Zugangsdaten aus der Umgebungsvariable YT_SECRETS (base64-JSON) nach ~/.yt schreiben."""
    import base64
    raw = os.environ.get("YT_SECRETS")
    if not raw or os.path.exists(os.path.join(DIR, "client.json")):
        return
    data = json.loads(base64.b64decode(raw))
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    for name, content in data.items():
        path = os.path.join(DIR, name)
        with open(path, "w") as f:
            json.dump(content, f)
        os.chmod(path, 0o600)
CLIENT = os.path.join(DIR, "client.json")
SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"
REDIRECT = "https://52kw76mkwy-ux.github.io/thinkdeeper-videos/callback.html"
API = "https://www.googleapis.com/youtube/v3/"


def client():
    with open(CLIENT) as f:
        c = json.load(f)
    return c.get("installed") or c.get("web")


def http(url, data=None, headers=None, method=None):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        sys.exit(f"HTTP {e.code}: {e.read().decode()[:500]}")


def auth_url():
    c = client()
    q = dict(client_id=c["client_id"], redirect_uri=REDIRECT, response_type="code",
             scope=SCOPE, access_type="offline", prompt="consent select_account")
    print("https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode(q))


def exchange(redirect_url):
    c = client()
    code = urllib.parse.parse_qs(urllib.parse.urlparse(redirect_url).query).get("code", [redirect_url])[0]
    tok = http("https://oauth2.googleapis.com/token", urllib.parse.urlencode(dict(
        code=code, client_id=c["client_id"], client_secret=c["client_secret"],
        redirect_uri=REDIRECT, grant_type="authorization_code")).encode())
    if "refresh_token" not in tok:
        sys.exit("Kein refresh_token erhalten – Anmeldung nochmal mit neuem Link machen.")
    ch = http(API + "channels?part=snippet&mine=true",
              headers={"Authorization": "Bearer " + tok["access_token"]})["items"][0]
    tok.update(channel_id=ch["id"], channel_title=ch["snippet"]["title"],
               expires_at=time.time() + tok["expires_in"] - 60)
    path = os.path.join(DIR, f"token_{ch['id']}.json")
    with open(path, "w") as f:
        json.dump(tok, f)
    os.chmod(path, 0o600)
    print(f"Verbunden: {ch['snippet']['title']} ({ch['id']})")


def tokens():
    for n in sorted(os.listdir(DIR)):
        if n.startswith("token_"):
            yield os.path.join(DIR, n)


def access(path):
    with open(path) as f:
        tok = json.load(f)
    if time.time() > tok.get("expires_at", 0):
        c = client()
        new = http("https://oauth2.googleapis.com/token", urllib.parse.urlencode(dict(
            refresh_token=tok["refresh_token"], client_id=c["client_id"],
            client_secret=c["client_secret"], grant_type="refresh_token")).encode())
        tok.update(access_token=new["access_token"], expires_at=time.time() + new["expires_in"] - 60)
        with open(path, "w") as f:
            json.dump(tok, f)
    return tok


def get(tok, endpoint, **params):
    return http(API + endpoint + "?" + urllib.parse.urlencode(params),
                headers={"Authorization": "Bearer " + tok["access_token"]})


def channels():
    for p in tokens():
        t = access(p)
        print(t["channel_id"], t["channel_title"])


def comments(days=7):
    since = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=int(days))
    out = []
    for p in tokens():
        t = access(p)
        page = None
        while True:
            params = dict(part="snippet,replies", allThreadsRelatedToChannelId=t["channel_id"],
                          maxResults=100, order="time", textFormat="plainText")
            if page:
                params["pageToken"] = page
            r = get(t, "commentThreads", **params)
            stop = False
            for th in r.get("items", []):
                top = th["snippet"]["topLevelComment"]["snippet"]
                ts = datetime.datetime.fromisoformat(top["publishedAt"].replace("Z", "+00:00"))
                if ts < since:
                    stop = True
                    break
                if top.get("authorChannelId", {}).get("value") == t["channel_id"]:
                    continue
                replies = th.get("replies", {}).get("comments", [])
                if any(c["snippet"].get("authorChannelId", {}).get("value") == t["channel_id"] for c in replies):
                    continue
                out.append(dict(channel=t["channel_title"], channelId=t["channel_id"],
                                videoId=th["snippet"]["videoId"], commentId=th["id"],
                                author=top["authorDisplayName"], text=top["textDisplay"],
                                likes=top["likeCount"], published=top["publishedAt"]))
            page = r.get("nextPageToken")
            if stop or not page:
                break
    print(json.dumps(out, ensure_ascii=False, indent=1))


def export_secrets():
    import base64
    data = {n: json.load(open(os.path.join(DIR, n))) for n in os.listdir(DIR) if n.endswith(".json")}
    print(base64.b64encode(json.dumps(data).encode()).decode())


def reply(channel_id, comment_id, text):
    t = access(os.path.join(DIR, f"token_{channel_id}.json"))
    body = json.dumps({"snippet": {"parentId": comment_id, "textOriginal": text}}).encode()
    r = http(API + "comments?part=snippet", body, method="POST",
             headers={"Authorization": "Bearer " + t["access_token"], "Content-Type": "application/json"})
    print("Gepostet:", r["id"])


if __name__ == "__main__":
    os.makedirs(DIR, exist_ok=True)
    _load_env_secrets()
    cmd, args = (sys.argv[1], sys.argv[2:]) if len(sys.argv) > 1 else ("help", [])
    {"auth-url": auth_url, "exchange": exchange, "channels": channels,
     "comments": comments, "reply": reply, "export-secrets": export_secrets}.get(cmd, lambda *a: print(__doc__))(*args)
