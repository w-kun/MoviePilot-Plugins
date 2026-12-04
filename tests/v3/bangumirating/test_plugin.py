from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "plugins.v3"))

from bangumirating import BangumiRating, DEFAULTS, host_emby
from bangumirating.core import Baseline, Catalog, Emby, Stop, checked_write, identity, run
from bangumirating.sources import Sources

SERIES, MOVIE = "动漫", "动画电影"
LIBRARY_TYPES = {SERIES: "Series", MOVIE: "Movie"}
TICKS = 600_000_000
FIRST = {"Type": "Season", "IndexNumber": 1, "Id": "at-one", "PremiereDate": "2025-04-05"}
SECOND = {"Type": "Season", "IndexNumber": 2, "Id": "at-two", "ProviderIds": {"Bangumi": "11"}}


def item(item_id="a", movie=False):
    return {"Id": item_id, "Type": "Movie" if movie else "Series", "Name": "Exact anime",
            "OriginalTitle": "Exact anime", "Path": f"/strm/{item_id}.strm", "ProviderIds": {"Tmdb": "12"},
            "PremiereDate": "2025-04-05", "CommunityRating": 6.0,
            "RunTimeTicks": 90 * TICKS, "Overview": " line\n", "People": [{"Id": "p", "Name": "Person"}]}


def catalog(movie=False, extra=(), subjects=()):
    entry = {"type": "movie", "id": 12} if movie else {"type": "tv", "id": 12, "season": 1}
    sub = {"id": 10, "name": "Exact anime", "platform": 3 if movie else 1, "date": "2025-04-05",
           "score": 8.2, "votes": 100, "minutes": 90}
    return Catalog([sub, *subjects], {"subjects": [{"bangumiId": 10, "targets": [entry, *extra]}]})


def baseline(record=None):
    archived = record or item("archived")
    return {"schema": 1, "server_id": "server", "records": [
        {"library": MOVIE if archived["Type"] == "Movie" else SERIES, "status": "covered",
         "identity": identity(archived), "score": 6.0}]}


class FakeEmby:
    def __init__(self, rows, change=None):
        self.items = {r["Id"]: deepcopy(r) for r in rows}
        self.change = change
        self.calls = Counter()
        self.updates = []

    def server_id(self):
        return "server"

    def inventory(self, names):
        return {name: [deepcopy(r) for r in self.items.values()
                       if name not in LIBRARY_TYPES or r["Type"] == LIBRARY_TYPES[name]] for name in names}

    def structure(self, item_id, *, full=False):
        return [FIRST, SECOND]

    def dto(self, item_id):
        return deepcopy(self.items[item_id])

    def safe(self, value):
        return True

    def update(self, item_id, dto):
        self.calls["POST"] += 1
        self.updates.append(deepcopy(dto))
        self.items[item_id] = deepcopy(dto)
        if self.change:
            self.change(self.items[item_id])
        return 204


class MatchTest(TestCase):
    def test_split_cour_requires_opt_in_and_complete_episode_evidence(self):
        first = {"id": 10, "name": "Exact anime", "platform": 1, "date": "2025-04-05",
                 "score": 8.2, "votes": 100, "relations": [[3, 11]]}
        second = {"id": 11, "name": "Exact anime Part 2", "platform": 1, "date": "2025-07-05"}
        target = {"type": "tv", "id": 12, "season": 1}
        mapping = {"subjects": [
            {"bangumiId": 10, "targets": [{**target, "episode": 1, "episodeEnd": 12}]},
            {"bangumiId": 11, "targets": [{**target, "episode": 13, "episodeEnd": 24}]},
        ]}
        engine = Catalog([first, second], mapping)
        options = {"episodes": list(range(1, 25)), "allow_split_cour_first": True}
        self.assertIsNone(engine.match(item(), [FIRST], episodes=options["episodes"])[0])
        self.assertEqual(engine.match(item(), [FIRST], **options), ((10, 8.2), ""))
        self.assertIsNone(engine.match(item(), [FIRST], allow_split_cour_first=True, episodes=[1, 2])[0])
        for alternate in ({**second, "platform": 3}, {**second, "name": "Exact anime 総集編"},
                          {**second, "name": "Exact anime Remake"}, {**second, "date": None}):
            with self.subTest(alternate=alternate):
                self.assertIsNone(Catalog([first, alternate], mapping).match(item(), [FIRST], **options)[0])
        remake = {**first, "id": 15, "date": "2003-04-05"}
        self.assertIsNone(Catalog([first, second, remake], mapping).match(item(), [FIRST], **options)[0])

        class SplitEmby(FakeEmby):
            def structure(self, item_id, *, full=False):
                if not full:
                    return [FIRST]
                return [FIRST, *({"Type": "Episode", "ParentIndexNumber": 1, "SeasonId": FIRST["Id"],
                                  "IndexNumber": number} for number in range(1, 25))]

        with TemporaryDirectory() as temp:
            api = SplitEmby([item()])
            self.assertEqual(run(api, temp, [SERIES], None, engine)["stats"]["manual"], 1)
            result = run(api, temp, [SERIES], None, engine, allow_split_cour_first=True)
            self.assertEqual(result["stats"]["proposed"], 1)
            self.assertEqual(api.calls["POST"], 0)

    def test_whole_series_requires_opt_in_and_unique_mapping_for_all_seasons(self):
        target = {"type": "tv", "id": 12, "season": 2}
        second = {**SECOND, "ProviderIds": {"Bangumi": "10"}}
        engine = catalog(extra=(target,))
        options = {"allow_multi_season_whole": True}
        self.assertIsNone(engine.match(item(), [FIRST, second])[0])
        self.assertEqual(engine.match(item(), [FIRST, second], **options), ((10, 8.2), ""))
        self.assertIsNone(engine.match(item(), [FIRST], **options)[0])
        self.assertIsNone(engine.match(item(), [FIRST, SECOND], **options)[0])
        remake = {"id": 20, "name": "Exact anime", "platform": 1, "date": "1995-04-05"}
        conflict = [{"bangumiId": 10, "targets": [{**target, "season": 1}, target]},
                    {"bangumiId": 20, "targets": [{**target, "season": 1}, target]}]
        subjects = [engine.subjects[10], remake]
        self.assertIsNone(Catalog(subjects, {"subjects": conflict}).match(item(), [FIRST, second], **options)[0])
        self.assertEqual(catalog(extra=(target,), subjects=[remake]).match(item(), [FIRST, second], **options),
                         ((10, 8.2), ""))
        self.assertIsNone(engine.match({**item(), "ProductionYear": 1995}, [FIRST, second], **options)[0])

    def test_single_and_multiple_seasons_use_first(self):
        engine = catalog()
        for seasons in ([FIRST], [FIRST, SECOND]):
            self.assertEqual(engine.match(item(), seasons), ((10, 8.2), ""))
        self.assertIsNone(engine.match(item(), [SECOND])[0])

    def test_wrong_embedded_and_cross_season_block(self):
        row = item()
        row["ProviderIds"]["Bangumi"] = "bgm-11"
        self.assertIsNone(catalog().match(row, [FIRST, SECOND])[0])
        self.assertIsNone(catalog(extra=({"type": "tv", "id": 12, "season": 2, "episode": 6},)).match(item(), [FIRST])[0])

    def test_cut_and_same_name_block(self):
        other = {"id": 13, "name": "Exact anime", "platform": 1, "date": "2025-07-05"}
        self.assertIsNone(catalog(subjects=[other]).match(item(), [FIRST])[0])
        row = item(movie=True)
        row["Name"] = "Exact anime 総集編"
        self.assertIsNone(catalog(True).match(row, [])[0])

    def test_same_cut_multiple_movie_files_and_runtime_mismatch(self):
        rows = [item("cut-a", movie=True), item("cut-b", movie=True)]
        with TemporaryDirectory() as temp:
            for divergence, expected in ((0, 2), (12, 0)):
                rows[1]["RunTimeTicks"] = (90 + divergence) * TICKS
                state = item("old", movie=True)
                state["ProviderIds"] = {"Tmdb": "666"}
                state.update(Name="Previously archived", OriginalTitle="Previously archived")
                api = FakeEmby(rows)
                report = run(api, temp, [MOVIE], baseline(state), catalog(True))
                self.assertEqual(report["stats"]["proposed"], expected)
                self.assertEqual(api.calls["POST"], 0)

    def test_baseline_and_exclusion(self):
        data = baseline()
        manual, skip = item("manual"), item("skip")
        data["records"] += [{"library": SERIES, "status": status, "identity": identity(r)}
                            for status, r in [("manual", manual), ("skip", skip)]]
        guard = Baseline(data, "server")
        self.assertEqual(guard.classify(SERIES, item("archived"))[0], "covered")
        self.assertEqual(guard.classify(SERIES, manual)[0], "manual")
        self.assertEqual(guard.classify(SERIES, skip)[0], "excluded")
        self.assertEqual(guard.classify(SERIES, item("replacement"))[0], "manual")
        enriched = item("archived")
        enriched["ProviderIds"]["Official Website"] = "https://example.test/"
        self.assertEqual(guard.classify(SERIES, enriched)[0], "covered")
        enriched["ProviderIds"]["Tmdb"] = "999"
        self.assertEqual(guard.classify(SERIES, enriched)[0], "manual")
        with self.assertRaises(Stop):
            Baseline(data, "wrong-server")


class WriteTest(TestCase):
    def test_full_dto_and_edge_whitespace(self):
        row = item()
        with TemporaryDirectory() as temp:
            path = Path(temp)
            api = FakeEmby([row], lambda new: new.update(Overview=new["Overview"].strip()))
            self.assertTrue(checked_write(api, row, 8.2, path, True, [FIRST, SECOND]))
            self.assertEqual(api.updates, [{**row, "CommunityRating": 8.2}])
            snapshot = next((path / "before").iterdir())
            self.assertEqual(json.loads(snapshot.read_text())["dto"], row)

    def test_protected_or_people_change_stops_next_and_future_runs(self):
        rows = [item("a", movie=True), item("b", movie=True)]
        old = item("old", movie=True)
        old["ProviderIds"] = {"Tmdb": "777"}
        old.update(Name="Previously archived", OriginalTitle="Previously archived")
        for change in (lambda r: r.update(ProviderIds={"Tmdb": "oops"}),
                       lambda r: r["People"][0].update(Id="wrong-person"),
                       lambda r: r.update(Overview="line")):
            with TemporaryDirectory() as temp:
                api = FakeEmby(rows, change)
                report = run(api, temp, [MOVIE], baseline(old), catalog(True), dry_run=False, allow_overview=False)
                self.assertEqual(report["stats"]["breaker"], 1)
                self.assertEqual(api.calls["POST"], 1)
                self.assertTrue((Path(temp) / "write_pending.json").exists())
                report = run(api, temp, [MOVIE], baseline(old), catalog(True), dry_run=False)
                self.assertEqual(report["stats"]["breaker"], 1)
                self.assertEqual(api.calls["POST"], 1)

    def test_readonly_transport_blocks_post(self):
        api = Emby("http://localhost", "fixture")
        with self.assertRaises(Stop):
            api.update("a", {"Id": "a"})
        self.assertEqual(api.calls["POST"], 0)

    def test_limit_and_verified_writes_survive_next_run(self):
        rows = [item("cut-a", movie=True), item("cut-b", movie=True)]
        old = item("old", movie=True)
        old.update(Name="Old", OriginalTitle="Old", ProviderIds={"Tmdb": "777"})
        with TemporaryDirectory() as temp:
            api = FakeEmby(rows)
            first = run(api, temp, [MOVIE], baseline(old), catalog(True), dry_run=False, limit=1)
            self.assertEqual(first["stats"]["written"], 1)
            self.assertEqual(first["stats"]["proposed"], 2)
            self.assertFalse((Path(temp) / "write_pending.json").exists())
            second = run(api, temp, [MOVIE], baseline(old), catalog(True), dry_run=False, limit=1)
            self.assertEqual(second["stats"]["covered"], 1)
            self.assertEqual(second["stats"]["written"], 1)
            self.assertEqual([dto["Id"] for dto in api.updates], ["cut-a", "cut-b"])


class ContractTest(TestCase):
    def test_package_form_page_and_service(self):
        manifest = json.loads((ROOT / "package.v3.json").read_text(encoding="utf8"))["BangumiRating"]
        plugin = BangumiRating()
        plugin.get_data = lambda key: {"at": "time", "stats": {"scanned": 20}} if key == "last_run" else None
        plugin.update_config = lambda payload: self.assertFalse(payload["run_once"])
        plugin.init_plugin({"enabled": True, "run_once": True})
        self.assertEqual(manifest["version"], plugin.plugin_version)
        form, defaults = plugin.get_form()
        self.assertTrue(defaults["dry_run"])
        fields = [c["content"][0]["props"]["model"] for c in form[0]["content"][0]["content"]]
        self.assertCountEqual(fields, DEFAULTS)
        self.assertTrue(any("20" in e["text"] for e in plugin.get_page()))
        cron, date, config = [ModuleType(n) for n in ("cron", "date", "config")]
        cron.CronTrigger = SimpleNamespace(from_crontab=lambda expression, timezone: (expression, timezone))
        date.DateTrigger = lambda **kwargs: kwargs
        config.settings = SimpleNamespace(TZ="Asia/Tokyo")
        with patch.dict(sys.modules, {"apscheduler.triggers.cron": cron, "apscheduler.triggers.date": date,
                                     "app.sdk.config": config}):
            services = plugin.get_service()
            self.assertEqual([s["id"] for s in services], ["bangumirating_daily", "bangumirating_once"])
            self.assertTrue(all(s["func"] == plugin.execute for s in services))
            self.assertEqual(len(plugin.get_service()), 1)

    def test_uses_enabled_matching_host_config(self):
        app = ModuleType("app.application.mediaserver")
        app.get_mediaserver_configs = lambda: [
            SimpleNamespace(name="Other", enabled=True, type="plex", config={}),
            SimpleNamespace(name="Emby", enabled=True, type="emby",
                            config={"host": "localhost:8096", "apikey": "fixture"})]
        with patch.dict(sys.modules, {"app.application.mediaserver": app}):
            self.assertTrue(host_emby("Emby", allow_write=False).base.endswith(":8096/emby"))
            with self.assertRaises(Stop):
                host_emby("Other", allow_write=True)

    def test_source_failed_refresh_keeps_previous_payload(self):
        from bangumirating.core import atomic_json
        def unavailable():
            raise OSError
        with TemporaryDirectory() as temp:
            context = Sources(temp)
            atomic_json(Path(temp) / "archive.json", {"version": "seed", "data": [{"id": 10}]})
            data = context.cached("archive", unavailable, lambda _: None, refresh=True)
            self.assertEqual(data, [{"id": 10}])
            self.assertTrue(context.metadata["archive"]["fallback"])

    def test_zero_baseline_dry_run_and_written_state_persistence(self):
        matched = item("new-series")
        unmatched = item("unknown-series")
        unmatched["ProviderIds"] = {}
        with TemporaryDirectory() as temp:
            api = FakeEmby([matched, unmatched])
            dry = run(api, temp, [SERIES], None, catalog(), dry_run=True)
            self.assertEqual(dry["stats"]["scanned"], 2)
            self.assertEqual(dry["stats"]["proposed"], 1)
            self.assertEqual(dry["stats"]["manual"], 1)
            self.assertEqual(dry["baseline_missing"], {})
            self.assertEqual(api.calls["POST"], 0)
            self.assertNotIn("stop", dry)

            written = run(api, temp, [SERIES], None, catalog(), dry_run=False, limit=5)
            self.assertEqual(written["stats"]["written"], 1)
            self.assertEqual(api.calls["POST"], 1)
            self.assertTrue((Path(temp) / "written.json").is_file())

            again = run(api, temp, [SERIES], None, catalog(), dry_run=False, limit=5)
            self.assertEqual(again["stats"]["covered"], 1)
            self.assertEqual(again["stats"]["written"], 0)
            self.assertEqual(api.calls["POST"], 1)

    def test_execute_without_baseline_file_works_out_of_box(self):
        matched = item("fresh-anime")
        unmatched = item("manual-anime")
        unmatched["ProviderIds"] = {}
        api = FakeEmby([matched, unmatched])

        class StubSources:
            def __init__(self, _directory):
                self.metadata = {"archive": {"version": "v1", "fallback": False},
                                 "openani": {"version": "v1", "fallback": False}}

            def catalog(self):
                return catalog()

            def score(self, _subject):
                return None

        with TemporaryDirectory() as temp:
            saved = {}
            plugin = BangumiRating()
            plugin.get_data_path = lambda: Path(temp)
            plugin.get_data = lambda key: saved.get(key)
            plugin.save_data = lambda key, val: saved.__setitem__(key, val)
            plugin.init_plugin({"enabled": True, "dry_run": True, "libraries": SERIES, "server": ""})
            with patch("bangumirating.host_emby", return_value=api), \
                 patch("bangumirating.Sources", StubSources):
                plugin.execute()
            last = saved["last_run"]
            self.assertNotIn("stop", last)
            self.assertTrue(last["dry_run"])
            self.assertEqual(last["stats"]["proposed"], 1)
            self.assertEqual(last["stats"]["manual"], 1)
            self.assertEqual(api.calls["POST"], 0)

    def test_empty_libraries_safely_blocked_without_scanning(self):
        class FailIfCalledEmby(FakeEmby):
            def inventory(self, names):
                raise AssertionError("inventory must not be called when libraries is empty")

        with TemporaryDirectory() as temp:
            api = FailIfCalledEmby([item("live-action", movie=True)])
            with self.assertRaises(Stop):
                run(api, temp, [], None, catalog(True), dry_run=True)

            saved = {}
            plugin = BangumiRating()
            plugin.get_data_path = lambda: Path(temp)
            plugin.get_data = lambda key: saved.get(key)
            plugin.save_data = lambda key, val: saved.__setitem__(key, val)
            for raw in ("", "  ", ", ， ,"):
                plugin.init_plugin({"enabled": True, "dry_run": True, "libraries": raw})
                with patch("bangumirating.host_emby", side_effect=AssertionError("host_emby must not be called")):
                    plugin.execute()
                self.assertIn("stop", saved["last_run"])
                self.assertIn("动画媒体库", saved["last_run"]["stop"])

    def test_host_emby_blank_auto_select_and_case_insensitive_match(self):
        app = ModuleType("app.application.mediaserver")
        single = [
            SimpleNamespace(name="Plex", enabled=True, type="plex", config={}),
            SimpleNamespace(name="DisabledEmby", enabled=False, type="emby",
                            config={"host": "localhost:8097", "apikey": "disabled"}),
            SimpleNamespace(name="MainEmby", enabled=True, type="emby",
                            config={"host": "localhost:8096", "apikey": "fixture"}),
        ]
        app.get_mediaserver_configs = lambda: single
        with patch.dict(sys.modules, {"app.application.mediaserver": app}):
            self.assertTrue(host_emby("", allow_write=False).base.endswith(":8096/emby"))
            self.assertTrue(host_emby("   ", allow_write=False).base.endswith(":8096/emby"))
            self.assertTrue(host_emby("mainemby", allow_write=False).base.endswith(":8096/emby"))
            self.assertTrue(host_emby("MainEmby", allow_write=False).base.endswith(":8096/emby"))

        multi = [
            SimpleNamespace(name="Emby", enabled=True, type="emby",
                            config={"host": "localhost:8096", "apikey": "a"}),
            SimpleNamespace(name="emby", enabled=True, type="emby",
                            config={"host": "localhost:8097", "apikey": "b"}),
        ]
        app.get_mediaserver_configs = lambda: multi
        with patch.dict(sys.modules, {"app.application.mediaserver": app}):
            with self.assertRaises(Stop):
                host_emby("", allow_write=False)
            self.assertTrue(host_emby("Emby", allow_write=False).base.endswith(":8096/emby"))
            self.assertTrue(host_emby("emby", allow_write=False).base.endswith(":8097/emby"))
            with self.assertRaises(Stop):
                host_emby("EMBY", allow_write=False)

        app.get_mediaserver_configs = lambda: []
        with patch.dict(sys.modules, {"app.application.mediaserver": app}):
            with self.assertRaises(Stop):
                host_emby("", allow_write=False)

    def test_inventory_collection_type_resolution(self):
        api = Emby("http://localhost:8096", "fixture")
        requested = []

        def fake_request(route, *, dto=None, **params):
            if route == "Library/VirtualFolders":
                return [
                    {"Name": "动漫", "ItemId": "1", "CollectionType": "tvshows"},
                    {"Name": "动画电影", "ItemId": "2", "CollectionType": "movies"},
                    {"Name": "混合动画", "ItemId": "3"},
                ]
            requested.append((params["ParentId"], params["IncludeItemTypes"]))
            return {"Items": [], "TotalRecordCount": 0}

        api.request = fake_request
        result = api.inventory(["动漫", "动画电影", "混合动画"])
        self.assertEqual(list(result.keys()), ["动漫", "动画电影", "混合动画"])
        self.assertEqual(requested, [("1", "Series"), ("2", "Movie"), ("3", "Series,Movie")])
        with self.assertRaises(Stop):
            api.inventory(["不存在的库"])

    def test_public_metadata_and_safe_defaults(self):
        manifest = json.loads((ROOT / "package.v3.json").read_text(encoding="utf8"))["BangumiRating"]
        self.assertEqual(manifest["author"], "w-kun")
        self.assertEqual(BangumiRating.plugin_author, "w-kun")
        self.assertEqual(BangumiRating.author_url, "https://github.com/w-kun")
        self.assertEqual(manifest["name"], BangumiRating.plugin_name)
        self.assertEqual(manifest["description"], BangumiRating.plugin_desc)
        self.assertEqual(manifest["icon"], BangumiRating.plugin_icon)
        self.assertEqual(manifest["version"], BangumiRating.plugin_version)
        self.assertEqual(next(iter(manifest["history"])), f"v{manifest['version']}")
        self.assertEqual(manifest["version"], "1.1.0")
        form, defaults = BangumiRating().get_form()
        controls = {c["content"][0]["props"]["model"]: c["content"][0]
                    for c in form[0]["content"][0]["content"]}
        for name in ("allow_split_cour_first", "allow_multi_season_whole"):
            self.assertIs(defaults[name], False)
            self.assertEqual(controls[name]["component"], "VSwitch")
            self.assertIn("默认关闭", controls[name]["props"]["hint"])
        self.assertEqual(DEFAULTS["libraries"], "")
        self.assertEqual(DEFAULTS["server"], "")
        self.assertTrue(DEFAULTS["dry_run"])
