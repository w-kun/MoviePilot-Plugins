"""Local contracts for live Emby matching and the MoviePilot V3 adapter."""
import importlib
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT / "plugins.v3")]

core = importlib.import_module("vcbradar.core")
NOW = datetime(2026, 12, 4, 10, tzinfo=timezone.utc)
STAMP = (NOW - timedelta(days=1)).isoformat()


class MessageType(Enum):
    Plugin = "插件"


emby = importlib.import_module("vcbradar.emby")


def release(title="The Main Anime / 目标动画 10-bit 1080p HEVC BDRip", n=1, guid="guid"):
    return {"title": title, "link": f"https://vcb-s.com/archives/{n}", "guid": guid, "published": STAMP}


def episode(season=1, path="/media/episode.mkv", **kwargs):
    return {"Path": path, "ParentIndexNumber": season, **kwargs}


def series(*episodes, **kwargs):
    return {"Id": "show", "Type": "Series", "Name": "目标动画", "OriginalTitle": "The Main Anime",
            "Episodes": list(episodes), **kwargs}


class HostBase:
    def get_data_path(self):
        return self.folder

    def update_config(self, config):
        self.saved = config

    def post_message(self, **kwargs):
        self.sent.append(kwargs)


class RadarTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        sdk = ModuleType("app.sdk.plugin")
        sdk._PluginBase = HostBase
        schemas = ModuleType("app.schemas.types")
        schemas.MessageType = MessageType
        modules = {"app": ModuleType("app"), "app.sdk": ModuleType("app.sdk"), "app.sdk.plugin": sdk,
                   "app.schemas": ModuleType("app.schemas"), "app.schemas.types": schemas}
        modules["app.log"] = ModuleType("app.log")
        modules["app.log"].logger = Mock()
        with patch.dict(sys.modules, modules):
            adapter = importlib.reload(importlib.import_module("vcbradar"))
        self.plugin = adapter.VcbRadar()
        self.plugin.folder = self.folder
        self.plugin.sent = []
        self.plugin.init_plugin({"enabled": True, "notify": True})
        freeze = patch.object(core, "utcnow", return_value=NOW)
        self.clock = freeze.start()
        self.addCleanup(freeze.stop)

    def page(self):
        return json.dumps(self.plugin.get_page(), ensure_ascii=False)

    def scan(self, items=None, works=None):
        if items is None:
            items = [release()]
        if works is None:
            works = [series(episode())]
        with patch.object(core, "fetch_rss", return_value=items), patch("vcbradar.host_emby") as client:
            client.return_value.inventory.return_value = works
            self.plugin.execute()
            client.assert_called_once_with("emby")
            client.return_value.inventory.assert_called_once_with("アニメ,アニメ映画")

    def test_v3_manifest_form_and_service_contract(self):
        manifest = core.read_json(ROOT / "package.v3.json")
        self.assertIn("VcbRadar", manifest)
        self.assertEqual(manifest["VcbRadar"]["system_version"], ">=3.2.15")
        self.assertEqual(manifest["VcbRadar"]["version"], self.plugin.plugin_version)
        self.assertEqual(self.plugin.plugin_version, "2.0.0")
        self.assertEqual(next(iter(manifest["VcbRadar"]["history"])), "v2.0.0")
        icon = manifest["VcbRadar"]["icon"]
        icon_rel = icon.split("/main/", 1)[1] if icon.startswith("https://") else icon
        self.assertTrue((ROOT / icon_rel).is_file())
        form, defaults = self.plugin.get_form()
        self.assertEqual(defaults["cron"], "0 9 * * *")
        self.assertEqual(defaults["emby_server"], "emby")
        self.assertEqual(defaults["libraries"], "アニメ,アニメ映画")
        self.assertFalse(defaults["notify"])
        self.assertFalse(defaults["send_test_notify"])
        self.assertEqual(defaults["rss_url"], "https://vcb-s.com/feed")
        self.assertEqual({column["content"][0]["props"]["model"] for column in form[0]["content"][0]["content"]},
                         set(defaults))
        self.assertEqual(self.plugin.get_command(), [])
        self.assertEqual(self.plugin.get_api(), [])
        modules = {name: ModuleType(name) for name in ("app.sdk.config", "apscheduler.triggers.cron",
                                                       "apscheduler.triggers.date")}
        modules["app.sdk.config"].settings = SimpleNamespace(TZ="Asia/Tokyo")
        cron = modules["apscheduler.triggers.cron"].CronTrigger = Mock()
        date = modules["apscheduler.triggers.date"].DateTrigger = Mock()
        self.plugin.init_plugin({"enabled": True, "run_once": True})
        with patch.dict(sys.modules, modules):
            self.assertEqual([job["id"] for job in self.plugin.get_service()], ["vcbradar_daily", "vcbradar_once"])
            self.assertEqual([job["id"] for job in self.plugin.get_service()], ["vcbradar_daily"])
            cron.from_crontab.assert_called_with("0 9 * * *", timezone="Asia/Tokyo")
            date.assert_called_once_with(run_date=NOW + timedelta(seconds=3))
            self.assertFalse(self.plugin.saved["run_once"])
            cron.from_crontab.side_effect = ValueError
            self.assertEqual(self.plugin.get_service(), [])
            self.assertIn("Cron 无效", self.page())
            self.plugin.init_plugin({"enabled": False})
            self.assertEqual(self.plugin.get_service(), [])

    def test_rss_retries_transient_errors_once_and_uses_host_proxy(self):
        proxy = {"https": "http://proxy.example.com:8080"}
        opener = Mock()
        response = Mock()
        context = unittest.mock.MagicMock()
        context.__enter__.return_value = response
        response.read.return_value = b"<rss><channel/></rss>"
        with patch.object(core, "ProxyHandler") as handler, patch.object(core, "public_feed_url") as validate, \
                patch.object(core, "build_opener", return_value=opener):
            opener.open.side_effect = [URLError(TimeoutError()), context]
            self.assertEqual(core.fetch_rss(core.DEFAULT_RSS_URL, proxies=proxy), [])
            handler.assert_called_once_with(proxy)
            self.assertEqual(validate.call_count, 2)
            self.assertEqual([call.kwargs["timeout"] for call in opener.open.call_args_list], [20, 20])
            opener.open.reset_mock()
            opener.open.side_effect = ConnectionResetError
            with self.assertRaises(ConnectionResetError):
                core.fetch_rss(core.DEFAULT_RSS_URL)
            self.assertEqual(opener.open.call_count, 2)
            handler.assert_called_with({})

    def test_rss_does_not_retry_http_xml_or_security_failures(self):
        opener = Mock()
        response = unittest.mock.MagicMock()
        response.__enter__.return_value.read.return_value = b"malformed"
        error = HTTPError(core.DEFAULT_RSS_URL, 503, "Unavailable", None, None)
        with patch.object(core, "build_opener", return_value=opener), patch.object(core, "public_feed_url") as validate:
            opener.open.side_effect = error
            with self.assertRaises(HTTPError):
                core.fetch_rss(core.DEFAULT_RSS_URL)
            opener.open.assert_called_once()
            opener.open.reset_mock()
            opener.open.side_effect = None
            opener.open.return_value = response
            with self.assertRaises(core.ET.ParseError):
                core.fetch_rss(core.DEFAULT_RSS_URL)
            opener.open.assert_called_once()
            opener.open.reset_mock()
            validate.side_effect = ValueError("unsafe")
            with self.assertRaises(ValueError):
                core.fetch_rss(core.DEFAULT_RSS_URL)
            opener.open.assert_not_called()

    def test_execute_uses_host_proxy_for_rss_then_scans_emby_and_matches(self):
        config = ModuleType("app.sdk.config")
        proxy = {"https": "http://proxy.example.com:8080"}
        config.settings = SimpleNamespace(PROXY=proxy)
        with patch.dict(sys.modules, {config.__name__: config}), patch.object(core, "fetch_rss") as rss, \
                patch("vcbradar.host_emby") as client:
            rss.return_value = [release()]
            client.return_value.inventory.return_value = [series(episode())]
            self.plugin.execute()
            rss.assert_called_once_with(core.DEFAULT_RSS_URL, proxies=proxy)
            client.assert_called_once_with("emby")
            client.return_value.inventory.assert_called_once_with("アニメ,アニメ映画")
        self.assertEqual(len(self.plugin.sent), 1)
        self.assertEqual(self.plugin._scan["works"], 1)
        self.assertEqual(self.plugin._scan["rss_count"], 1)
        self.assertEqual(len(self.plugin._scan["hits"]), 1)

    def test_rss_parsing_and_index_filter(self):
        xml = """<rss><channel>
        <item><title>Project list / 作品项目列表</title><link>https://vcb-s.com/archives/1</link></item>
        <item><title>作品項目列表</title><link>https://vcb-s.com/archives/2</link></item>
        <item><title>The Main Anime / 目标动画 10-bit 1080p BDRip [S2]</title>
        <link>https://www.vcb-s.com/archives/17/?utm_source=rss</link>
        <guid>https://vcb-s.com/?p=17</guid>
        <pubDate>Fri, 04 Dec 2026 09:00:00 +0000</pubDate></item>
        </channel></rss>"""
        items = core.parse_rss(xml.encode())
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["link"], "https://vcb-s.com/archives/17")
        self.assertEqual(items[0]["published"], "2026-12-04T09:00:00+00:00")
        with self.assertRaises(ValueError):
            core.parse_rss(b'<!DOCTYPE rss [<!ENTITY x "unsafe">]><rss/>')
        with self.assertRaises(ValueError):
            core.public_feed_url("https://example.com/feed?token=hidden")
        with patch.object(core.socket, "getaddrinfo", return_value=[(0, 0, 0, "", ("127.0.0.1", 443))]):
            with self.assertRaises(ValueError):
                core.public_feed_url("https://example.com/feed")

    def test_bilingual_name_original_title_and_short_words(self):
        work = series(episode())
        for title in ("目标动画 1080p BDRip", "Ｔｈｅ Main Anime / 其他别名 1080p BDRip"):
            self.assertEqual(len(core.match_rss([work], [release(title)], "vcb")), 1)
        work["OriginalTitle"] = "SP"
        for title in ("SP", "目标动画续集", "目标动画 [S3]"):
            self.assertEqual(core.match_rss([work], [release(title)], "vcb"), [])
        self.assertEqual(core.match_rss([work, {**work, "Id": "other"}], [release()], "vcb"), [])

    def test_keyword_media_sources_and_missing_path(self):
        for row in (episode(path="/media/vCb/episode.mkv"),
                    episode(MediaSources=[{"Path": "/media/episode - VCB-Studio.mkv"}]),
                    episode(path="")):
            self.assertEqual(core.match_rss([series(row)], [release()], "vcb"), [])
        self.assertEqual(core.match_rss([series(episode(path="/media/KNOWN.mkv"))], [release()], "known"), [])

    def test_season_only_checks_matching_episodes(self):
        work = series(episode(1, "/media/S01E01-VCB.mkv"), episode(2), Path="/series/VCB")
        for title in ("The Main Anime / 目标动画 1080p BDRip [S2]",
                      "The Main Anime Season 2 / 目标动画 第2季 1080p BDRip"):
            self.assertEqual(len(core.match_rss([work], [release(title)], "vcb")), 1)
        for title in ("The Main Anime 1080p BDRip [S1]", "The Main Anime Season 3"):
            self.assertEqual(core.match_rss([work], [release(title)], "vcb"), [])

    def test_movie_and_special_scope(self):
        tv = series(episode(1), episode(0, "/media/special.mkv"))
        movie = {"Id": "film", "Type": "Movie", "Name": "目标动画", "Path": "/media/film.mkv"}
        works = [tv, movie]
        for suffix in ("Movie", "OVA", "OAD", "SP"):
            self.assertEqual(len(core.match_rss(works, [release(f"目标动画 [{suffix}]")], "vcb")), 1)
        self.assertEqual(core.match_rss([movie], [release("目标动画 [SP]")], "vcb"), [])
        self.assertEqual(core.match_rss([tv], [release("目标动画 [Movie]")], "vcb"), [])

    def test_live_read_only_inventory_walk(self):
        client = emby.Emby("https://example.com/emby", "unit-test")
        folders = [{"Name": "アニメ", "ItemId": "tv", "CollectionType": "tvshows"},
                   {"Name": "アニメ映画", "ItemId": "movies", "CollectionType": "movies"},
                   {"Name": "Music", "ItemId": "music", "CollectionType": "music"}]
        show = {"Id": "1", "Type": "Series", "Name": "目标动画"}
        ep = {"Id": "2", "Type": "Episode", "SeriesId": "1", **episode(2)}
        film = {"Id": "3", "Type": "Movie", "Path": "/media/movie.mkv"}
        with patch.object(client, "request", side_effect=[
            folders, {"Items": [show], "TotalRecordCount": 2},
            {"Items": [ep], "TotalRecordCount": 2}, {"Items": [film], "TotalRecordCount": 1},
        ]) as api:
            result = client.inventory("")
        self.assertEqual([row["Id"] for row in result], ["1", "3"])
        self.assertEqual(result[0]["Episodes"], [ep])
        self.assertEqual(api.call_args_list[2].kwargs["StartIndex"], 1)
        self.assertEqual(api.call_args_list[1].kwargs["IncludeItemTypes"], "Series,Episode")
        with patch.object(client, "request", return_value=folders):
            with self.assertRaises(emby.EmbyError):
                client.inventory("Missing")

    def test_host_emby_config_selection_and_get_only_request(self):
        module = ModuleType("app.application.mediaserver")
        module.get_mediaserver_configs = lambda: [
            SimpleNamespace(enabled=True, type="emby", name="Emby",
                            config={"host": "https://example.com/emby", "apikey": "unit-test"}),
            SimpleNamespace(enabled=False, type="emby", name="emby", config={}),
        ]
        with patch.dict(sys.modules, {module.__name__: module}):
            client = emby.host_emby("emby")
            with self.assertRaises(emby.EmbyError):
                emby.host_emby("missing")
        with patch.object(client._opener, "open") as request:
            request.return_value.__enter__.return_value.read.return_value = b"[]"
            self.assertEqual(client.request("Library/VirtualFolders"), [])
        sent = request.call_args.args[0]
        self.assertEqual(sent.get_method(), "GET")
        self.assertNotIn("unit-test", sent.full_url)
        self.assertEqual(sent.get_header("X-emby-token"), "unit-test")

    def test_link_or_guid_dedupes_before_dispatch_and_survives_new_instance(self):
        path = self.folder / "notified.json"

        def assert_reserved(**message):
            self.assertEqual(core.load_ledger(path)["recent"][0]["state"], "reserved")
            self.plugin.sent.append(message)

        with patch.object(self.plugin, "post_message", side_effect=assert_reserved):
            self.scan([release(), release()])
        self.assertIs(self.plugin.sent[0]["mtype"], MessageType.Plugin)
        self.assertIn("目标动画", self.plugin.sent[0]["text"])
        self.assertIn("The Main Anime", self.plugin.sent[0]["text"])
        self.assertIn("https://vcb-s.com/archives/1", self.plugin.sent[0]["text"])
        old = self.plugin
        self.plugin = type(old)()
        self.plugin.folder, self.plugin.sent = self.folder, old.sent
        self.plugin.init_plugin({"enabled": True, "notify": True})
        self.scan([release(guid="alias")])
        self.scan([release(n=2, guid="alias")])
        self.assertEqual(len(self.plugin.sent), 1)
        self.assertIn("近期去重通知", self.page())
        self.assertIn("已提交宿主", self.page())

    def test_v1_ledger_migrates_rss_keys(self):
        core.write_json(self.folder / "notified.json", {"schema_version": 1, "recent": [], "seen": [
            "rss|old-show|https://vcb-s.com/archives/1", "pending|old-show|old-key",
        ]})
        self.scan()
        self.assertEqual(self.plugin.sent, [])
        self.assertEqual(core.load_ledger(self.folder / "notified.json")["seen"],
                         sorted(core.release_identities(release())))

    def test_notify_disabled_and_uncertain_delivery(self):
        self.plugin.init_plugin({"enabled": True, "notify": False})
        self.scan()
        self.assertFalse((self.folder / "notified.json").exists())
        self.assertIn("目标动画", self.page())
        self.plugin.init_plugin({"enabled": True, "notify": True})
        with patch.object(self.plugin, "post_message", side_effect=RuntimeError("private detail")) as send:
            self.scan()
            self.scan()
            send.assert_called_once()
        self.assertIn("提交结果未知", self.page())
        self.assertNotIn("private detail", self.page())

    def test_corrupt_ledger_blocks_dispatch(self):
        (self.folder / "notified.json").write_text("{}", encoding="utf-8")
        self.scan()
        self.assertEqual(self.plugin.sent, [])
        self.assertIn("账本无法读取", self.page())
        self.assertIn("Emby 扫描完成", self.page())

    def test_rss_and_emby_failures_degrade_without_notifications(self):
        self.plugin.init_plugin({"enabled": True, "notify": False})
        self.scan()
        self.plugin.init_plugin({"enabled": True, "notify": True})
        error = HTTPError("https://vcb-s.com/feed", 503, "Unavailable", None, None)
        for failure, notice in ((TimeoutError(), "连接或读取超时"), (error, "HTTP 503")):
            with patch.object(core, "fetch_rss", side_effect=failure), patch("vcbradar.host_emby") as client:
                self.plugin.execute()
                client.assert_not_called()
                self.assertIn(notice, self.page())
                self.assertIn("最新 VCB 动态", self.page())
        with patch.object(core, "fetch_rss", return_value=[release()]), patch("vcbradar.host_emby") as client:
            client.return_value.inventory.side_effect = OSError("secret")
            self.plugin.execute()
        self.assertIn("Emby 读取或数据解析失败", self.page())
        self.assertNotIn("secret", self.page())
        self.assertEqual(self.plugin.sent, [])

    def test_test_notification_resets_without_touching_ledger(self):
        config = {"enabled": True, "notify": True, "send_test_notify": True, "run_once": True}
        self.plugin.init_plugin(config)
        saved = self.plugin.saved
        self.assertFalse(saved["send_test_notify"])
        self.assertFalse(saved["run_once"])
        self.plugin.init_plugin(saved)
        self.assertEqual(len(self.plugin.sent), 1)
        self.assertIs(self.plugin.sent[0]["mtype"], MessageType.Plugin)
        self.assertIn("v2.0.0 通知链路测试", self.plugin.sent[0]["text"])
        self.assertFalse((self.folder / "notified.json").exists())


if __name__ == "__main__":
    unittest.main()
