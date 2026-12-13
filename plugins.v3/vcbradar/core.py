"""Public RSS parsing, live media matching and notification state for VCB Radar."""
import errno
import json
import os
import re
import socket
import unicodedata
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
from http.client import HTTPException, IncompleteRead, RemoteDisconnected
from ipaddress import ip_address
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

DEFAULT_RSS_URL = "https://vcb-s.com/feed"
RSS_LIMIT = 2_000_000
RSS_TIMEOUT = 20
RELEASE_SUFFIX = re.compile(
    r"\s+(?=(?:\d{1,2}[- ]?bit|\d{3,4}[pi]|\d{3,4}[x×]\d{3,4}|(?:BD|WEB|DVD)Rip)\b)", re.I
)
INDEX_TITLE = re.compile(r"\b(?:project|release)\s*(?:list|index)\b|作品[项項]目[列清][表單单]|[项項]目列表", re.I)
PUBLIC_URL = re.compile(r"https://(?:nyaa\.si/view|vcb-s\.com/archives)/[1-9][0-9]{0,11}")
UNSAFE = re.compile(
    r"(?i)(?:\b(?:https?|ftp|smb|file|strm|magnet):|www\.|"
    r"\b(?:password|passwd|token|secret|authorization|auth|cookie|api[_ -]?key|credential|username)\b\s*[:=]|"
    r"\b(?:bearer|basic)\s+[a-z0-9_.+/=-]{12,}|"
    r"\b(?:gh[pousr]_|github_pat_|sk-|AKIA)[a-z0-9_-]{8,}|"
    r"\b(?:[0-9]{1,3}\.){3}[0-9]{1,3}\b|(?:[a-f0-9]{0,4}:){2,}[a-f0-9]{0,4}\b|"
    r"\b(?:localhost|[a-z0-9-]+\.(?:local|internal|lan))\b|"
    r"[\\<>@%]|(?:^|[\s(])/(?!\s)|\b[a-z]:/|[\w.-]/[\w.-]+/|"
    r"\b[a-z0-9_-]{28,}\b|[\x00-\x1f\x7f])"
)


def clean_text(value):
    """Drop unsafe source free text instead of copying excerpts from it."""
    if not isinstance(value, str) or UNSAFE.search(value):
        return ""
    return value.strip()[:320]


def utcnow():
    return datetime.now(timezone.utc)


def public_feed_url(url):
    parts = urlsplit(url)
    if (parts.scheme != "https" or not parts.hostname or parts.username is not None
            or parts.password is not None or parts.fragment or parts.port not in (None, 443)
            or any(re.search(r"auth|cookie|token|key|secret|pass", key, re.I)
                   for key, _ in parse_qsl(parts.query))):
        raise ValueError("invalid feed URL")
    addresses = socket.getaddrinfo(parts.hostname, 443, type=socket.SOCK_STREAM)
    if not addresses or any(not ip_address(address[4][0]).is_global for address in addresses):
        raise ValueError("non-public feed address")


class PublicFeedRedirect(HTTPRedirectHandler):
    max_redirections = 3

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        public_feed_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def canonical_release(value):
    try:
        parts = urlsplit(value)
    except ValueError:
        return ""
    host = {"www.vcb-s.com": "vcb-s.com", "www.nyaa.si": "nyaa.si"}.get(parts.netloc, parts.netloc)
    path = parts.path.rstrip("/")
    if host == "vcb-s.com" and path == "":
        post = dict(parse_qsl(parts.query)).get("p", "")
        path = f"/archives/{post}" if post.isascii() and post.isdecimal() else ""
    if parts.scheme in ("https", "http") and host and "@" not in host:
        canonical = f"https://{host}{path}"
        if PUBLIC_URL.fullmatch(canonical):
            return canonical
        if (parts.scheme == "https" and not parts.query and not parts.fragment
                and re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", host)
                and not UNSAFE.search(host) and clean_text(path.lstrip("/")) == path.lstrip("/") and not path.startswith("/download")):
            return canonical
    return ""


def parse_rss(raw):
    if len(raw) > RSS_LIMIT or b"\x00" in raw or re.search(br"<!\s*(?:DOCTYPE|ENTITY)\b", raw, re.I):
        raise ValueError("unsupported RSS XML")
    root = ET.fromstring(raw)
    channel = root.find("channel") if root.tag == "rss" else None
    if channel is None:
        raise ValueError("expected RSS channel")
    items = []
    for entry in channel.findall("item")[:100]:
        title = clean_text(entry.findtext("title"))
        link = entry.findtext("{https://nyaa.si/xmlns/nyaa}view") or entry.findtext("link", "")
        guid = entry.findtext("guid", "").strip()
        if "nyaa.si/download/" in link and canonical_release(guid):
            link = guid
        link = canonical_release(link.strip())
        link = link or canonical_release(guid)
        if title and (link or guid) and not INDEX_TITLE.search(title):
            try:
                published = parsedate_to_datetime(entry.findtext("pubDate", "")).isoformat()
            except (ValueError, OverflowError):
                published = ""
            items.append({"title": title, "link": link, "published": published,
                          "guid": guid})
    return items


def retryable_rss_error(error):
    if isinstance(error, HTTPError):
        return False
    if isinstance(error, URLError):
        error = error.reason
    return (isinstance(error, (TimeoutError, ConnectionError, RemoteDisconnected, IncompleteRead))
            or isinstance(error, OSError) and error.errno in {
                socket.EAI_AGAIN, errno.ETIMEDOUT, errno.ENETUNREACH, errno.EHOSTUNREACH,
            })


def fetch_rss(url, proxies: dict[str, str] | None = None):
    opener = build_opener(ProxyHandler(proxies or {}), PublicFeedRedirect())
    for attempt in range(2):
        try:
            public_feed_url(url)
            request = Request(url, headers={"User-Agent": "VCB-Radar/2.0.0",
                                            "Accept": "application/rss+xml, application/xml, text/xml"})
            with opener.open(request, timeout=RSS_TIMEOUT) as response:
                return parse_rss(response.read(RSS_LIMIT + 1))
        except (OSError, HTTPException) as error:
            if attempt or not retryable_rss_error(error):
                raise


def rss_error(error):
    if isinstance(error, HTTPError):
        error.close()
        return f"HTTP {error.code}"
    if isinstance(error, TimeoutError) or isinstance(error, URLError) and isinstance(error.reason, TimeoutError):
        return "连接或读取超时"
    if isinstance(error, (ValueError, ET.ParseError)):
        return "源地址或 RSS 格式无效"
    return "网络连接失败"


def read_json(path, limit=8_000_000):
    with path.open("rb") as source:
        data = source.read(limit + 1)
    if len(data) > limit:
        raise ValueError("JSON exceeds limit")
    return json.loads(data.decode("utf-8-sig"))


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)



SEASON = re.compile(r"\b(?:season\s*|s(?=\d))(\d{1,2})\b|第\s*(\d{1,2})\s*[季期]", re.I)
SPECIAL = re.compile(r"\b(?:ova|oad|sp|specials?)\b", re.I)
MOVIE = re.compile(r"\bmovie\b|[劇剧]場版|剧场版", re.I)
TAG = re.compile(r"\[([^\[\]]+)\]")


def publication_title(title):
    title = unicodedata.normalize("NFKC", title)
    return re.sub(r"^\[VCB[- ]Studio\]\s*", "", title, flags=re.I)


def title_aliases(title, publication=False):
    title = publication_title(title) if publication else unicodedata.normalize("NFKC", title or "")
    if publication:
        title = RELEASE_SUFFIX.split(title, maxsplit=1)[0]
        title = TAG.sub("", title)
    aliases = set()
    for part in re.split(r"\s+/\s+", title):
        variants = [part]
        if publication:
            variants.append(re.sub(
                rf"(?:[\s:：(（-]+(?:{SEASON.pattern}|{SPECIAL.pattern}|{MOVIE.pattern})[\s:：)）-]*)+$",
                "", part.strip(), flags=re.I))
        for variant in variants:
            normalized = "".join(ch for ch in variant.casefold() if ch.isalnum())
            if len(normalized) >= (4 if normalized.isascii() else 2):
                aliases.add(normalized)
    return aliases


def release_scope(title):
    title = publication_title(title)
    main = RELEASE_SUFFIX.split(title, maxsplit=1)[0]
    tags = " ".join(TAG.findall(title))
    scope = main + " " + tags
    seasons = {int(first or second) for first, second in SEASON.findall(scope)}
    if MOVIE.search(scope):
        return "movie", seasons
    if SPECIAL.search(scope):
        return "special", {0}
    return "series" if seasons else "", seasons


def media_paths(row):
    return [path for path in (row.get("Path"), *(source.get("Path") for source in row.get("MediaSources") or []))
            if isinstance(path, str) and path.strip()]


def episode_season(row):
    number = row.get("ParentIndexNumber")
    if type(number) is int:
        return number
    for path in media_paths(row):
        match = re.search(r"\bS(\d{1,2})E\d+", re.split(r"[/\\]", path)[-1], re.I)
        if match:
            return int(match[1])
    return None


def media_scope(row, scope, seasons):
    if row["Type"] == "Movie":
        return [row] if scope in ("", "movie") else []
    if scope == "movie":
        return []
    episodes = row.get("Episodes", [])
    if seasons:
        selected = [episode for episode in episodes if episode_season(episode) in seasons]
        return selected if seasons <= {episode_season(episode) for episode in selected} else []
    return episodes or [row]


def release_identities(item):
    identities = {value for value in (canonical_release(item["link"]), canonical_release(item["guid"])) if value}
    if item["guid"]:
        identities.add("guid:" + sha256(item["guid"].encode()).hexdigest())
    return identities


def match_rss(works, items, keyword):
    titles = defaultdict(dict)
    for row in works:
        names = title_aliases(row.get("Name")) | title_aliases(row.get("OriginalTitle"))
        for alias in names:
            titles[alias][row["Id"]] = row
    hits = []
    keyword = keyword.casefold()
    for item in items:
        scope, seasons = release_scope(item["title"])
        aliases = title_aliases(item["title"], publication=True)
        candidates = {key: row for alias in aliases for key, row in titles[alias].items()}
        candidates = [(row, media_scope(row, scope, seasons)) for row in candidates.values()]
        candidates = [(row, media) for row, media in candidates if media]
        if len(candidates) != 1:
            continue
        row, media = candidates[0]
        paths = [media_paths(entry) for entry in media]
        if all(paths) and any(not any(keyword in path.casefold() for path in entry) for entry in paths):
            work = clean_text(row.get("Name")) or clean_text(row.get("OriginalTitle")) or "在库作品"
            hits.append({"work": work, "identities": item.get("identities") or sorted(release_identities(item)),
                         **{key: item[key] for key in ("title", "link", "published")}})
    return hits


def load_ledger(path):
    try:
        ledger = read_json(path, limit=32_000_000)
    except FileNotFoundError:
        return {"schema_version": 2, "seen": [], "recent": []}
    version, seen, recent = ledger["schema_version"], ledger["seen"], ledger["recent"]
    if (type(version) is not int or version not in (1, 2) or not isinstance(seen, list)
            or not all(isinstance(key, str) for key in seen) or not isinstance(recent, list)
            or len(recent) > 20):
        raise ValueError("invalid notification ledger")
    if version == 1:
        # Previously RSS identities were scoped by work. Retain the published link and GUID aliases.
        seen = [key.split("|", 2)[2] for key in seen if key.startswith("rss|") and key.count("|") == 2]
        # Old digests can contain retired status alerts.
        recent = []
    for record in recent:
        if (set(record) != {"at", "state", "text"} or record["state"] not in ("reserved", "submitted", "uncertain")
                or not all(isinstance(value, str) for value in record.values())):
            raise ValueError("invalid notification record")
    return {"schema_version": 2, "seen": sorted(set(seen)), "recent": recent}


def pending_releases(items, ledger):
    """Resolve linked release identities, including duplicate entries in a single feed."""
    seen = set(ledger["seen"])
    groups = []
    for item in items:
        keys = release_identities(item)
        if not keys:
            continue
        overlaps = [group for group in groups if group[1] & keys]
        if overlaps:
            item = overlaps[0][0]
            keys |= set().union(*(group[1] for group in overlaps))
            groups = [group for group in groups if group not in overlaps]
        groups.append((item, keys))
    pending = []
    for item, keys in groups:
        if seen & keys:
            seen.update(keys)
        else:
            pending.append({**item, "identities": sorted(keys)})
    ledger["seen"] = sorted(seen)
    return pending
