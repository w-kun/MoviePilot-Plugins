"""Anonymous Archive/OpenAni cache and optional public score confirmation."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import shutil
import tempfile
import time
import unicodedata
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from zipfile import ZipFile

from .core import Catalog, Stop, atomic_json, normalize, read_json, utcnow

ARCHIVE = "https://api.github.com/repos/bangumi/Archive/releases/tags/archive"
MAPPING = "https://api.github.com/repos/open-ani/bangumi-tmdb/releases/latest"
USER_AGENT = "MoviePilot-BangumiRating/1.0 (+https://github.com/w-kun/MoviePilot-Plugins)"


def request(url):
    if urlsplit(url).hostname not in {"api.github.com", "github.com", "api.bgm.tv"}:
        raise Stop("公共数据下载地址不符合预期")
    return urlopen(Request(url, headers={"User-Agent": USER_AGENT}), timeout=45)


def fetch_json(url):
    with request(url) as reply:
        return json.load(reply)


def archive_subject(row):
    info = unicodedata.normalize("NFKC", (row.get("infobox") or "").replace("\r", ""))
    alias = re.search(r"(?m)^\|(?:别名|別名)\s*=\s*(\{[\s\S]*?^\}|[^\n]*)", info)
    aliases = []
    if alias:
        value = alias[1].strip()
        aliases = re.findall(r"\[([^\[\]\n]+)\]", value) if value.startswith("{") else [value]
        aliases = [a.rsplit("|", 1)[-1].strip() for a in aliases]
    duration = re.search(r"(?m)^\|(?:片长|片長|时长|時長|上映时长|上映時間)\s*=\s*([^\n]+)", info)
    minutes = None
    if duration:
        value = duration[1].strip()
        number = re.fullmatch(r"(?:约|約)?\s*(\d{1,3})\s*(?:min(?:utes?)?|分(?:钟|鐘)?)?", value, re.I)
        hours = re.fullmatch(r"(\d)\s*(?:h|小时|時間)\s*(\d{1,2})\s*(?:min|分(?:钟|鐘)?)?", value, re.I)
        if number:
            minutes = int(number[1])
        elif hours:
            minutes = int(hours[1]) * 60 + int(hours[2])
    return {"id": row["id"], "name": row.get("name"), "name_cn": row.get("name_cn"),
            "aliases": [a for a in aliases if 2 < len(a) < 180 and "://" not in a],
            "platform": row.get("platform"), "date": row.get("date"), "minutes": minutes,
            "score": row.get("score"), "votes": sum((row.get("score_details") or {}).values())}


def download_archive(asset, directory):
    with tempfile.TemporaryDirectory(dir=directory) as temp:
        target = Path(temp) / "download.zip"
        with request(asset["browser_download_url"]) as reply, target.open("wb") as output:
            shutil.copyfileobj(reply, output, 1024 * 1024)
        if target.stat().st_size != asset["size"]:
            raise Stop("Bangumi Archive 下载大小不符")
        with ZipFile(target) as archive:
            with archive.open("subject.jsonlines") as subjects:
                rows = {row["id"]: archive_subject(row) for line in subjects
                        if (row := json.loads(line))["type"] == 2}
            with archive.open("subject-relations.jsonlines") as relations:
                for line in relations:
                    row = json.loads(line)
                    source, dest, relation = (row["subject_id"], row["related_subject_id"], row["relation_type"])
                    if source in rows and dest in rows and relation in {2, 3}:
                        rows[source].setdefault("relations", []).append([relation, dest])
    if len(rows) < 1000:
        raise Stop("Bangumi Archive 动画数据量异常")
    return list(rows.values())


class Sources:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.metadata = {}
        self._last_request = 0.0
        self._remaining = 20

    def cached(self, name, discover, fetch, *, refresh):
        path = self.directory / (name + ".json")
        previous = read_json(path) if path.exists() else None
        entry = previous
        attempt = self.directory / (name + "-attempt.json")
        last = read_json(attempt).get("at") if attempt.exists() else None
        due = not last or datetime.now(timezone.utc) - datetime.fromisoformat(last) >= timedelta(days=7)
        failed = (read_json(attempt).get("failed", False) if attempt.exists() else False)
        if refresh and (due or previous is None):
            try:
                version, asset = discover()
                if not previous or previous["version"] != version:
                    content = fetch(asset)
                    entry = {"version": version, "data": content}
                    atomic_json(path, entry)
                failed = False
            except (OSError, ValueError, KeyError, Stop):
                failed = True
            atomic_json(attempt, {"at": utcnow(), "failed": failed})
        if not entry:
            raise Stop("公共数据源未能下载且缺少本地缓存")
        self.metadata[name] = {"version": entry["version"], "fallback": failed}
        return entry["data"]

    @staticmethod
    def archive_release():
        assets = fetch_json(ARCHIVE)["assets"]
        full = [a for a in assets if re.fullmatch(r"dump-\d{4}-\d\d-\d\d\.\d{6}Z\.zip", a["name"])
                and 100_000_000 <= a["size"] <= 1_000_000_000]
        if not full:
            raise Stop("未找到完整 Archive ZIP")
        asset = max(full, key=lambda a: a["name"])
        return asset["name"], asset

    @staticmethod
    def mapping_release():
        release = fetch_json(MAPPING)
        asset, = [a for a in release["assets"] if a["name"] == "subjects.json"]
        return release["tag_name"], asset

    @staticmethod
    def download_mapping(asset):
        data = fetch_json(asset["browser_download_url"])
        if data.get("schemaVersion") != 1 or len(data["subjects"]) < 1000:
            raise Stop("OpenAni subjects.json 数据量或格式异常")
        for row in data["subjects"]:
            if not isinstance(row["bangumiId"], int) or any(
                not {"type", "id"} <= x.keys() for x in row["targets"]
            ):
                raise Stop("OpenAni 条目格式异常")
        return data

    def catalog(self, *, refresh=True):
        subjects = self.cached("archive", self.archive_release, lambda a: download_archive(a, self.directory),
                               refresh=refresh)
        mapping = self.cached("openani", self.mapping_release, self.download_mapping, refresh=refresh)
        return Catalog(subjects, mapping)

    def score(self, subject):
        path = self.directory / "public-scores" / f"{subject['id']}.json"
        cached = read_json(path) if path.exists() else None
        if cached and datetime.now(timezone.utc) - datetime.fromisoformat(cached["at"]) < timedelta(days=1):
            return cached["score"] if cached["name"] == subject["name"] and cached["date"] == subject["date"] else None
        if not self._remaining:
            return None
        self._remaining -= 1
        elapsed = time.monotonic() - self._last_request
        if elapsed < 1:
            time.sleep(1 - elapsed)
        self._last_request = time.monotonic()
        try:
            data = fetch_json(f"https://api.bgm.tv/v0/subjects/{subject['id']}")
            if (data.get("id") != subject["id"] or data.get("type") != 2
                    or normalize(data.get("name")) != normalize(subject["name"]) or data.get("date") != subject["date"]):
                return None
            rating = data.get("rating") or {}
            score = rating.get("score") if rating.get("total", 0) >= 5 else None
            atomic_json(path, {"at": utcnow(), "name": subject["name"], "date": subject["date"], "score": score})
            return score
        except (ValueError, OSError):
            return None
