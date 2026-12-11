# 小牛电动车

小牛电动车可通过本集成接入 Home Assistant。使用小牛中国大陆账号即可查看电池电量、里程、位置、骑行记录、实际 GPS 轨迹，以及前后轮最近上报的胎压和胎温。集成直连小牛国内服务。轮询默认每 300 秒一次，可在选项中调整。

## 安装

### Marketplace（Home Assistant 2026.11 及以上）

1. 打开「设置 → Marketplace」，选择「从链接添加」。
2. 输入 `https://github.com/jarod360/hass-niu-electric-bike-cn`，安装「小牛电动车」。
3. 安装或升级后，按 Marketplace 提示重启 Home Assistant。

### HACS

1. HACS → 集成 → 右上角 ⋯ → Custom repositories
2. Repository 填 `https://github.com/jarod360/hass-niu-electric-bike-cn`，Type 选 `Integration`
3. ADD → 搜索 `小牛电动车` → 下载
4. 重启 Home Assistant

### 手动

把 `custom_components/niu` 整个目录复制到 HA 的 `config/custom_components/`，重启。

装好后：设置 → 设备与服务 → 添加集成 → 搜索 `NIU`。

---

## 可用数据

每辆车共有 34 个传感器可用：33 个可选车辆传感器，以及自动创建的「骑行记录」传感器。经 Marketplace 安装时，HA 会另有一个「小牛电动车」更新实体，用于检查和安装新版本。

| 分类 | 可选传感器 |
| --- | --- |
| 电池与充电 | 动力电池电量、温度、温度描述、电池等级、充电次数、充电状态、剩余时间、中央控制器电池 |
| 车辆状态 | 连接状态、车辆连接、锁定状态、当前速度、预估续航 |
| 位置 | 经纬度、GPS 精度指标（HDOP）、当前位置地址 |
| 骑行与总计 | 骑行距离、骑行时间、累计里程、使用天数 |
| 最近一次行程 | 开始和结束时间、起点和终点地址、行驶距离、平均速度、骑行时长、轨迹缩略图 |
| 轮胎 | 前轮和后轮的胎压（bar）及胎温（°C） |

在「设置 → 设备与服务 → 小牛电动车 → 选项」选择要启用的传感器。读数取决于车辆支持的功能及最近一次上报。轮胎暂时断开时显示云端最后一次上报的读数，实体属性可查看连接状态和上报时间。未配对或没有读数时显示未知。

## 配置

首次添加时输入小牛账号、密码和车辆序号（从 0 开始）。打开车辆的「选项」，通过「重新配置小牛账号和车辆监控」更新登录信息、选择要监控的传感器或调整轮询间隔。使用「高德地图配置」填写高德 Web 端 Key 和安全密钥。已有安装可直接升级，原有账号、车辆配置和实体 ID 会继续使用。设备名称读取小牛账号中的车辆昵称，例如「兰博基牛」。集成条目的默认标题为「NIU Electric Bike - 车辆昵称」。

## 骑行记录和高德地图

- 最近一次行程的缩略图可作为仪表盘入口，打开后显示高德路线地图和起止时间、起点和终点地址、行驶距离、平均速度、骑行时长。
- 「查看更多骑行数据」可打开历史行程列表。每条记录显示时间、缩略图和骑行数据，支持翻页；起止地址只在轨迹详情显示。点选任意行程可查看这次骑行的 GPS 线路和统计数据。
- 一个账号下的多辆车可分开配置，每辆车使用本车的传感器和行程记录。
- 轨迹缩略图传感器的状态现在是最近一次行程的开始时间。旧卡片应改用 `state_attr('sensor.你的轨迹缩略图实体', 'track_thumb')` 读取缩略图。该实体也提供 `startTime`、`endTime`（毫秒时间戳）、`distance`（米）、`avespeed`（km/h）、`ridingtime`（秒），以及供地图请求使用的 `entry_id`、`trackId`、`trackCategory`、`date`。原有独立行程传感器可继续使用。

### 界面示例

以下截图使用演示行程。点击一条历史记录可从列表切换到高德轨迹详情。

| 骑行记录列表 | 高德轨迹弹窗 |
| --- | --- |
| ![骑行记录列表，每页显示五条记录和缩略图](docs/trip-list-demo.jpg) | ![高德轨迹详情，显示路线、起终点和骑行统计](docs/trip-map-demo.jpg) |

### 骑行记录传感器

打开「设置 → 设备与服务 → 小牛电动车 → 对应车辆 → 实体」，找到「骑行记录」。在「开发者工具 → 状态」中选中该实体，可复制实际实体 ID 并查看属性。状态值是已缓存的条数，`recent_trips` 属性保存最多 10 条行程，最新一条排在最前面。

| 每条记录的属性 | 含义 |
| --- | --- |
| `startTime`、`endTime` | 开始与结束时间，Unix 毫秒时间戳 |
| `start_address`、`end_address` | 起点与终点地址；暂时无法获取时为 `null` |
| `startPoint`、`lastPoint` | 小牛原始 GCJ-02 起止坐标，用于后台地址解析 |
| `ridingtime` | 骑行时长，秒 |
| `power_consumption` | 本次骑行消耗的电量百分比，例如 `3` 表示 3%。`0` 保留在属性中，列表和地图详情仅显示大于 0% 的耗电量 |
| `distance` | 行驶距离，米。地图卡片满 1 公里时显示公里 |
| `avespeed` | 平均速度，km/h。小牛云端返回 0 时，有有效距离和时长即可补算 |
| `track_thumb` | 对应行程的轨迹缩略图地址 |
| `points` | 从起点到终点的 GPS 点，格式为 `[经度, 纬度]`，使用 GCJ-02。`null` 表示未同步，空数组表示没有 GPS 线路 |
| `id`、`trackId`、`trackCategory`、`date` | 云端分页和历史行程查询使用的标识 |

集成按设置的轮询间隔更新最近行程，只补查新增、变动或未同步的轨迹。最近 10 条缓存在 HA 本地，HA 重启后可以重新读取。历史列表每页显示 5 条，查询更早的行程时会向小牛请求数据。Recorder 不保存 `recent_trips` 属性。原有「最后行程缩略图」传感器继续提供相同属性。

```jinja
{% set trips = state_attr('sensor.你的骑行记录实体', 'recent_trips') or [] %}
{% for trip in trips %}
  {{ (trip.startTime / 1000) | timestamp_local if trip.startTime else '—' }}
  · {{ (trip.endTime / 1000) | timestamp_local if trip.endTime else '—' }}
  · {{ '%.2f km' | format(trip.distance / 1000) if trip.distance >= 1000 else trip.distance ~ ' m' }}
  · {{ trip.avespeed }} km/h · {{ trip.ridingtime }} 秒
{% endfor %}
```

### 地址名称（2.5.0）

当前位置和行程起止地址直接从小牛国内地址接口 `/v5/lbs/geocode/regeo` 读取，优先使用与 App 相同的 `app_address` 地点名称，其次使用推荐地点和完整地址。无需额外的地图 Key，也不依赖打开卡片。

- 在「小牛电动车 → 选项 → 重新配置小牛账号和车辆监控」按需勾选「当前位置地址」「最后行程起点地址」「最后行程终点地址」。
- 骑行记录的 `recent_trips` 和最新行程属性会自动包含 `start_address`、`end_address`，不要求启用这三个独立实体。
- 更新卡片资源地址为 `/niu/niu-track-map.js?v=2.5.8` 并刷新浏览器。轨迹图详情用两张与骑行统计同款的卡片显示起点位置和终点位置，标题在上、地址在下，底色独立于距离和速度；两张卡始终并排，地址不显示括号内的备注，能放下时与距离、速度数值同字号，太长时先略微缩字，仍放不下时只在自己的卡内换到第二行，卡片与其他单行统计卡保持等高。

相同坐标的解析结果缓存在 HA 本地，最近行程的地址随轨迹保存，历史分页按需解析。无效或全零坐标不请求地址；解析失败退避 5 分钟，不影响车辆数据和地图。暂时无法获取时，地址实体显示未知，卡片显示「地址未解析」。当前位置地址代表车辆最后一次上报坐标的位置名称，不会用上一条行程终点冒充当前位置。

### 配置高德地图卡片

1. 在[高德开放平台](https://console.amap.com/dev/key/app)创建应用，添加服务平台为「Web 端（JS API）」的 Key，复制 Key 和对应的安全密钥。[高德安全密钥使用说明](https://lbs.amap.com/api/javascript-api-v2/guide/abc/jscode)
2. 在 HA 的「设置 → 仪表盘 → 资源」添加 `/niu/niu-track-map.js?v=2.5.8`，类型选择 JavaScript 模块。已有资源的用户可更新版本参数后刷新仪表盘。
3. 在「设置 → 设备与服务 → 小牛电动车 → 选项 → 高德地图配置」填写「高德地图 Web 端 Key」和「高德地图安全密钥」。把车辆「骑行记录」的实体 ID 填入下面的卡片配置。

```yaml
type: custom:niu-track-map
entity: sensor.你的骑行记录实体
mode: latest
```

`mode: latest` 显示最近一次行程，`mode: history` 显示骑行列表。可以把卡片直接添加到仪表盘，也可以在 Browser Mod 的 `browser_mod.popup` 中把同一段配置放进 `data.content`。带标题的 Browser Mod 弹窗会自动收紧标题下方留白，不影响仪表盘卡片。手机上想用居中弹窗，可设置 `initial_style: classic` 和 `adaptive: false`。使用多个车辆时，为各卡片指定它对应的骑行记录实体。

卡片按车辆从小牛集成读取高德配置。旧卡片在集成选项保存成功后，可以删掉原有的 `key` 和 `security` 字段。请用自己的 Key，并在高德控制台设置适合部署环境的使用范围。即使还没配置高德，主题也可以读取 `recent_trips` 里的统计和坐标。

## 发布新版本

将 `custom_components/niu/manifest.json` 中的新版本号合入 `main` 后，GitHub Actions 会检查集成代码，并自动创建对应的 Git 标签和正式 Release。Marketplace 与 HACS 可从 Release 获取更新。发布失败时，可以在 GitHub 的「Actions → Publish integration release」重跑发布流程。

## 上游和许可

本项目基于 ivanphz/hass-niu-scooter-cn、hasscc/home-assistant-niu-component 和 marcelwestrahome/home-assistant-niu-component。上游快照见 `upstream/`。授权见 [LICENSE](LICENSE) 和 [NOTICE](NOTICE)。
