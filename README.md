<p align="center">
  <img src="./docs/hero.svg" width="100%" alt="Bangumi 社区评分 — MoviePilot V3 第三方插件仓库：只换 Emby 动画评分，完好保留原有 TMDB 元数据">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/MoviePilot%20V3-%E2%89%A53.2.15-6541B4?style=flat-square" alt="MoviePilot V3 3.2.15+">
  <img src="https://img.shields.io/badge/BangumiRating-v1.1.0-05634E?style=flat-square" alt="BangumiRating v1.1.0">
  <a href="https://github.com/jxxghp/MoviePilot-Wiki/blob/main/plugin.md"><img src="https://img.shields.io/badge/MoviePilot%20Wiki-%E5%B7%B2%E6%94%B6%E5%BD%95-2C5D92?style=flat-square" alt="Listed in MoviePilot Official Wiki"></a>
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-MIT-504B65?style=flat-square" alt="MIT License"></a>
</p>

---

想在 **Emby** 里按 `bgm.tv` 社区评分给动画排序，又想完整保住现在的 **TMDB 标题、海报、人物与分季**？装上这个插件，**只换评分，不动其余元数据**。

> [!NOTE]
> `v1.1.0` 仅支持 **MoviePilot V3 ≥ 3.2.15**，默认开启只读干跑，正式写入前可完整预览拟更新与待复核清单。

## 三步上手

| ① 安装插件 | ② 干跑预览 | ③ 每日增量同步 |
| :--- | :--- | :--- |
| 已收录进官方 Wiki：在插件市场设置中点击 **「同步 Wiki」**，搜索 **「Bangumi 社区评分」** 安装；或手动将 `https://github.com/w-kun/MoviePilot-Plugins` 加入 `PLUGIN_MARKET`。 | 填写 Emby 动画库准确名称，开启 **「启用插件」** 与 **「保存后立即运行一次」**，**保持干跑开启**，在插件数据页核对拟更新与待复核条目。 | 确认预览无误后关闭干跑并保持启用。默认每日 `04:00`（MoviePilot 时区）增量同步，单轮默认上限 `5` 条。 |

## 工作原理

### 1. 评分怎么换？

<p align="center">
  <img src="./docs/01-why-and-how.svg" width="100%" alt="通过 Emby REST API 只替换 CommunityRating，完整保留原有 TMDB 标题、海报和分季">
</p>

插件直接调用 Emby REST API 提交更新，**仅替换 `CommunityRating`**，完整沿用原有 TMDB 元数据——无需修改媒体目录中的本地 NFO，天然兼容 **STRM** 与网盘挂载库。

### 2. 作品怎么精准配对？

<p align="center">
  <img src="./docs/02-smart-matching.svg" width="100%" alt="结合 OpenAni 映射与 Bangumi Archive 本地缓存核对番剧和剧场版，歧义自动转人工复核">
</p>

- **数据源**：`OpenAni` 提供跨站映射，`Bangumi Archive` 提供本地缓存；仅在补查评分时请求公开 Bangumi API，**无需配置 Bangumi Token**。
- **番剧规则**：默认核对第 1 季唯一映射；另提供 **拆季取首期（`allow_split_cour_first`）** 与 **跨多季取整部（`allow_multi_season_whole`）** 两项可选开关（默认关闭）。
- **剧场版与兜底**：电影按年份与片长双重核对；证据不足或冲突时自动列入待人工复核清单，已同步条目自动跳过。

### 3. 写入怎么防错与把关？

<p align="center">
  <img src="./docs/03-safety-guards.svg" width="100%" alt="干跑预览、写前完整 DTO 快照、仅改评分、逐条写后回验与异常自动熔断机制">
</p>

- **写前落盘快照**：正式提交前先保存完整条目 DTO 快照。
- **写后逐条回验**：提交后立即回读核对受保护字段、`People` 人物关联及季集结构。
- **异常立即熔断**：一旦出现写入或回验不一致立即停止后续写入，等待人工核对后再恢复。

> [!WARNING]
> Emby 保存条目时，可能根据服务器设置隐式重写本地 NFO。如触发熔断，请先对照写前快照核验条目状态，再恢复写入。

## 插件清单与开发参考

| 插件 | 版本 | 简介 | 文档 |
| :--- | :---: | :--- | :--- |
| **Bangumi 社区评分** (`BangumiRating`) | `v1.1.0` | Emby 动漫与动画电影库 `bgm.tv` 评分增量同步 | [插件说明与参数](./plugins.v3/bangumirating/README.md) |

<details>
<summary>源码索引与本地单元测试</summary>

- [插件源码](./plugins.v3/bangumirating/) · [市场索引 (`package.v3.json`)](./package.v3.json) · [单元测试](./tests/v3/bangumirating/) · [官方 Wiki 公开仓库清单](https://github.com/jxxghp/MoviePilot-Wiki/blob/main/plugin.md)

在仓库根目录运行单元测试：

```sh
python -B -m unittest discover -s tests/v3/bangumirating -v
```

</details>

## 开源许可

本项目以 [MIT License](./LICENSE) 开源发布。
