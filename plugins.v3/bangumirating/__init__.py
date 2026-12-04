"""MoviePilot V3 host adapter for the Bangumi community-rating workflow."""
from datetime import datetime, timedelta, timezone
from threading import Lock

from .core import Emby, Stop, read_json, run, utcnow
from .sources import Sources

try:
    from app.sdk.plugin import _PluginBase
except ModuleNotFoundError as exc:
    if exc.name != "app":
        raise
    _PluginBase = object

DEFAULTS = {
    "enabled": False, "dry_run": True, "cron": "0 4 * * *",
    "libraries": "", "server": "",
    "allow_overview": True, "max_writes": 5, "run_once": False,
    "allow_split_cour_first": False, "allow_multi_season_whole": False,
}
RUN_LOCK = Lock()
STAT_NAMES = {
    "scanned": "扫描", "covered": "已覆盖", "drift": "存量漂移", "proposed": "拟更新",
    "same": "已同分", "manual": "待复核", "excluded": "已排除", "written": "写入成功",
    "breaker": "熔断",
}


def host_emby(name, *, allow_write):
    """Resolve an enabled Emby server config from MoviePilot.

    Matching order:
    1. Blank name -> auto-select when exactly one Emby server is enabled.
    2. Non-blank name -> exact match first, then case-insensitive match.
    """
    from app.application.mediaserver import get_mediaserver_configs

    emby_servers = [
        s for s in get_mediaserver_configs()
        if s.enabled and getattr(s.type, "value", s.type) == "emby"
    ]
    target = (name or "").strip()
    if not target:
        if len(emby_servers) == 1:
            selected = emby_servers[0]
        elif not emby_servers:
            raise Stop("未找到已启用的 Emby 服务器配置")
        else:
            raise Stop("检测到多个已启用的 Emby 服务器，请在插件设置中明确填写 Emby 配置名称")
    else:
        exact = [s for s in emby_servers if s.name == target]
        if len(exact) == 1:
            selected = exact[0]
        elif len(exact) > 1:
            raise Stop("存在多个同名且已启用的 Emby 配置，无法唯一确定")
        else:
            folded = [s for s in emby_servers if (s.name or "").casefold() == target.casefold()]
            if len(folded) != 1:
                raise Stop("未找到唯一匹配且已启用的 Emby 配置")
            selected = folded[0]
    cfg = selected.config or {}
    return Emby(cfg.get("host") or "", cfg.get("apikey") or "", allow_write=allow_write)


def text_line(text):
    return {"component": "div", "props": {"class": "my-2"}, "text": str(text)}


class BangumiRating(_PluginBase):
    plugin_name = "Bangumi 社区评分"
    plugin_desc = "为 Emby 动漫及动画电影库按严格证据核对并同步 Bangumi 社区评分，默认只读干跑。"
    plugin_icon = "https://raw.githubusercontent.com/w-kun/MoviePilot-Plugins/main/icons/bangumi.svg"
    plugin_version = "1.1.0"
    plugin_author = "w-kun"
    author_url = "https://github.com/w-kun"
    plugin_config_prefix = "bangumirating_"
    plugin_order = 40
    auth_level = 1

    def init_plugin(self, config=None):
        self._config = {**DEFAULTS, **{k: v for k, v in (config or {}).items() if k in DEFAULTS}}
        self._once = self._config["run_once"] is True and self._config["enabled"] is True
        if self._config["run_once"] is True:
            self._config["run_once"] = False
            self.update_config(self._config)

    def get_state(self):
        return getattr(self, "_config", DEFAULTS)["enabled"] is True

    @staticmethod
    def get_command():
        return []

    def get_api(self):
        return []

    def stop_service(self):
        self._once = False

    def get_service(self):
        if not self.get_state():
            return []
        from apscheduler.triggers.cron import CronTrigger
        from apscheduler.triggers.date import DateTrigger
        from app.sdk.config import settings

        services = []
        try:
            cron = CronTrigger.from_crontab(self._config["cron"], timezone=settings.TZ)
            services.append({"id": "bangumirating_daily", "name": "Bangumi 社区评分定时核对",
                             "trigger": cron, "func": self.execute, "kwargs": {}})
        except (ValueError, TypeError, AttributeError):
            self.save_data("last_run", {"at": utcnow(), "dry_run": True, "stop": "Cron 格式无效"})
        if self._once:
            self._once = False
            now = datetime.now(timezone.utc)
            services.append({"id": "bangumirating_once", "name": "Bangumi 社区评分立即核对",
                             "trigger": DateTrigger(run_date=now + timedelta(seconds=3)),
                             "func": self.execute, "kwargs": {}})
        return services

    def get_form(self):
        specs = [
            ("VSwitch", "enabled", "启用插件", None),
            ("VSwitch", "dry_run", "干跑（只读预览，不写入 Emby）", None),
            ("VTextField", "cron", "Cron（MoviePilot 时区）", "0 4 * * *"),
            ("VTextField", "libraries", "Emby 动画媒体库白名单（逗号分隔）", "例如：动漫,动画电影（留空将安全停止）"),
            ("VTextField", "server", "MoviePilot Emby 配置名称", "留空自动识别唯一 Emby，多实例请明确填写"),
            ("VSwitch", "allow_overview", "允许简介首尾空白规范化", None),
            ("VSwitch", "allow_split_cour_first", "拆季/合季番剧采用第 1 期正片评分", None),
            ("VSwitch", "allow_multi_season_whole", "跨多季整部单条采用整部评分", None),
            ("VTextField", "max_writes", "单次最大写入条数（1–50）", "5"),
            ("VSwitch", "run_once", "保存后立即运行一次", None),
        ]
        cols = []
        for component, model, label, placeholder in specs:
            props = {"model": model, "label": label}
            if placeholder is not None:
                props["placeholder"] = placeholder
            if model == "allow_split_cour_first":
                props.update(hint="默认关闭。公开映射、集数及首播证据一致时采用第 1 期 TV 正片评分。", persistent_hint=True)
            if model == "allow_multi_season_whole":
                props.update(hint="默认关闭。唯一 TV 正片完整映射到多个在库季时采用整部评分。", persistent_hint=True)
            cols.append({"component": "VCol", "props": {"cols": 12, "md": 6},
                         "content": [{"component": component, "props": props}]})
        return [{"component": "VForm", "content": [{"component": "VRow", "content": cols}]}], DEFAULTS.copy()

    def get_page(self):
        last = self.get_data("last_run") or {}
        if not last:
            return [text_line("暂无运行记录。请填写 Emby 动画库白名单并保持干跑开启，启用后查看本轮预览。")]
        mode = "干跑" if last.get("dry_run", True) else "写入"
        rows = [text_line(f"{last.get('at', '')} · {mode}")]
        rows.append(text_line(" · ".join(f"{label} {last.get('stats', {}).get(key, 0)}"
                                           for key, label in STAT_NAMES.items())))
        if last.get("baseline_missing"):
            rows.append(text_line(f"本轮未见基线条目 {sum(last['baseline_missing'].values())} 条"))
        if last.get("stop"):
            rows.append(text_line(last["stop"]))
        rows.append(text_line("近期评分变更 / 本轮预览"))
        for row in (last.get("changes", []) + (self.get_data("recent") or []))[:40]:
            rows.append(text_line(f"{row['name']} [{row['id']}] {row['from']} → {row['to']} · {row['result']}"))
        rows.append(text_line("待人工复核或历史排除（前 100 条）"))
        for row in last.get("review", [])[:100]:
            rows.append(text_line(f"{row['library']} · {row['name']} [{row['id']}] · {row['reason']}"))
        return rows

    def execute(self):
        if not self.get_state() or not RUN_LOCK.acquire(blocking=False):
            return
        dry = self._config["dry_run"] is not False
        try:
            raw_libraries = self._config.get("libraries") or ""
            names = [v.strip() for v in str(raw_libraries).replace("，", ",").split(",") if v.strip()]
            if not names:
                raise Stop("请先在插件设置中填写需要扫描的 Emby 动画媒体库名称（例如：动漫,动画电影），留空不会扫描任何库")
            try:
                limit = int(self._config["max_writes"])
            except (TypeError, ValueError):
                raise Stop("单次最大写入条数必须为 1–50 的整数") from None
            directory = self.get_data_path()
            path = directory / "baseline.json"
            baseline = read_json(path) if path.is_file() else None
            api = host_emby(self._config.get("server") or "", allow_write=not dry)
            sources = Sources(directory / "sources")
            catalog = sources.catalog()
            fallback = any(entry["fallback"] for entry in sources.metadata.values())
            result = run(api, directory, names, baseline, catalog, dry_run=dry or fallback,
                         limit=limit, allow_overview=self._config["allow_overview"] is True,
                         score_lookup=sources.score,
                         allow_split_cour_first=self._config["allow_split_cour_first"] is True,
                         allow_multi_season_whole=self._config["allow_multi_season_whole"] is True)
            result["sources"] = sources.metadata
            if fallback and not dry and not result.get("stop"):
                result["stop"] = "公共数据刷新失败，本轮只读使用旧缓存"
            changes = [r for r in result["changes"] if r["result"] == "已写入并验证"]
            if changes:
                self.save_data("recent", (changes + (self.get_data("recent") or []))[:40])
        except Exception as exc:
            reason = str(exc) if isinstance(exc, Stop) else "读取或配置异常；该次运行已停止"
            result = {"at": utcnow(), "dry_run": dry, "stop": reason}
        try:
            self.save_data("last_run", result)
        finally:
            RUN_LOCK.release()
