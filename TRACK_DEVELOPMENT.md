# NIU 真实轨迹 / 高德地图：开发分支测试

分支：`dev/amap-track`。本次只增加读取轨迹的功能，不修改胎压、车辆控制和原有传感器。

## 安装测试

1. 从 `dev/amap-track` 下载仓库，将 `custom_components/niu` 复制到 HA 的 `/config/custom_components/niu`，重启 HA。
2. 将 `www/niu-track-map.js` 复制到 HA 的 `/config/www/niu-track-map.js`。
3. 仪表盘资源中添加 `/local/niu-track-map.js`，类型 JavaScript 模块。
4. 在 HA「设置 → 设备与服务 → 小牛电动车」打开集成条目，复制其 URL 中的 config entry ID。
5. 使用以下独立测试卡片，不必改动原来的 NX 马拉松卡片：

```yaml
type: custom:niu-track-map
entry_id: YOUR_NIU_CONFIG_ENTRY_ID
key: YOUR_AMAP_JS_KEY
security: YOUR_AMAP_SECURITY_JS_CODE
coordinates: wgs84
```

注意：`key` 和 `security` 为高德 JavaScript API 2.0 的 Key 与安全密钥；需按高德要求配置访问域名。高德前端安全密钥的部署方式须符合其平台规定，正式部署建议安全代理，当前卡片仅用于验证。国内接口坐标系尚未实测，若轨迹整体偏移，改成 `coordinates: gcj02` 对比；不要同时进行两次坐标转换。

## 已实现

- 只读 `POST /v5/track/detail`，请求含 `sn`、`trackId`、`date`、`token`。
- 支持 `/v5/track/list/v2` 分页读取行程元数据。
- HA WebSocket `niu/tracks`、`niu/track_detail`，仅在用户打开卡片时请求，不把整条 GPS 轨迹塞进传感器属性和 Recorder。
- 高德 JS 2.0 绘制真实 GPS Polyline、起点/终点和行程选择，支持上一页/下一页。
- 详情点按上游接口约定倒序翻转后绘制。

## 待 HA 实测确认

- 国内账号 `/v5/track/detail` 是否接受与海外接口一致的请求体。
- 国内 `/v5/track/list/v2` 的 `data` 列表是否带 `trackId` 和 `date`。
- 国内 GPS 点坐标是 WGS84 还是 GCJ02。
- 长轨迹是否需要服务端分页。
- HA 版本的 WebSocket 注册、浏览器高德 Key/安全代理兼容性。

## 反馈定位

打开卡片后，若显示「行程列表失败」或「轨迹详情失败」，请提供 HA 日志中的 `Unable to list NIU trips` 或 `Unable to fetch NIU trip detail` 附近错误信息，注意删除 token、SN 和精确经纬度。

## 上游参考

- https://github.com/BlueAndi/niu-cloud-connector
- https://github.com/BlueAndi/niu-cloud-cli
- https://github.com/line486/lovelace-amap-card

## 进度与交接

本分支已提交 API、WebSocket、独立高德卡片和本文档。尚未在用户 HA 实例进行联机测试，不能声称轨迹已成功显示。主分支不受影响；未主动触发 Actions。下一步根据 HA 真实返回修正国内参数/坐标，然后再将独立地图接入原 NX 马拉松轨迹缩略图点击弹窗，保留原卡布局。
