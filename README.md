# Bangumi 社区评分

想在 Emby 按 bgm.tv 评分排动画，又想保留现在的 TMDB 标题、海报和分季？装这个插件就能换评分。

> [!NOTE]
> v1.1.0 仅支持 **MoviePilot V3 ≥ 3.2.15**。

## 评分怎么换？

![通过 Emby API 只替换评分，保留原有标题、海报和分季。](docs/01-why-and-how.svg)

插件通过 Emby REST API 保存作品，只替换 `CommunityRating`，沿用现有 TMDB 元数据。\
适用于 STRM 和网盘挂载库，插件无需直接改写媒体目录里的 NFO。

## 作品怎么配对？

![OpenAni 映射和 Bangumi Archive 缓存用于核对番剧和电影，歧义交由人工复核。](docs/02-smart-matching.svg)

OpenAni 提供映射，Bangumi Archive 提供本地缓存。需要补查评分时走公开 Bangumi API，无需 Bangumi Token。\
番剧默认核对第 1 季的唯一映射。拆季取首期（`allow_split_cour_first`）和跨多季取整部（`allow_multi_season_whole`）均可选，默认关闭。\
电影核对年份与片长。证据冲突或不足时列入待人工复核，已经同分的作品直接跳过。

## 写入怎么把关？

![干跑、写前快照、仅改评分、写后回验。写入或回验异常时立即熔断。](docs/03-safety-guards.svg)

插件默认关闭，启用后保持默认干跑即可只读预览。\
正式写入时先落盘完整 DTO，再提交评分，随后逐条回读核对受保护字段、`People` 人物关联和季集结构。\
写入或回验异常会立即熔断，等待人工对账后恢复。

> [!WARNING]
> Emby 保存条目时，可能根据服务器设置隐式重写本地 NFO。遇到熔断请先核对条目与写前快照，再恢复写入。

## 三步上手

| ① 安装 | ② 先预览 | ③ 每日增量 |
| --- | --- | --- |
| 仓库已收录进官方 Wiki。在插件市场设置中点「同步 Wiki」，搜索「Bangumi 社区评分」并安装。也可在 `PLUGIN_MARKET` 手动添加 `https://github.com/w-kun/MoviePilot-Plugins`。 | 填写 Emby 动画库的准确名称，开启「启用插件」和「保存后立即运行一次」，保持干跑开启。到插件数据页检查拟更新和待复核清单。 | 确认预览后关闭干跑，保持插件启用。默认每天 04:00（MoviePilot 时区）增量更新，单轮默认最多写入 5 条。 |

<details>
<summary>配置参数、熔断恢复与本地测试</summary>

- [配置参数、两项可选匹配规则和熔断恢复](plugins.v3/bangumirating/README.md)
- [插件源码](plugins.v3/bangumirating/) · [市场索引](package.v3.json) · [单元测试](tests/v3/bangumirating/) · [官方 Wiki 公开仓库清单](https://github.com/jxxghp/MoviePilot-Wiki/blob/main/plugin.md)

在仓库根目录运行单元测试。

```sh
python -B -m unittest discover -s tests/v3/bangumirating -v
```

</details>

[MIT 许可证](LICENSE)
