# 小牛轨迹开发说明

安装、仪表盘资源和弹窗配置见 [README](README.md#配置高德地图卡片)。

国内接口通过 `POST /v5/track/list/v3` 返回最近行程和分页数据，下一页游标取本页最后一项的 `id`。`POST /v5/track/detail/v3` 按车辆和行程请求 GPS 点，分类取自列表。地图使用高德 JS 2.0，国内轨迹坐标直接使用 GCJ-02，时间顺序按接口返回的倒序调整。最近 10 条轨迹随集成轮询同步，较早的轨迹在打开详情时查小牛云端。

Home Assistant 通过 `niu/tracks` 和 `niu/track_detail` 提供地图数据。最近行程传感器的 `recent_trips` 属性包含最近 10 条的统计、缩略图和 GPS 线路。测试覆盖真实国内账号的列表、缩略图、跨页和真实轨迹点。多车辆选择使用车辆序号配置和序列号匹配，真实账号的多车辆场景还未实测。

2.5.0 增加小牛原生地址查询。旧 APK 开发资料中的 `com.niu.cloud.manager.d0.k0` 对应 `GET /v5/lbs/geocode/regeo`，参数为 `lat`、`lng`、`timestamp`（Unix 秒）、`app_id=android_lbs`、`sign`，沿用账号 Token 和国内 UA。响应的 `data.app_address` 是 App 使用的地点标签，`data.address_info` 还含推荐地点和完整地址。定位与行程接口仍负责提供 GCJ-02 坐标，不在其中猜测地名字段。已用真实国内账号核对当前位置及一条行程的两个端点，返回地点与 App 一致；未保存账号、Token、车辆序列号或精确坐标到仓库。后台地址缓存与行程缓存一同持久化，历史列表和详情使用同一解析器，无需新增地图密钥。

海外接口参考 BlueAndi/niu-cloud-connector。高德在 Home Assistant 中的使用参考 dscao/gaode_maps，当前地图卡片独立实现。
