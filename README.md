<p align="center">
  <img src="./docs/hero.svg" width="100%" alt="MoviePilot V3 插件仓库 — Emby 动画库双插件：Bangumi 社区评分与 VCB 洗版只读雷达">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/MoviePilot%20V3-%E2%89%A53.2.15-6541B4?style=flat-square" alt="MoviePilot V3 3.2.15+">
  <img src="https://img.shields.io/badge/VcbRadar-v2.0.0-5835A8?style=flat-square" alt="VcbRadar v2.0.0">
  <img src="https://img.shields.io/badge/BangumiRating-v1.1.0-05634E?style=flat-square" alt="BangumiRating v1.1.0">
  <a href="https://github.com/jxxghp/MoviePilot-Wiki/blob/main/plugin.md"><img src="https://img.shields.io/badge/MoviePilot%20Wiki-%E5%B7%B2%E6%94%B6%E5%BD%95-2C5D92?style=flat-square" alt="Listed in MoviePilot Official Wiki"></a>
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-MIT-504B65?style=flat-square" alt="MIT License"></a>
</p>

---

专为 **Emby 动画库** 打造的轻量化 **MoviePilot V3** 插件仓库：一个帮你在不破坏 TMDB 元数据的前提下同步 `bgm.tv` 社区评分，另一个帮你实时盯着 **VCB-Studio** 新合集、发现库里待洗版番剧立刻推送提醒。

> [!NOTE]
> 本仓库所有插件仅支持 **MoviePilot V3 ≥ 3.2.15**，均直接复用 MoviePilot 宿主已配置的 Emby 连接与通知通道，天然兼容 **STRM** 与网盘挂载库。

## 插件一览与安装

在 MoviePilot 插件市场设置中点击 **「同步 Wiki」**（本仓库已收录进官方清单），或手动将 `https://github.com/w-kun/MoviePilot-Plugins` 加入 `PLUGIN_MARKET`，搜索插件名即可一键安装：

| 插件 | 版本 | 解决什么问题 | 写入行为 | 详细文档 |
| :--- | :---: | :--- | :---: | :--- |
| **VCB 洗版只读雷达** (`VcbRadar`) | `v2.0.0` | 定时拉取 VCB-Studio 公开 RSS，直连 Emby 检查在库番剧是否未洗版并去重通知 | 纯只读 | [配置与说明](./plugins.v3/vcbradar/README.md) |
| **Bangumi 社区评分** (`BangumiRating`) | `v1.1.0` | 为 Emby 动漫与动画电影库按多维证据同步 `bgm.tv` 评分，保留原 TMDB 元数据 | 默认干跑 / 仅改评分 | [配置与说明](./plugins.v3/bangumirating/README.md) |

---

## 一、VCB 洗版只读雷达 (`VcbRadar v2.0.0`)

<p align="center">
  <img src="./docs/04-vcb-radar-flow.svg" width="100%" alt="VcbRadar v2.0.0 实时活水巡检：拉取 VCB RSS、直连 Emby 匹配在库作品、按季检查 VCB 路径并去重通知">
</p>

无需维护任何静态快照或外部脚本。只要 VCB-Studio 发布新合集，插件自动查一眼你的 Emby 库里有没有这部番且路径不含 `VCB`，有就直接推送提醒：

- **三步上手**：安装插件 → 填写 Emby 配置名（默认 `emby`）与监控动画库名（默认 `アニメ,アニメ映画`）→ 开启 **启用插件** 与 **启用去重通知**（默认每日 `09:00` 巡检）。
- **多季精准判定**：RSS 标题含 `S2` / `Season 2` 等季号时，仅核对对应季的剧集文件路径，避免第 1 季已洗导致第 2 季漏报；`Movie` / `OVA` / `OAD` / `SP` 同样按类型隔离判定。
- **网络与去重**：公网 RSS 支持 20 秒超时、瞬时失败自动重试 1 次并自动复用 MoviePilot 宿主代理（Emby 始终内网直连）；`notified.json` 按发布链接与 GUID 持久化防重。

---

## 二、Bangumi 社区评分 (`BangumiRating v1.1.0`)

想在 **Emby** 里按 `bgm.tv` 社区评分给动画排序，又想完整保住 **TMDB 标题、海报、人物与分季**？开启这个插件，**只换评分，不动其余元数据**。

| ① 安装与配置 | ② 干跑预览 | ③ 每日增量同步 |
| :--- | :--- | :--- |
| 安装后填写 Emby 动画库准确名称，留空将安全停止，绝不误扫真人库。 | 开启 **「启用插件」** 与 **「保存后立即运行一次」**，**保持干跑开启**，在数据页核对拟更新与待复核条目。 | 确认预览无误后关闭干跑。默认每日 `04:00` 增量同步，单轮默认上限 `5` 条。 |

### 1. 只换 `CommunityRating`，不动其余字段

<p align="center">
  <img src="./docs/01-why-and-how.svg" width="100%" alt="通过 Emby REST API 只替换 CommunityRating，完整保留原有 TMDB 标题、海报和分季">
</p>

直接通过 Emby REST API 仅替换评分字段，无需修改媒体目录本地 NFO，天然兼容 **STRM** 与网盘只读挂载库。

### 2. 多维证据精准配对，歧义自动转人工复核

<p align="center">
  <img src="./docs/02-smart-matching.svg" width="100%" alt="结合 OpenAni 映射与 Bangumi Archive 本地缓存核对番剧和剧场版，歧义自动转人工复核">
</p>

- **免 Token**：`OpenAni` 提供跨站映射，`Bangumi Archive` 提供离线缓存，仅在补查评分时请求公开 Bangumi API。
- **可选规则**：默认核对第 1 季唯一映射，并提供 **拆季取首期（`allow_split_cour_first`）** 与 **跨多季取整部（`allow_multi_season_whole`）** 两项可选开关（默认关闭）。

### 3. 写前快照、逐条回验与异常熔断

<p align="center">
  <img src="./docs/03-safety-guards.svg" width="100%" alt="干跑预览、写前完整 DTO 快照、仅改评分、逐条写后回验与异常自动熔断机制">
</p>

> [!WARNING]
> Emby 保存条目时，可能根据服务器设置隐式重写本地 NFO。如触发异常熔断，请先对照写前 DTO 快照核验条目状态，再恢复写入。

---

## 源码索引与本地单元测试

<details>
<summary>展开查看源码目录与测试命令</summary>

- **VcbRadar**：[插件源码](./plugins.v3/vcbradar/) · [插件文档](./plugins.v3/vcbradar/README.md) · [单元测试](./tests/v3/vcbradar/)
- **BangumiRating**：[插件源码](./plugins.v3/bangumirating/) · [插件文档](./plugins.v3/bangumirating/README.md) · [单元测试](./tests/v3/bangumirating/)
- **市场索引**：[`package.v3.json`](./package.v3.json) · [MoviePilot 官方 Wiki 清单](https://github.com/jxxghp/MoviePilot-Wiki/blob/main/plugin.md)

在仓库根目录运行两套单元测试：

```sh
python -B -m unittest discover -s tests/v3/vcbradar -v
python -B -m unittest discover -s tests/v3/bangumirating -v
```

</details>

## 开源许可

本项目以 [MIT License](./LICENSE) 开源发布。
