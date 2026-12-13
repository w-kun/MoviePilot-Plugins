"""MoviePilot V3 adapter for the read-only VCB Radar."""
from datetime import timedelta
from threading import Lock

from . import core
from .emby import EmbyError, host_emby

try:
    from app.log import logger
    from app.schemas.types import MessageType
    from app.sdk.plugin import _PluginBase
except ModuleNotFoundError as error:
    if error.name != "app":
        raise
    from logging import getLogger

    _PluginBase = object
    MessageType = None
    logger = getLogger(__name__)


DEFAULTS = {
    "enabled": False, "cron": "0 9 * * *", "rss_url": core.DEFAULT_RSS_URL,
    "emby_server": "emby", "libraries": "アニメ,アニメ映画", "vcb_keyword": "vcb",
    "notify": False, "run_once": False, "send_test_notify": False,
}
RUN_LOCK = Lock()
DATA_ERRORS = (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError)


def host_proxies():
    try:
        from app.sdk.config import settings
    except ModuleNotFoundError as error:
        if error.name not in ("app", "app.sdk", "app.sdk.config"):
            raise
        return None
    proxies = getattr(settings, "PROXY", None)
    return proxies if isinstance(proxies, dict) and proxies else None


def node(component, children=(), text=None, **props):
    result = {"component": component}
    if children:
        result["content"] = list(children)
    if text is not None:
        result["text"] = text
    if props:
        result["props"] = props
    return result


def table(title, columns, rows):
    return node("VCard", [node("VCardTitle", text=title),
                          node("VDataTable", headers=[{"title": label, "key": key} for key, label in columns],
                               items=rows, itemsPerPage=10, density="compact")], **{"class": "my-3"})


class VcbRadar(_PluginBase):
    plugin_name = "VCB 洗版只读雷达"
    plugin_desc = "读取 Emby 实时媒体库，匹配 VCB-Studio 新发布并去重通知。"
    plugin_icon = "icons/vcb-radar.svg"
    plugin_version = "2.0.0"
    plugin_author = "w-kun"
    author_url = "https://github.com/w-kun"
    plugin_config_prefix = "vcbradar_"
    plugin_order = 41
    auth_level = 1

    _config = DEFAULTS
    _once = False
    _issue = None
    _cron_issue = None
    _test_issue = None
    _scan = None

    def init_plugin(self, config=None):
        config = config or {}
        previous = self._config
        self._config = {key: config.get(key, default) for key, default in DEFAULTS.items()}
        for key in ("cron", "rss_url", "emby_server", "libraries", "vcb_keyword"):
            value = self._config[key]
            self._config[key] = value.strip() if isinstance(value, str) else DEFAULTS[key]
            if key != "libraries" and not self._config[key]:
                self._config[key] = DEFAULTS[key]
        if any(previous[key] != self._config[key] for key in ("rss_url", "emby_server", "libraries", "vcb_keyword")):
            self._scan = None
        self._issue = None
        self._cron_issue = None
        self._test_issue = None
        self._once = self.get_state() and self._config["run_once"] is True
        send_test = self._config["send_test_notify"] is True
        self._config["run_once"] = False
        self._config["send_test_notify"] = False
        if config and config != self._config:
            self.update_config(self._config.copy())
        if send_test:
            try:
                self.post_message(mtype=MessageType.Plugin, title=self.plugin_name,
                                  text="v2.0.0 通知链路测试。Emby 实时巡检结果可在插件看板查看。")
            except Exception:
                self._test_issue = "测试通知提交结果未知，请检查 MoviePilot 通知日志。"

    def get_state(self):
        return self._config["enabled"] is True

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
            trigger = CronTrigger.from_crontab(self._config["cron"], timezone=settings.TZ)
            services.append({"id": "vcbradar_daily", "name": "VCB 雷达巡检",
                             "trigger": trigger, "func": self.execute, "kwargs": {}})
            self._cron_issue = None
        except (ValueError, TypeError, AttributeError):
            self._cron_issue = "Cron 无效，请检查设置。"
        if self._once:
            self._once = False
            trigger = DateTrigger(run_date=core.utcnow() + timedelta(seconds=3))
            services.append({"id": "vcbradar_once", "name": "VCB 雷达立即刷新",
                             "trigger": trigger, "func": self.execute, "kwargs": {}})
        return services

    def get_form(self):
        specs = (
            ("VSwitch", "enabled", "启用插件"),
            ("VTextField", "cron", "Cron（MoviePilot 时区）"),
            ("VTextField", "rss_url", "公开 VCB RSS 地址（HTTPS）"),
            ("VTextField", "emby_server", "MoviePilot Emby 服务器名称"),
            ("VTextField", "libraries", "监控媒体库（逗号分隔，留空自动选库）"),
            ("VTextField", "vcb_keyword", "已洗版文件路径关键字"),
            ("VSwitch", "notify", "启用去重通知"),
            ("VSwitch", "run_once", "保存后立即巡检一次"),
            ("VSwitch", "send_test_notify", "保存后发送一次测试通知"),
        )
        cols = [node("VCol", [node(kind, model=key, label=label)], cols=12, md=6)
                for kind, key, label in specs]
        return [node("VForm", [node("VRow", cols)])], DEFAULTS.copy()

    def get_page(self):
        scan = self._scan
        page = [node("VAlert", text=issue, type="warning")
                for issue in (self._cron_issue, self._issue, self._test_issue) if issue]
        if not self.get_state():
            page.append(node("VAlert", text="巡检已关闭", type="info"))
        if scan is None:
            page.append(node("VAlert", text="尚未巡检", type="info"))
        else:
            page.append(node("VAlert", text=f"上次巡检 {scan['at']} · {scan['status']}",
                             type="warning" if scan["failed"] else "success"))
        metrics = (
            ("Emby 在库作品", scan["works"] if scan else None, "部"),
            ("RSS 上次拉取", scan["rss_count"] if scan else None, "条"),
            ("本次待洗命中", len(scan["hits"]) if scan and not scan["failed"] else None, "条"),
        )
        page.append(node("VRow", [
            node("VCol", [node("VCard", [node("VCardSubtitle", text=label),
                                       node("VCardTitle", text=f"{value} {unit}" if value is not None else "—")])],
                 cols=12, md=4)
            for label, value, unit in metrics
        ]))
        columns = (("title", "发布标题"), ("published", "发布时间"), ("link", "发布链接"))
        for title, fields, records in (
            ("最新 VCB 动态", columns, scan["items"] if scan else []),
            ("本次待洗命中", (("work", "在库作品"), *columns), scan["hits"] if scan else []),
        ):
            page.append(table(title, fields, [{key: row[key] for key, _ in fields} for row in records]))
        try:
            recent = core.load_ledger(self.get_data_path() / "notified.json")["recent"]
        except DATA_ERRORS:
            recent = []
            page.append(node("VAlert", text="通知账本无法读取，巡检将暂停发送。", type="warning"))
        states = {"submitted": "已提交宿主", "uncertain": "提交结果未知", "reserved": "已登记，交付未确认"}
        page.append(table("近期去重通知", (("at", "时间"), ("state", "状态"), ("text", "摘要")),
                          [{**record, "state": states[record["state"]]} for record in recent]))
        return page

    def execute(self):
        if not self.get_state() or not RUN_LOCK.acquire(blocking=False):
            return
        try:
            self._execute(self._config.copy())
        finally:
            RUN_LOCK.release()

    def _execute(self, config):
        self._issue = None
        previous = self._scan or {}
        scan = {"at": core.utcnow().isoformat(), "works": None, "items": previous.get("items", []),
                "rss_count": previous.get("rss_count"), "hits": [], "status": "", "failed": True}
        try:
            items = core.fetch_rss(config["rss_url"], proxies=host_proxies())
        except (OSError, ValueError, core.ET.ParseError, core.HTTPException) as error:
            scan["status"] = f"RSS 拉取失败 · {core.rss_error(error)}"
            self._scan = scan
            return
        scan.update(items=items, rss_count=len(items))

        path = self.get_data_path() / "notified.json"
        try:
            ledger = core.load_ledger(path)
        except DATA_ERRORS:
            ledger = None
            self._issue = "通知账本无法读取，本次巡检暂停发送。"

        prior_seen = ledger['seen'] if ledger is not None else []
        pending = core.pending_releases(items, ledger) if ledger is not None else items
        try:
            works = host_emby(config["emby_server"]).inventory(config["libraries"])
            hits = core.match_rss(works, pending, config["vcb_keyword"])
        except EmbyError as error:
            scan["status"] = f"RSS 成功 · {error}"
            self._scan = scan
            return
        except (*DATA_ERRORS, core.HTTPException):
            scan["status"] = "RSS 成功 · Emby 读取或数据解析失败"
            self._scan = scan
            return

        scan.update(works=len(works), hits=hits, status="RSS 成功 · Emby 扫描完成", failed=False)
        self._scan = scan
        logger.info(f"VcbRadar scan complete: works={len(works)} rss={len(items)} hits={len(hits)}")
        if not config["notify"] or ledger is None:
            return
        try:
            if hits:
                self._notify_hits(path, ledger, hits, scan["at"])
            elif prior_seen != ledger["seen"]:
                core.write_json(path, ledger)
        except DATA_ERRORS:
            self._issue = "通知账本写入失败，请检查插件数据目录。"

    def _notify_hits(self, path, ledger, hits, at):
        def dispatch(batch, lines):
            seen = set(ledger["seen"])
            for hit in batch:
                seen.update(hit["identities"])
            ledger["seen"] = sorted(seen)
            record = {"at": at, "state": "reserved", "text": "\\n\\n".join([heading, *lines])}
            ledger["recent"] = [record, *ledger["recent"][:19]]
            core.write_json(path, ledger)
            try:
                self.post_message(mtype=MessageType.Plugin, title=self.plugin_name, text=record["text"])
            except Exception:
                record["state"] = "uncertain"
                self._issue = "上次通知提交结果未知，去重记录已保留。"
            else:
                record["state"] = "submitted"
            core.write_json(path, ledger)

        heading = f"VCB 新发布命中 {len(hits)} 条"
        batch, lines, length = [], [], len(heading)
        for hit in hits:
            line = f"{hit['work']} · {hit['title']}" + (f"\\n{hit['link']}" if hit["link"] else "")
            if batch and length + len(line) + 2 > 1800:
                dispatch(batch, lines)
                batch, lines, length = [], [], len(heading)
            batch.append(hit)
            lines.append(line)
            length += len(line) + 2
        if batch:
            dispatch(batch, lines)
