/* NIU cloud trip map for Home Assistant. No external JS dependencies. */
(() => {
  const loadAMap = (key, security) => {
    window._AMapSecurityConfig = { securityJsCode: security };
    if (window.AMap) return Promise.resolve(window.AMap);
    if (!window.__niuAMapPromise) {
      window.__niuAMapPromise = new Promise((resolve, reject) => {
        const callback = "__niuAMapLoaded";
        window[callback] = () => resolve(window.AMap);
        const script = document.createElement("script");
        script.src = "https://webapi.amap.com/maps?v=2.0&key=" +
          encodeURIComponent(key) + "&callback=" + callback;
        script.onerror = () => {
          window.__niuAMapPromise = null;
          reject(new Error("高德地图脚本加载失败"));
        };
        document.head.appendChild(script);
      });
    }
    return window.__niuAMapPromise;
  };

  // AMap uses GCJ-02; overseas NIU API documents its points as WGS-84.
  function gpsToGcj(lng, lat) {
    if (lng < 73.66 || lng > 135.05 || lat < 3.86 || lat > 53.55) return [lng, lat];
    const pi = Math.PI, a = 6378245, ee = 0.006693421622965943;
    let x = lng - 105, y = lat - 35;
    let dlat = -100 + 2*x + 3*y + .2*y*y + .1*x*y + .2*Math.sqrt(Math.abs(x));
    dlat += (20*Math.sin(6*x*pi)+20*Math.sin(2*x*pi))*2/3;
    dlat += (20*Math.sin(y*pi)+40*Math.sin(y/3*pi))*2/3;
    dlat += (160*Math.sin(y/12*pi)+320*Math.sin(y*pi/30))*2/3;
    let dlng = 300 + x + 2*y + .1*x*x + .1*x*y + .1*Math.sqrt(Math.abs(x));
    dlng += (20*Math.sin(6*x*pi)+20*Math.sin(2*x*pi))*2/3;
    dlng += (20*Math.sin(x*pi)+40*Math.sin(x/3*pi))*2/3;
    dlng += (150*Math.sin(x/12*pi)+300*Math.sin(x/30*pi))*2/3;
    const rad = lat/180*pi, sin = Math.sin(rad);
    const magic = 1-ee*sin*sin, sqrt = Math.sqrt(magic);
    dlat = dlat*180/((a*(1-ee))/(magic*sqrt)*pi);
    dlng = dlng*180/(a/sqrt*Math.cos(rad)*pi);
    return [lng+dlng, lat+dlat];
  }

  class NiuTrackMap extends HTMLElement {
    constructor() {
      super();
      this.attachShadow({mode: "open"});
      this._rendered = false;
      this._tracks = [];
      this._page = 0;
      this._cursors = ["0"];
    }
    setConfig(config) {
      if ((!config.entity && !config.entry_id) || !config.key || !config.security) {
        throw new Error("请配置 entity（或 entry_id）、key 和 security");
      }
      this._config = {...config};
      if (this.isConnected) this._render();
    }
    set hass(value) {
      this._hass = value;
      if (this.isConnected && this._config) this._render();
    }
    get _latest() { return this._hass?.states?.[this._config.entity]?.attributes; }
    get _entryId() { return this._latest?.entry_id || this._config.entry_id; }
    getCardSize() { return 5; }
    connectedCallback() { if (this._config) this._render(); }
    disconnectedCallback() {
      this._listRequest = (this._listRequest || 0) + 1;
      this._request = (this._request || 0) + 1;
      if (this._map) { this._map.destroy(); this._map = null; }
      this._rendered = false;
    }
    async _render() {
      if (this._rendered || !this._hass) return;
      this._rendered = true;
      this.shadowRoot.innerHTML = `
        <style>
          ha-card { display:block; padding:12px; background:var(--ha-card-background,var(--card-background-color)); border-radius:var(--ha-card-border-radius,12px); }
          .bar { display:flex; gap:8px; align-items:center; flex-wrap:wrap; margin-bottom:10px; }
          button, select { padding:7px; max-width:100%; border-radius:8px; color:var(--primary-text-color); background:var(--secondary-background-color); border:1px solid var(--divider-color); }
          [hidden] { display:none !important; }
          #trips { display:grid; gap:8px; width:100%; }
          #trips button { display:flex; align-items:center; gap:12px; text-align:left; cursor:pointer; width:100%; }
          #trips img { width:90px; height:62px; object-fit:cover; border-radius:8px; flex:none; }
          #trips span, #stats dd { min-width:0; overflow-wrap:anywhere; }
          #map { height:clamp(220px,42vh,380px); width:100%; border-radius:12px; overflow:hidden; }
          #status { font-size:12px; color:var(--secondary-text-color); margin:8px 0; }
          #stats { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(100%,145px),1fr)); gap:8px; margin:10px 0 0; }
          #stats div { min-width:0; border-radius:12px; padding:8px 10px; background:color-mix(in srgb,#26a69a 10%,var(--card-background-color)); }
          #stats dt { color:var(--secondary-text-color); font-size:12px; }
          #stats dd { margin:3px 0 0; font-weight:600; }
        </style>
        <ha-card>
          <div id="list" class="bar" hidden>
            <div id="trips" aria-label="骑行记录列表"></div>
            <button id="prev" type="button">上一页</button>
            <button id="next" type="button">下一页</button>
          </div>
          <div id="detail" hidden>
            <button id="back" type="button" hidden>返回骑行记录</button>
            <div id="map" hidden aria-label="高德骑行轨迹地图"></div>
            <dl id="stats"></dl>
          </div>
          <div id="status" role="status">正在读取行程…</div>
        </ha-card>`;
      this._element("prev").onclick = () => this._list(Math.max(0, this._page - 1));
      this._element("next").onclick = () => this._list(this._page + 1);
      this._element("back").onclick = () => {
        this._request = (this._request || 0) + 1;
        this._element("detail").hidden = true;
        this._element("list").hidden = false;
        this._status("");
      };
      if (this._config.mode === "latest") await this._detail(this._latest);
      else await this._list(0);
    }
    _element(id) { return this.shadowRoot.getElementById(id); }
    async _ensureMap(request, center) {
      const AMap = await loadAMap(this._config.key, this._config.security);
      if (!this.isConnected || request !== this._request) return false;
      if (!this._map) {
        this._AMap = AMap;
        this._map = new AMap.Map(this._element("map"), {viewMode:"2D", zoom:15, center});
        // AMap injects global styles; HA cards need them inside their shadow root.
        for (const style of document.querySelectorAll("style")) {
          if (style.textContent.includes(".amap-")) {
            const localStyle = document.createElement("style");
            localStyle.textContent = style.textContent;
            this.shadowRoot.appendChild(localStyle);
          }
        }
      }
      this._map.clearMap();
      return true;
    }
    _time(value) {
      const time = Number(value);
      return time > 0 ? new Date(time).toLocaleString("zh-CN", {
        timeZone: this._hass?.config?.time_zone, hour12:false
      }) : "—";
    }
    _stats(track) {
      const duration = Number(track?.ridingtime);
      const elapsed = track?.ridingtime != null && Number.isFinite(duration) && duration >= 0
        ? [Math.floor(duration / 3600), Math.floor(duration / 60) % 60, Math.floor(duration) % 60]
            .map(n => String(n).padStart(2, "0")).join(":") : "—";
      const measure = (value, unit) => value != null && value !== "" ? `${value} ${unit}` : "—";
      const facts = [
        ["开始时间", this._time(track?.startTime)], ["结束时间", this._time(track?.endTime)],
        ["行驶距离", measure(track?.distance, "m")], ["平均速度", measure(track?.avespeed, "km/h")],
        ["骑行时长", elapsed]
      ];
      const stats = this._element("stats");
      stats.replaceChildren();
      for (const [label, value] of facts) {
        const box = document.createElement("div");
        const title = document.createElement("dt");
        const data = document.createElement("dd");
        title.textContent = label;
        data.textContent = value;
        box.append(title, data);
        stats.appendChild(box);
      }
    }
    _status(message) { const el=this.shadowRoot.getElementById("status"); if(el) el.textContent=message; }
    async _list(page) {
      if (!this._hass) return this._status("Home Assistant 尚未连接");
      const index = this._cursors[page];
      if (index === undefined) return;
      const request = this._listRequest = (this._listRequest || 0) + 1;
      this._request = (this._request || 0) + 1;
      this._element("list").hidden = false;
      this._element("detail").hidden = true;
      this._element("prev").disabled = true;
      this._element("next").disabled = true;
      this._status("正在读取行程列表…");
      try {
        const tracks = await this._hass.callWS({
          type:"niu/tracks", entry_id:this._entryId, index, page_size:10
        });
        if (request !== this._listRequest || !this.isConnected) return;
        this._page = page;
        const cursor = tracks.at(-1)?.id;
        this._cursors.length = page + 1;
        if (tracks.length === 10 && cursor && cursor !== index) this._cursors.push(cursor);
        this.shadowRoot.getElementById("prev").disabled = page === 0;
        this.shadowRoot.getElementById("next").disabled = this._cursors[page + 1] === undefined;
        this._tracks = tracks;
        const select = this.shadowRoot.getElementById("trips");
        select.replaceChildren();
        tracks.forEach(t => {
          const opt=document.createElement("button");
          opt.type="button"; opt.onclick=() => this._detail(t);
          const dt = `${this._time(t.startTime)} → ${this._time(t.endTime)}`;
          if (t.track_thumb) {
            try {
              const url = new URL(t.track_thumb, window.location.href);
              if (["https:", "http:"].includes(url.protocol)) {
                const image = document.createElement("img");
                image.src=url.href; image.alt="行程缩略图"; image.loading="lazy";
                image.referrerPolicy="no-referrer"; image.onerror=() => image.remove();
                opt.appendChild(image);
              }
            } catch (_) { /* Keep the trip selectable if its thumbnail URL is invalid. */ }
          }
          const label=document.createElement("span");
          label.textContent=dt+" · "+(t.distance ?? "?")+" m";
          opt.appendChild(label);
          select.appendChild(opt);
        });
        this._status(tracks.length ? "" : "没有更多骑行记录");
      } catch(e) {
        if (request !== this._listRequest || !this.isConnected) return;
        this._element("prev").disabled = this._page === 0;
        this._element("next").disabled = this._cursors[this._page + 1] === undefined;
        this._status("行程列表加载失败");
      }
    }
    async _detail(track) {
      const request = this._request = (this._request || 0) + 1;
      this._element("list").hidden = true;
      this._element("detail").hidden = false;
      this._element("back").hidden = this._config.mode === "latest";
      this._element("map").hidden = true;
      this._stats(track);
      if (!track?.trackId || !track.date || Number(track.trackCategory) === 3) {
        return this._status("这条骑行记录没有轨迹");
      }
      this._status("正在加载骑行轨迹…");
      try {
        const result = await this._hass.callWS({
          type:"niu/track_detail", entry_id:this._entryId,
          track_id:track.trackId, date:track.date, track_category:track.trackCategory
        });
        if (request !== this._request || !this.isConnected) return;
        const path = result.points.map(([lng,lat]) => this._config.coordinates === "wgs84"
          ? gpsToGcj(lng,lat) : [lng,lat]);
        if (path.length < 2) return this._status("轨迹点不足，无法绘制路线");
        this._element("map").hidden = false;
        if (!await this._ensureMap(request, path[0])) return;
        if (request !== this._request || !this.isConnected) return;
        this._line=new this._AMap.Polyline({
          path, strokeColor:"#1677ff", strokeWeight:5,
          strokeOpacity:.9, lineJoin:"round", lineCap:"round"
        });
        this._markers=[
          new this._AMap.Marker({position:path[0], title:"起点", label:{content:"起点",direction:"top"}}),
          new this._AMap.Marker({position:path[path.length-1], title:"终点", label:{content:"终点",direction:"top"}})
        ];
        this._map.add([this._line,...this._markers]);
        this._map.setFitView([this._line],false,[32,32,32,32]);
        this._status("");
      } catch(e) {
        if (request !== this._request || !this.isConnected) return;
        this._element("map").hidden = true;
        this._status("轨迹地图加载失败");
      }
    }
  }
  if (!customElements.get("niu-track-map")) customElements.define("niu-track-map",NiuTrackMap);
  window.customCards=window.customCards||[];
  window.customCards.push({type:"niu-track-map",name:"小牛真实轨迹地图",description:"小牛云端 GPS 轨迹与高德地图"});
})();
