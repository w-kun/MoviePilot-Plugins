# MoviePilot-Plugins

由 [w-kun](https://github.com/w-kun) 维护的 MoviePilot V3 插件仓库。

> **兼容性说明**：本仓库中的插件均为 **MoviePilot V3 专用实现**，要求 MoviePilot 主程序版本 **`>= 3.2.15`**，不支持 V1 / V2。

## 插件清单

| 插件名称 | 插件 ID | 版本 | 适用版本 | 简介 | 文档 |
| --- | --- | --- | --- | --- | --- |
| Bangumi 社区评分 | `BangumiRating` | `1.1.0` | `>=3.2.15` | 为 Emby 动漫及动画电影库按严格证据核对并同步 Bangumi 社区评分，默认只读干跑。 | [使用说明](./plugins.v3/bangumirating/README.md) |

v1.1.0 可选择为合入 Emby 第 1 季的分割放送采用首期评分，或为 Bangumi 单条覆盖多个 Emby 季的作品采用整部评分。两项默认关闭，建议分别开启并先干跑检查拟更新清单。

## 安装方法

1. 打开 MoviePilot **插件市场 → 设置**，在 `PLUGIN_MARKET` 中添加本仓库地址（多个仓库用英文逗号分隔）：
   ```text
   https://github.com/w-kun/MoviePilot-Plugins
   ```
   > 若本仓库已纳入官方 Wiki 公开清单，也可直接在插件市场设置中点击「同步 Wiki」自动合并。
2. 刷新插件市场，搜索 **Bangumi 社区评分** 并安装。
3. 安装后先阅读 [Bangumi 社区评分完整使用说明](./plugins.v3/bangumirating/README.md)，填写你的 Emby 动漫媒体库白名单并保持默认「干跑（只读）」开启，确认预览无误后再关闭干跑写入。

---

## Bangumi 社区评分（`BangumiRating`）概览

### 为什么走 Emby API，而不是改写本地 NFO？

- **原生兼容 STRM / 网盘挂载库**：使用 115、CloudDrive2、网盘直链或 STRM 的媒体库通常没有本地可写视频目录，或 NFO 并非唯一元数据来源，直接通过 Emby API 更新 `CommunityRating` 无需本地盘写权限，也不依赖二次 NFO 刮削刷新。
- **不破坏人物关联与已有元数据**：插件写入前会读取该条目的完整 Emby DTO（含 `People`、所有 `ProviderIds` 与季集结构），仅替换 `CommunityRating` 后整包提交，并在写入后立即重新读取比对；一旦发现人物关联、ProviderIds、剧集结构或其它保护字段发生意外变化，立即触发熔断并停止后续写入。

### 核心安全护栏

1. **默认只读干跑**：首次安装默认 `dry_run = True`，只输出拟更新预览与待复核清单，不会向 Emby 发送任何 `POST` 写请求。
2. **空白媒体库白名单安全拦截**：`libraries` 默认留空；留空时直接安全停止并提示填写你的动画库名称（例如 `动漫,动画电影`），绝不会误扫真人电影或全库。
3. **零基线开箱即用**：无需提前准备 `baseline.json` 即可直接扫描指定动漫库并生成预览；每次成功写入并验证的条目都会记录在插件数据目录的 `written.json` 中，避免重复盲写（同时也兼容已有 `baseline.json`）。
4. **单次写入上限与逐条回验**：单次运行最多写入 `1–50` 条（默认 `5` 条），每条写入前都会在插件数据目录 `before/` 下保存完整写前快照，写入后立即校验评分与保护字段。
5. **异常自动熔断**：任何写入异常、字段漂移或结构变动都会立即写入 `breaker.json` 并保留 `write_pending.json`，阻止后续自动任务继续写入，直到人工核对后恢复。

详细配置项说明、首次干跑步骤与熔断排查恢复流程，请查看 [plugins.v3/bangumirating/README.md](./plugins.v3/bangumirating/README.md)。

## 许可证

本项目基于 [MIT License](./LICENSE) 开源。
