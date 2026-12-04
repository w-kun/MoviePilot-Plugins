"""Emby inventory, conservative matching and checked writes. Standard library only."""
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import re
import tempfile
import unicodedata
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, ProxyHandler, build_opener
from uuid import uuid4

COLLECTION_ITEM_TYPES = {"tvshows": "Series", "movies": "Movie"}
DEFAULT_ITEM_TYPES = "Series,Movie"
FIELDS = "Path,ProviderIds,OriginalTitle,CommunityRating,PremiereDate,ProductionYear,RunTimeTicks,ParentId"
PRIVATE = re.compile(r"(?:[?&](?:api[_-]?key|token|access[_-]?token|password|secret|signature|sessionid)=|https?://[^/\s]+:[^/@\s]+@)", re.I)
PRIVATE_KEY = re.compile(r"^(?:api[_-]?key|token|access[_-]?token|password|authorization|x-emby-token|sessionid|cookie|secret)$", re.I)
CUT = re.compile(r"総集編|總集篇|总集篇|再編集|特別編|合集|director.?s cut|recap|compilation|split.cour|第[２2二]クール|後編|前編|part\s*[2-9]|season\s*[2-9]|第[２-９2-9二三四五六七八九]期", re.I)
SECTION = re.compile(r"\b(?:part|cour)\s*(?:1|i|one)\b|前半|分割", re.I)
NON_MAIN = re.compile(r"総集編|總集篇|总集篇|再編集|特別編|合集|劇場版|剧场版|映画|\b(?:movie|film|recap|compilation|remake|remaster)\b|重制|重製|リメイク", re.I)


class Stop(RuntimeError):
    """Fixed, safe reason for stopping a run."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf8") as stream:
            json.dump(value, stream, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf8"))


def utcnow():
    return datetime.now(timezone.utc).isoformat()


class Emby:
    def __init__(self, host, key, *, allow_write=False):
        host = host.rstrip("/")
        if "://" not in host:
            host = "http://" + host
        url = urlsplit(host)
        if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password or url.query or url.fragment or not key:
            raise Stop("Emby 地址或认证配置无效")
        self.base = host if url.path.lower().endswith("/emby") else host + "/emby"
        self._key = key
        self._allow_write = allow_write
        self.calls = Counter()
        self._opener = build_opener(ProxyHandler({}), NoRedirect())
        self.admin = None

    def request(self, route, *, dto=None, **params):
        method = "GET" if dto is None else "POST"
        if method == "POST" and not self._allow_write:
            raise Stop("只读连接阻止了写入")
        target = self.base + "/" + route
        if params:
            target += "?" + urlencode(params)
        self.calls[method] += 1
        try:
            headers = {"X-Emby-Token": self._key}
            data = None
            if dto is not None:
                headers["Content-Type"] = "application/json"
                data = json.dumps(dto, ensure_ascii=False, allow_nan=False).encode()
            with self._opener.open(Request(target, data, headers, method=method), timeout=25) as reply:
                return json.load(reply) if method == "GET" else reply.status
        except (ValueError, OSError):
            raise Stop("Emby 请求或解析失败") from None

    def server_id(self):
        result = self.request("System/Info/Public").get("Id")
        if not result:
            raise Stop("Emby 缺少服务器标识")
        return result

    def rows(self, **params):
        rows = []
        while True:
            page = self.request("Items", Recursive="true", EnableTotalRecordCount="true", SortBy="Id",
                                Limit=400, StartIndex=len(rows), **params)
            batch, total = page["Items"], page["TotalRecordCount"]
            rows.extend(batch)
            if len(rows) == total:
                break
            if not batch or len(rows) > total:
                raise Stop("Emby 分页结果不一致")
        if len({r["Id"] for r in rows}) != len(rows):
            raise Stop("Emby 分页含重复条目")
        return rows

    def inventory(self, names):
        folders = self.request("Library/VirtualFolders")
        result = {}
        for name in names:
            roots = [r for r in folders if r.get("Name") == name and r.get("ItemId")]
            if len(roots) != 1:
                raise Stop("媒体库白名单未能唯一定位，请检查库名是否与 Emby 完全一致")
            root = roots[0]
            collection = str(root.get("CollectionType") or "").lower()
            item_types = COLLECTION_ITEM_TYPES.get(collection, DEFAULT_ITEM_TYPES)
            result[name] = self.rows(ParentId=root["ItemId"], IncludeItemTypes=item_types, Fields=FIELDS)
        return result

    def structure(self, item_id, *, full=False):
        fields = ("Id", "Name", "Type", "Path", "ParentId", "IndexNumber", "ParentIndexNumber",
                  "IndexNumberEnd", "SeasonId", "SeriesId", "ProviderIds", "PremiereDate")
        return [{k: r.get(k) for k in fields}
                for r in self.rows(ParentId=item_id, IncludeItemTypes="Season,Episode" if full else "Season",
                                   Fields="Path,ProviderIds,ParentId,PremiereDate")]

    def dto(self, item_id):
        if self.admin is None:
            admins = [u["Id"] for u in self.request("Users") if u.get("Policy", {}).get("IsAdministrator")]
            if not admins:
                raise Stop("未取得可读取完整 DTO 的 Emby 用户")
            self.admin = admins[0]
        return self.request(f"Users/{quote(self.admin, safe='')}/Items/{quote(item_id, safe='')}")

    def update(self, item_id, dto):
        if item_id != dto.get("Id"):
            raise Stop("目标与 DTO 的条目编号不一致")
        return self.request(f"Items/{quote(item_id, safe='')}", dto=dto)

    def safe(self, value):
        if isinstance(value, dict):
            return all(not PRIVATE_KEY.fullmatch(k) and self.safe(k) and self.safe(v) for k, v in value.items())
        if isinstance(value, (tuple, list)):
            return all(map(self.safe, value))
        if isinstance(value, str):
            return self._key not in value and not PRIVATE.search(value)
        return True


def normalize(value):
    return "".join(c for c in unicodedata.normalize("NFKC", value or "").casefold() if c.isalnum())


def provider(row, key):
    values = row.get("ProviderIds") or {}
    return next((str(v) for k, v in values.items() if k.casefold() == key and v), "")


def subject_id(value):
    found = re.fullmatch(r"(?:bgm[-_:])?(\d+)", value, flags=re.I)
    if not found:
        found = re.fullmatch(r"https?://(?:bgm\.tv|bangumi\.tv|chii\.in)/subject/(\d+)/?", value, flags=re.I)
    return int(found[1]) if found else None


def day(value):
    try:
        return date.fromisoformat((value or "")[:10])
    except ValueError:
        return None


def same_score(before, after):
    return isinstance(before, (float, int)) and isinstance(after, (float, int)) and abs(before - after) < 0.0001


def first_season(seasons):
    first = [s for s in seasons if s.get("Type") == "Season" and s.get("IndexNumber") == 1]
    return first[0] if len(first) == 1 else None


class Catalog:
    def __init__(self, subjects, mapping):
        self.subjects = {r["id"]: r for r in subjects}
        self.forward = defaultdict(set)
        self.reverse = defaultdict(set)
        self.ranges = defaultdict(set)
        self.partial = defaultdict(set)
        self.names = defaultdict(set)
        for row in self.subjects.values():
            names = {normalize(v) for v in (row.get("name"), row.get("name_cn"), *row.get("aliases", []))}
            for name in names - {""}:
                self.names[name].add(row["id"])
        for item in mapping["subjects"]:
            sid = item["bangumiId"]
            for target in item["targets"]:
                if target["type"] in {"movie", "tv"}:
                    key = (target["type"], str(target["id"]), target.get("season"))
                    self.reverse[sid].add(key)
                    if target.get("episode") is None:
                        self.forward[key].add(sid)
                    else:
                        start = target["episode"]
                        end = target.get("episodeEnd", start)
                        self.ranges[key].add((sid, start, end))
                        self.partial[sid].add((key, start, end))

    def split_first(self, key, episodes, local, original, title_ids):
        ranges = self.ranges[key]
        if self.forward[key] or len(ranges) < 2 or not local or not original:
            return None
        if any(type(start) is not int or type(end) is not int or not 0 < start <= end
               for _, start, end in ranges):
            return None
        ordered = sorted(ranges, key=lambda entry: entry[1])
        ids = {sid for sid, _, _ in ordered}
        if len(ids) != len(ordered):
            return None
        first_id = ordered[0][0]
        if first_id not in self.names[original] or title_ids - ids:
            return None
        next_episode = 1
        previous_id = None
        previous_date = None
        for sid, start, end in ordered:
            sub = self.subjects.get(sid, {})
            released = day(sub.get("date"))
            if (self.reverse[sid] != {key} or self.partial[sid] != {(key, start, end)}
                    or sub.get("platform") != 1 or not released or not sub.get("name")
                    or NON_MAIN.search(sub["name"]) or NON_MAIN.search(sub.get("name_cn") or "")
                    or start != next_episode):
                return None
            if previous_id is None:
                if released.year != local.year or abs((released - local).days) > 21:
                    return None
            else:
                previous = self.subjects[previous_id]
                if (not 0 < (released - previous_date).days < 185
                        or ([3, sid] not in previous.get("relations", [])
                            and [2, previous_id] not in sub.get("relations", []))):
                    return None
            previous_id, previous_date = sid, released
            next_episode = end + 1
        if len(episodes) != next_episode - 1 or any(
            number != expected for expected, number in enumerate(sorted(episodes), 1)
        ):
            return None
        return first_id

    def whole_series(self, key, sid, seasons):
        numbers = [s.get("IndexNumber") for s in seasons if s.get("Type") == "Season"]
        if any(type(number) is not int or number < 0 for number in numbers):
            return False
        regular = sorted(number for number in numbers if number > 0)
        if len(regular) < 2 or regular != list(range(1, len(regular) + 1)):
            return False
        expected = {(key[0], key[1], number) for number in regular}
        return (self.reverse[sid] == expected and not self.partial[sid]
                and all(self.forward[k] == {sid} and not self.ranges[k] for k in expected))

    def match(self, row, seasons, score_lookup=None, *, allow_split_cour_first=False,
              allow_multi_season_whole=False, episodes=()):
        movie = row["Type"] == "Movie"
        first = None if movie else first_season(seasons)
        if not movie and first is None:
            return None, "未发现唯一第 1 季"
        key = ("movie" if movie else "tv", provider(row, "tmdb"), None if movie else 1)
        ids = self.forward.get(key, set())
        row_titles = [row.get("Name") or "", row.get("OriginalTitle") or ""]
        original = normalize(row_titles[1])
        title_ids = set().union(*(self.names[n] for value in row_titles if (n := normalize(value))))
        local = day((first or row).get("PremiereDate") or row.get("PremiereDate"))
        split = whole = False
        if key[1] and not movie and allow_split_cour_first and not ids and self.ranges.get(key):
            sid = self.split_first(key, episodes, local, original, {
                candidate for candidate in title_ids if self.subjects[candidate].get("platform") == 1
            })
            split = sid is not None
        if not split and (not key[1] or len(ids) != 1):
            return None, "缺少唯一 OpenAni TMDB / 季标识"
        if allow_split_cour_first and not movie and ids and self.ranges.get(key):
            return None, "第 1 季同时存在整季与分段映射，需复核"
        if not split:
            sid = next(iter(ids))
            whole = (not movie and allow_multi_season_whole and self.reverse[sid] != {key}
                     and self.whole_series(key, sid, seasons))
        sub = self.subjects.get(sid)
        if not sub or (self.reverse[sid] != {key} and not whole):
            return None, "条目不存在或映射到其他季/作品"
        embedded = [provider(row, "bangumi")] + ([provider(first, "bangumi")] if first else [])
        if any(v and subject_id(v) != sid for v in embedded) or any(
            s is not first and (v := provider(s, "bangumi"))
            and (subject_id(v) != sid if whole and s.get("IndexNumber", 0) > 0
                 else subject_id(v) == sid) for s in seasons
        ):
            return None, "Emby 已有 Bangumi 标识冲突"
        titles = [*row_titles, sub.get("name") or ""]
        filename = re.split(r"[/\\]", row.get("Path") or "")[-1]
        if any(CUT.search(n) or SECTION.search(n) for n in [*titles, filename]):
            return None, "标题含季别、分割放送或其他剪辑标记"
        released = day(sub.get("date"))
        platforms = {3} if movie else {1, 5}
        if split or whole:
            series_date = day(row.get("PremiereDate"))
            if (not original or sid not in self.names[original] or sub.get("platform") != 1
                    or not released or row.get("ProductionYear") not in {None, released.year}
                    or (series_date and abs((series_date - released).days) > 21)
                    or any(NON_MAIN.search(n) for n in [*titles, filename, sub.get("name_cn") or ""])
                    or any(self.subjects[s].get("platform") in platforms
                           and not day(self.subjects[s].get("date")) for s in title_ids - {sid})):
                return None, "首播、原名或 TV 正片身份存在歧义"
        if sid not in title_ids or sub.get("platform") not in platforms or not released or not local:
            return None, "原名/别名、日期或作品类型未对齐"
        if released.year != local.year or (movie and row.get("ProductionYear") not in {None, released.year}):
            return None, "年份不一致"
        peers = {s for s in title_ids if self.subjects[s].get("platform") in platforms
                 and (d := day(self.subjects[s].get("date"))) and d.year == released.year}
        if split:
            peers -= {other for other, _, _ in self.ranges[key] if other != sid}
        if peers != {sid}:
            return None, "同年同名候选不唯一"
        if movie:
            minutes = row.get("RunTimeTicks") or 0
            if not minutes or not sub.get("minutes") or abs(minutes / 600_000_000 - sub["minutes"]) > 5:
                return None, "电影时长缺证据或相差超过 5 分钟"
        elif abs((local - released).days) > 21:
            return None, "首播日期相差超过 21 天"
        if not movie and not split and any(relation in {2, 3} and (linked := self.subjects.get(other))
                             and (other_date := day(linked.get("date")))
                             and abs((other_date - released).days) < 185
                             for relation, other in sub.get("relations", [])):
            return None, "半年内有前传或续作，需复核分割放送"
        score = sub.get("score")
        if not (isinstance(score, (int, float)) and 0 < score <= 10 and sub.get("votes", 0) >= 5) and score_lookup:
            score = score_lookup(sub)
        if not isinstance(score, (int, float)) or not 0 < score <= 10:
            return None, "Bangumi 暂无可用评分"
        if sub.get("votes", 0) < 5 and score == sub.get("score") and not score_lookup:
            return None, "Bangumi 评分票数不足"
        return (sid, score), ""


def identity(row):
    return {k: row.get(k) for k in ("Id", "Type", "Name", "OriginalTitle", "Path", "ProviderIds")}


class Baseline:
    def __init__(self, data, server_id):
        if data.get("schema") != 1 or data.get("server_id") != server_id or not data.get("records"):
            raise Stop("基线缺失、格式错误或属于另一台 Emby")
        self.records = {}
        self.identities = defaultdict(set)
        for row in data["records"]:
            key = (row["library"], row["identity"]["Id"])
            if key in self.records or row["status"] not in {"covered", "manual", "skip"}:
                raise Stop("基线含重复条目或无效状态")
            self.records[key] = row
            for key in self.alias_keys(row["library"], row["identity"]):
                self.identities[key].add(row["status"])

    @staticmethod
    def alias_keys(library, row):
        keys = [("tmdb", provider(row, "tmdb")), ("bangumi", subject_id(provider(row, "bangumi")))]
        keys += [("title", normalize(row.get(field))) for field in ("Name", "OriginalTitle")]
        return {(library, kind, value) for kind, value in keys if value}

    def classify(self, library, row):
        old = self.records.get((library, row["Id"]))
        if old:
            if old["status"] in {"manual", "skip"}:
                return ("manual" if old["status"] == "manual" else "excluded"), "历史人工待定或明确跳过"
            expected = old["identity"]
            providers = {k.casefold(): str(v) for k, v in (row.get("ProviderIds") or {}).items()}
            historical = {k.casefold(): str(v) for k, v in (expected.get("ProviderIds") or {}).items()}
            if (any(expected.get(k) != row.get(k) for k in ("Id", "Type", "Path"))
                    or any(providers.get(k) != v for k, v in historical.items())):
                return "manual", "覆盖条目身份已变化"
            return "covered", "已覆盖" if same_score(old["score"], row.get("CommunityRating")) else "存量评分漂移，仅报告"
        prior = set().union(*(self.identities.get(k, set()) for k in self.alias_keys(library, row)))
        if prior & {"manual", "skip"}:
            return "manual", "TMDB 标识与历史人工待定或排除项相同"
        if prior and row["Type"] == "Series":
            return "manual", "已有同 TMDB 番剧，疑似重建或重复"
        if prior and row["Type"] == "Movie":
            return "manual", "已有同片记录，需核对是否重建或新压制"
        return None


def protected_changes(before, after, allow_overview):
    ignored = {"CommunityRating", "Etag", "DateModified", "UserData"}
    absent = object()
    changes = {k for k in before.keys() | after.keys()
               if before.get(k, absent) != after.get(k, absent) and k not in ignored}
    if allow_overview and "Overview" in changes:
        first, second = before.get("Overview"), after.get("Overview")
        if isinstance(first, str) and isinstance(second, str) and first.strip() == second.strip():
            changes.remove("Overview")
    return changes


def checked_write(api, row, score, directory, allow_overview, seasons):
    item_id = row["Id"]
    before = api.dto(item_id)
    evidence_fields = ("PremiereDate", "ProductionYear", "RunTimeTicks", "ParentId")
    if (identity(row) != identity(before) or not api.safe(before)
            or any(before.get(k) != row.get(k) for k in evidence_fields)
            or not {"People", "Name", "ProviderIds", "Type", "Id"} <= before.keys()
            or not isinstance(before["People"], list)):
        raise Stop("条目身份变化、完整 DTO 缺失或含敏感值")
    if before.get("LockData") or "CommunityRating" in (before.get("LockedFields") or []):
        raise Stop("条目或社区评分已锁定")
    if same_score(before.get("CommunityRating"), score):
        return False
    if before.get("CommunityRating") != row.get("CommunityRating"):
        raise Stop("本轮扫描后评分已被其他进程改变")
    structural_before = api.structure(item_id, full=True) if row["Type"] == "Series" else []
    if [s for s in structural_before if s["Type"] == "Season"] != seasons:
        raise Stop("本轮扫描后季结构变化")
    if not api.safe(structural_before):
        raise Stop("季集结构含敏感值")
    journal = directory / "write_pending.json"
    snapshot = directory / "before" / f"{uuid4().hex}.json"
    atomic_json(snapshot, {"dto": before, "structure": structural_before})
    atomic_json(journal, {"at": utcnow(), "item_id": item_id, "score": score, "snapshot": snapshot.name})
    if api.update(item_id, {**before, "CommunityRating": score}) != 204:
        raise Stop("写入状态待人工对账")
    after = api.dto(item_id)
    changes = protected_changes(before, after, allow_overview)
    if "People" in changes:
        raise Stop("人物关联发生变化")
    if changes or not same_score(after.get("CommunityRating"), score):
        raise Stop("评分或保护字段回验失败")
    if structural_before and structural_before != api.structure(item_id, full=True):
        raise Stop("季集结构回验失败")
    return True


def run(api, directory, names, baseline_data, catalog, *, dry_run=True, limit=5,
        allow_overview=True, score_lookup=None, allow_split_cour_first=False,
        allow_multi_season_whole=False):
    directory = Path(directory)
    if not names:
        raise Stop("请先填写需要扫描的 Emby 动画媒体库名称（例如：动漫,动画电影），留空不会扫描任何库")
    if len(set(names)) != len(names):
        raise Stop("目标媒体库白名单包含重复名称")
    if not 1 <= limit <= 50:
        raise Stop("单次写入上限必须为 1–50")
    server_id = api.server_id()
    baseline = Baseline(baseline_data, server_id) if baseline_data is not None else None
    inventory = api.inventory(names)
    currently_visible = {(name, row["Id"]) for name, rows in inventory.items() for row in rows}
    missing = (
        Counter(row["status"] for key, row in baseline.records.items()
                if key[0] in names and key not in currently_visible)
        if baseline is not None else Counter()
    )
    state = directory / "written.json"
    local = read_json(state) if state.exists() else {}
    if local and local.get("server_id") != server_id:
        raise Stop("既往写入状态属于另一台 Emby")
    written = local.get("records", {})
    pending = directory / "write_pending.json"
    breaker = directory / "breaker.json"
    stats = Counter(dict.fromkeys(
        ("scanned", "covered", "drift", "proposed", "same", "manual", "excluded", "written", "breaker"), 0))
    report = {"at": utcnow(), "dry_run": dry_run, "stats": stats, "review": [],
              "changes": [], "libraries": {}, "baseline_missing": dict(missing)}
    candidates = []
    for name, rows in inventory.items():
        report["libraries"][name] = len(rows)
        copies = defaultdict(list)
        for row in rows:
            tmdb_id = provider(row, "tmdb")
            if tmdb_id:
                copies[(row["Type"], tmdb_id)].append(row)
        for row in rows:
            stats["scanned"] += 1
            match = None
            seasons = []
            label = {"library": name, "id": row["Id"], "name": row["Name"] if api.safe(row["Name"]) else ""}
            historical = baseline.classify(name, row) if baseline is not None else None
            previous = written.get(row["Id"])
            if historical:
                kind, reason = historical
            elif previous:
                if previous["library"] != name or previous["identity"] != identity(row):
                    kind, reason = "manual", "已处理条目身份变化"
                else:
                    kind = "covered"
                    reason = "已覆盖" if same_score(previous["score"], row.get("CommunityRating")) else "存量评分漂移，仅报告"
            else:
                tmdb_id = provider(row, "tmdb")
                group = copies[(row["Type"], tmdb_id)] if tmdb_id else []
                runtimes = [r.get("RunTimeTicks") or 0 for r in group]
                if len(group) > 1 and (row["Type"] != "Movie" or len({r.get("Path") for r in group}) != len(group)
                                       or not all(runtimes) or max(runtimes) - min(runtimes) > 60 * 10_000_000):
                    kind, reason = "manual", "同标识多版本的路径或时长不一致"
                else:
                    episodes = ()
                    if row["Type"] == "Series":
                        key = ("tv", tmdb_id, 1)
                        if allow_split_cour_first and catalog.ranges.get(key) and not catalog.forward.get(key):
                            structure = api.structure(row["Id"], full=True)
                            seasons = [s for s in structure if s["Type"] == "Season"]
                            first = first_season(seasons)
                            if first:
                                rows_in_first = [e for e in structure if e["Type"] == "Episode"
                                                 and e.get("ParentIndexNumber") == 1]
                                if all(e.get("SeasonId") == first["Id"] and type(e.get("IndexNumber")) is int
                                       and e.get("IndexNumberEnd") in {None, e["IndexNumber"]}
                                       for e in rows_in_first):
                                    episodes = [e["IndexNumber"] for e in rows_in_first]
                        else:
                            seasons = api.structure(row["Id"])
                    match, reason = catalog.match(row, seasons, score_lookup, episodes=episodes,
                                                  allow_split_cour_first=allow_split_cour_first,
                                                  allow_multi_season_whole=allow_multi_season_whole)
                    kind = ("same" if same_score(row.get("CommunityRating"), match[1]) else "proposed") if match else "manual"
            stats[kind] += 1
            if kind in {"manual", "excluded"}:
                report["review"].append({**label, "reason": reason})
            if kind == "covered" and reason != "已覆盖":
                stats["drift"] += 1
                report["review"].append({**label, "reason": reason})
            if kind == "proposed":
                change = {**label, "subject": match[0], "from": row.get("CommunityRating"), "to": match[1], "result": "待写"}
                report["changes"].append(change)
                candidates.append((name, row, match[1], change, seasons))
    if pending.exists() or breaker.exists():
        stats["breaker"] = 1
        report["stop"] = "存在上次熔断或未完成写入，须先人工对账"
    elif not dry_run:
        for name, row, score, change, seasons in candidates[:limit]:
            try:
                if not checked_write(api, row, score, directory, allow_overview, seasons):
                    stats["same"] += 1
                    change["result"] = "实时已同分"
                    continue
                written[row["Id"]] = {"library": name, "identity": identity(row), "score": score}
                atomic_json(state, {"server_id": server_id, "records": written})
                pending.unlink()
                stats["written"] += 1
                change["result"] = "已写入并验证"
            except Exception as exc:
                stats["breaker"] = 1
                reason = str(exc) if isinstance(exc, Stop) else "写入或回验发生异常，待人工对账"
                change["result"] = reason
                report["stop"] = reason
                atomic_json(breaker, {"at": utcnow(), "item_id": row["Id"], "reason": reason})
                break
    report["http"] = dict(api.calls)
    return report
