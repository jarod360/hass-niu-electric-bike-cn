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
        script.onerror = () => reject(new Error("高德地图脚本加载失败"));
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
    }
    setConfig(config) {
      if (!config.entry_id || !config.key || !config.security) {
        throw new Error("请配置 entry_id、key 和 security");
      }
      this._config = {...config};
      if (this.isConnected) this._render();
    }
    set hass(value) { this._hass = value; }
    getCardSize() { return 5; }
    connectedCallback() { if (this._config) this._render(); }
    disconnectedCallback() {
      if (this._map) { this._map.destroy(); this._map = null; }
      this._rendered = false;
    }
    async _render() {
      if (this._rendered) return;
      this._rendered = true;
      this.shadowRoot.innerHTML = `
        <style>
          ha-card { display:block; padding:12px; background:var(--ha-card-background,var(--card-background-color)); border-radius:var(--ha-card-border-radius,12px); }
          .bar { display:flex; gap:8px; align-items:center; flex-wrap:wrap; margin-bottom:10px; }
          button, select { padding:7px; max-width:100%; border-radius:8px; color:var(--primary-text-color); background:var(--secondary-background-color); border:1px solid var(--divider-color); }
          #map { height:340px; width:100%; border-radius:12px; }
          #status { font-size:12px; opacity:.8; margin:8px 0; }
        </style>
        <ha-card>
          <div class="bar">
            <button id="prev">上一页</button>
            <select id="trips" aria-label="选择骑行记录"></select>
            <button id="next">下一页</button>
          </div>
          <div id="status">正在读取行程…</div>
          <div id="map"></div>
        </ha-card>`;
      this.shadowRoot.getElementById("prev").onclick = () => this._list(Math.max(0,this._page-10));
      this.shadowRoot.getElementById("next").onclick = () => this._list(this._page+10);
      this.shadowRoot.getElementById("trips").onchange = e => this._detail(this._tracks[Number(e.target.value)]);
      try {
        const AMap = await loadAMap(this._config.key, this._config.security);
        if (!this.isConnected) return;
        this._AMap = AMap;
        this._map = new AMap.Map(this.shadowRoot.getElementById("map"), {
          viewMode: "2D", zoom: 12, center: [106.26,38.49]
        });
        await this._list(0);
      } catch (e) { this._status(e.message); }
    }
    _status(message) { const el=this.shadowRoot.getElementById("status"); if(el) el.textContent=message; }
    async _list(index) {
      if (!this._hass) return this._status("Home Assistant 尚未连接");
      this._status("正在读取行程列表…");
      try {
        const tracks = await this._hass.callWS({
          type:"niu/tracks", entry_id:this._config.entry_id, index, page_size:10
        });
        this._page = index;
        this._tracks = tracks;
        const select = this.shadowRoot.getElementById("trips");
        select.replaceChildren();
        tracks.forEach((t,i) => {
          const opt=document.createElement("option");
          opt.value=String(i);
          const dt=t.startTime ? new Date(Number(t.startTime)).toLocaleString("zh-CN") : t.date;
          opt.textContent=dt+" · "+(t.distance ?? "?")+" m";
          select.appendChild(opt);
        });
        if (tracks.length) await this._detail(tracks[0]);
        else this._status("没有更多骑行记录");
      } catch(e) { this._status("行程列表失败："+e.message); }
    }
    async _detail(track) {
      if (!track || !track.trackId || !track.date) return this._status("行程缺少 trackId/date");
      this._status("正在获取真实轨迹点…");
      try {
        const result=await this._hass.callWS({
          type:"niu/track_detail", entry_id:this._config.entry_id,
          track_id:track.trackId, date:track.date
        });
        if (this._line) this._map.remove(this._line);
        if (this._markers) this._map.remove(this._markers);
        const path=result.points.map(([lng,lat]) => this._config.coordinates==="gcj02"
          ? [lng,lat] : gpsToGcj(lng,lat));
        if (path.length < 2) return this._status("接口返回 "+path.length+" 个有效轨迹点");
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
        this._status("真实轨迹点："+path.length+" · "+track.date);
      } catch(e) { this._status("轨迹详情失败："+e.message); }
    }
  }
  if (!customElements.get("niu-track-map")) customElements.define("niu-track-map",NiuTrackMap);
  window.customCards=window.customCards||[];
  window.customCards.push({type:"niu-track-map",name:"小牛真实轨迹地图",description:"小牛云端 GPS 轨迹与高德地图"});
})();
