"""Read-only access to the enabled Emby server configured in MoviePilot."""
import json
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


LIBRARY_TYPES = {"tvshows": "Series,Episode", "movies": "Movie",
                 "mixed": "Series,Movie,Episode", "anime": "Series,Movie,Episode", "": "Series,Movie,Episode"}


class EmbyError(RuntimeError):
    """A safe, actionable error with no request details."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Emby:
    def __init__(self, host, key):
        host = host.rstrip("/")
        if "://" not in host:
            host = "http://" + host
        url = urlsplit(host)
        if (url.scheme not in ("http", "https") or not url.hostname or url.username is not None
                or url.password is not None or url.query or url.fragment or not key):
            raise EmbyError("Emby 地址或认证配置无效")
        self.base = host if url.path.lower().endswith("/emby") else host + "/emby"
        self._key = key
        self._opener = build_opener(ProxyHandler({}), NoRedirect())

    def request(self, route, **params):
        target = self.base + "/" + route
        if params:
            target += "?" + urlencode(params)
        request = Request(target, headers={"X-Emby-Token": self._key}, method="GET")
        with self._opener.open(request, timeout=25) as reply:
            return json.load(reply)

    def rows(self, root, item_types):
        rows = {}
        while True:
            page = self.request("Items", Recursive="true", EnableTotalRecordCount="true", SortBy="Id",
                                Limit=400, StartIndex=len(rows), ParentId=root,
                                IncludeItemTypes=item_types, Fields="Path,OriginalTitle,MediaSources")
            batch, total = page["Items"], page["TotalRecordCount"]
            if len({row["Id"] for row in batch} - rows.keys()) != len(batch):
                raise EmbyError("Emby 返回了重复分页条目")
            rows.update((row["Id"], row) for row in batch)
            if len(rows) == total:
                return rows.values()
            if not batch or len(rows) > total:
                raise EmbyError("Emby 分页结果不一致")

    def inventory(self, library_names):
        folders = self.request("Library/VirtualFolders")
        names = dict.fromkeys(name.strip() for name in library_names.split(",") if name.strip())
        if names:
            selected = []
            for name in names:
                matches = [folder for folder in folders if folder.get("Name") == name and folder.get("ItemId")]
                if len(matches) != 1:
                    raise EmbyError("Emby 媒体库未能唯一定位，请核对库名")
                selected.append(matches[0])
        else:
            selected = [folder for folder in folders if folder.get("ItemId")
                        and str(folder.get("CollectionType") or "").casefold() in LIBRARY_TYPES]
        if not selected:
            raise EmbyError("找不到可扫描的 Emby 媒体库")

        works, episodes = {}, {}
        for folder in selected:
            item_types = LIBRARY_TYPES.get(str(folder.get("CollectionType") or "").casefold(),
                                          "Series,Movie,Episode")
            for row in self.rows(folder["ItemId"], item_types):
                if row["Type"] in ("Series", "Movie"):
                    works[row["Id"]] = row
                elif row["Type"] == "Episode" and row.get("SeriesId"):
                    episodes[row["Id"]] = row
        for row in episodes.values():
            if row["SeriesId"] in works:
                works[row["SeriesId"]].setdefault("Episodes", []).append(row)
        return list(works.values())


def host_emby(name):
    from app.application.mediaserver import get_mediaserver_configs

    servers = [server for server in get_mediaserver_configs()
               if server.enabled and getattr(server.type, "value", server.type) == "emby"]
    selected = [server for server in servers if server.name == name]
    if not selected:
        selected = [server for server in servers if (server.name or "").casefold() == name.casefold()]
    if len(selected) != 1:
        raise EmbyError("未找到唯一匹配且已启用的 Emby 服务器，请核对配置名称")
    config = selected[0].config or {}
    return Emby(config.get("host") or "", config.get("apikey") or "")
