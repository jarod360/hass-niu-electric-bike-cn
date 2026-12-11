/* NIU cloud trip map for Home Assistant. No external JS dependencies. */
(() => {
  const PAGE_SIZE = 5;
  const CLOUD_PAGE_SIZE = 10;
  const formatDistance = value => {
    const distance = Number(value);
    if (value == null || value === "" || !Number.isFinite(distance) || distance < 0) return "—";
    return distance < 1000 ? `${distance} m` : `${(distance / 1000).toFixed(2)} km`;
  };
  const formatSpeed = value => value != null && value !== "" ? `${value} km/h` : "—";
  const formatDuration = value => {
    const seconds = Number(value);
    if (value == null || value === "" || !Number.isFinite(seconds) || seconds < 0) return "—";
    return [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, Math.floor(seconds) % 60]
      .map(part => String(part).padStart(2, "0")).join(":");
  };
  const formatPowerConsumption = value => {
    const percent = Number(value);
    return Number.isFinite(percent) && percent > 0 ? `${percent}%` : null;
  };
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
      this._history = null;
      this._historyCursor = null;
    }
    setConfig(config) {
      if (!config.entity && !config.entry_id) {
        throw new Error("请配置车辆的最后行程缩略图实体");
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
    connectedCallback() {
      this.toggleAttribute("compact-popup", this._hasPopupTitle());
      if (this._config) this._render();
    }
    _hasPopupTitle() {
      // Browser Mod can wrap the card in HA elements with their own shadow roots.
      for (let node = this; node; node = node.assignedSlot || node.parentElement || node.getRootNode().host) {
        const name = node.localName;
        if (name === "browser-mod-popup" || name?.startsWith("browser-mod-popup-")) {
          return Boolean(node.title);
        }
      }
      return false;
    }
    disconnectedCallback() {
      this._listRequest = (this._listRequest || 0) + 1;
      this._request = (this._request || 0) + 1;
      if (this._map) { this._map.destroy(); this._map = null; }
      this._addressObserver?.disconnect();
      this._addressObserver = null;
      this._rendered = false;
    }
    async _render() {
      if (this._rendered || !this._hass) return;
      this._rendered = true;
      this.shadowRoot.innerHTML = `
        <style>
          :host {
            --niu-accent: var(--niu-trip-accent, var(--primary-color));
            --niu-surface: var(--niu-trip-surface, var(--ha-card-background, var(--card-background-color)));
            --niu-text: var(--niu-trip-text, var(--primary-text-color));
            --niu-muted: var(--niu-trip-muted, var(--secondary-text-color));
            --niu-outline: var(--niu-trip-outline, var(--divider-color));
            --niu-tint: color-mix(in srgb, var(--niu-accent) 8%, var(--niu-surface));
            --niu-list: var(--niu-trip-list, var(--niu-accent));
            --niu-distance: var(--niu-trip-distance, #168477);
            --niu-speed: var(--niu-trip-speed, #b9693f);
            --niu-duration: var(--niu-trip-duration, #6376a8);
            --niu-power: var(--niu-trip-power, #73864b);
            --niu-radius: var(--niu-trip-radius, 16px);
            display:block;
            min-width:0;
          }
          ha-card { display:block; padding:var(--niu-trip-padding, 12px); color:var(--niu-text); background:var(--niu-surface); border-radius:var(--niu-radius); box-shadow:none; border:0; }
          /* The popup already supplies top padding; do not stack a second inset. */
          :host([compact-popup]) { margin-block-start:var(--niu-trip-popup-top-offset, -8px); }
          :host([compact-popup]) ha-card { padding-block-start:var(--niu-trip-popup-top-padding, 0px); }
          .bar { display:flex; gap:8px; align-items:center; flex-wrap:wrap; }
          button { padding:7px 12px; max-width:100%; border-radius:var(--niu-radius); color:var(--niu-text); background:var(--niu-tint); border:1px solid var(--niu-outline); font:inherit; cursor:pointer; }
          button:focus-visible { outline:2px solid var(--niu-accent); outline-offset:-2px; }
          button:disabled { opacity:.45; cursor:default; }
          button:not(:disabled):hover { background:color-mix(in srgb,var(--niu-accent) 15%,var(--niu-surface)); }
          [hidden] { display:none !important; }
          #trips { display:grid; gap:8px; width:100%; max-height:clamp(110px,calc(100dvh - 218px),525px); overflow-y:auto; overscroll-behavior:contain; }
          #trips button { display:flex; align-items:center; width:100%; min-height:65px; padding:0; overflow:hidden; background:color-mix(in srgb, var(--niu-list) 10%, var(--niu-surface)); border-color:color-mix(in srgb, var(--niu-list) 23%, var(--niu-surface)); }
          #trips button:hover { background:color-mix(in srgb, var(--niu-list) 17%, var(--niu-surface)); }
          #trips .thumbnail {
            --thumbnail-size:clamp(64px,21vw,84px);
            position:relative;
            align-self:stretch;
            flex:0 0 var(--thumbnail-size);
            min-height:var(--thumbnail-size);
            background:var(--niu-tint);
          }
          #trips .thumbnail img { position:absolute; inset:0; width:100%; height:100%; object-fit:contain; }
          #trips .trip-label { flex:1; min-width:0; text-align:center; padding:8px 6px; }
          #trips span, #stats dd { min-width:0; overflow-wrap:anywhere; }
          #trips strong { display:block; font-size:13px; }
          #trips .metrics { display:flex; flex-wrap:wrap; justify-content:center; gap:4px; margin-top:4px; }
          #trips .power-row { display:block; margin-top:4px; }
          #trips small { color:var(--niu-text); padding:1px 6px; border-radius:999px; white-space:nowrap; background:color-mix(in srgb,var(--metric-color) 18%,var(--niu-surface)); }
          #trips .distance { --metric-color:var(--niu-list); }
          #trips .speed { --metric-color:var(--niu-speed); }
          #trips .duration { --metric-color:var(--niu-duration); }
          #trips .power, #stats .power { --metric-color:var(--niu-power); }
          #back { margin-bottom:8px; }
          #map { height:clamp(190px,38dvh,380px); width:100%; border-radius:var(--niu-radius); overflow:hidden; touch-action:none; overscroll-behavior:contain; }
          #status { font-size:12px; color:var(--niu-muted); margin:8px 0 0; }
          #status:empty { display:none; }
          #stats { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:8px; margin:10px 0 0; }
          #stats div { --metric-color:var(--niu-list); min-width:0; border-radius:var(--niu-radius); padding:8px 10px; background:color-mix(in srgb,var(--metric-color) 12%,var(--niu-surface)); }
          #stats .route-start { --metric-color:var(--niu-trip-start,#b45b85); }
          #stats .route-end { --metric-color:var(--niu-trip-end,#988326); }
          #stats .route-address dd {
            position:relative; white-space:nowrap;
            line-height:var(--niu-address-line-height, normal);
          }
          #stats .route-address dd.address-wrap { min-block-size:var(--niu-address-line-height); }
          #stats .route-address dd.address-wrap > span {
            position:absolute; inset-block-start:2px; inset-inline:0;
            display:-webkit-box; -webkit-box-orient:vertical; -webkit-line-clamp:2;
            white-space:normal; overflow-wrap:anywhere; overflow:hidden;
            line-height:var(--niu-address-wrap-line-height);
          }
          #stats .distance { --metric-color:var(--niu-distance); }
          #stats .speed { --metric-color:var(--niu-speed); }
          #stats .duration { --metric-color:var(--niu-duration); }
          #stats .duration:last-child { grid-column:1 / -1; }
          #stats dt { color:var(--niu-muted); font-size:12px; }
          #stats dd {
            margin:3px 0 0; font-weight:600;
            -webkit-text-size-adjust:100%; text-size-adjust:100%;
          }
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
      // CSS blocks page panning; touch events must reach AMap document listeners.
      this._element("map").addEventListener("wheel", event => event.stopPropagation(), {passive:true});
      this._element("prev").onclick = () => this._list(Math.max(0, this._page - 1));
      this._element("next").onclick = () => this._list(this._page + 1);
      this._element("back").onclick = () => {
        this._request = (this._request || 0) + 1;
        this._element("detail").hidden = true;
        this._element("list").hidden = false;
        this._status("");
      };
      if (this._config.mode === "latest") await this._detail(this._latest);
      else {
        this._history = null;
        this._historyCursor = null;
        await this._list(0);
      }
    }
    _element(id) { return this.shadowRoot.getElementById(id); }
    async _ensureMap(request, center) {
      const config = await this._hass.callWS({type:"niu/map_config", entry_id:this._entryId});
      if (!this.isConnected || request !== this._request) return false;
      // Accept legacy cards during migration. The integration settings take precedence.
      const {key, security} = config || this._config;
      if (!key || !security) {
        this._element("map").hidden = true;
        this._status("请在小牛电动车集成的选项中配置高德地图 Key 和安全密钥");
        return false;
      }
      const AMap = await loadAMap(key, security);
      if (!this.isConnected || request !== this._request) return false;
      if (!this._map) {
        this._AMap = AMap;
        this._map = new AMap.Map(this._element("map"), {viewMode:"2D", zoom:15, center, jogEnable:false});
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
    _time(value, timeOnly = false) {
      const time = Number(value);
      if (!Number.isFinite(time) || time <= 0) return "—";
      const date = new Date(time);
      const options = {timeZone:this._hass?.config?.time_zone, hourCycle:"h23"};
      return timeOnly ? date.toLocaleTimeString("zh-CN", options) : date.toLocaleString("zh-CN", options);
    }
    _addressLabel(value) {
      if (typeof value !== "string") return "地址未解析";
      let label = value.trim();
      // Strip balanced ASCII and full-width parentheses, from the innermost pair.
      let previous;
      do {
        previous = label;
        label = label.replace(/\([^()（）]*\)|（[^()（）]*）/g, "").trim();
      } while (label !== previous);
      return label || "地址未解析";
    }
    _fitAddresses() {
      const stats = this._element("stats");
      if (!stats.clientWidth) return;
      const reference = stats.querySelector(".distance dd");
      if (!reference) return;
      const lineHeight = reference.getBoundingClientRect().height;
      if (!lineHeight) return;
      const normal = parseFloat(getComputedStyle(reference).fontSize);
      if (!Number.isFinite(normal)) return;
      const padding = parseFloat(getComputedStyle(reference.parentElement).paddingBlockEnd) || 0;
      const wrapLineHeight = (lineHeight + Math.max(0, padding - 2)) / 2;
      stats.style.setProperty("--niu-address-line-height", `${lineHeight}px`);
      stats.style.setProperty("--niu-address-wrap-line-height", `${wrapLineHeight}px`);
      for (const value of stats.querySelectorAll(".route-address dd")) {
        const label = value.firstElementChild;
        value.classList.remove("address-wrap");
        // Use the actual size of a regular statistic, not the address span's inherited size.
        value.style.fontSize = `${normal}px`;
        label.style.fontSize = `${normal}px`;
        if (value.scrollWidth <= value.clientWidth) continue;
        const reduced = Math.max(normal - 1, Math.min(normal, 12));
        label.style.fontSize = `${reduced}px`;
        if (value.scrollWidth <= value.clientWidth) continue;
        label.style.fontSize = `${Math.min(reduced, wrapLineHeight)}px`;
        value.classList.add("address-wrap");
      }
    }
    _stats(track) {
      const facts = [
        ["time", "开始时间", this._time(track?.startTime)],
        ["time", "结束时间", this._time(track?.endTime)],
        ["route-start", "起点位置", track?.start_address || "地址未解析"],
        ["route-end", "终点位置", track?.end_address || "地址未解析"],
        ["distance", "行驶距离", formatDistance(track?.distance)],
        ["speed", "平均速度", formatSpeed(track?.avespeed)],
        ["duration", "骑行时长", formatDuration(track?.ridingtime)]
      ];
      const power = formatPowerConsumption(track?.power_consumption);
      if (power) facts.push(["power", "耗电量", power]);
      const stats = this._element("stats");
      stats.replaceChildren();
      for (const [metric, label, value] of facts) {
        const box = document.createElement("div");
        box.className = metric;
        const title = document.createElement("dt");
        const data = document.createElement("dd");
        title.textContent = label;
        if (metric === "route-start" || metric === "route-end") {
          box.classList.add("route-address");
          data.title = value;
          const label = document.createElement("span");
          label.textContent = this._addressLabel(value);
          data.appendChild(label);
        } else {
          data.textContent = value;
        }
        box.append(title, data);
        stats.appendChild(box);
      }
      this._fitAddresses();
      if (!this._addressObserver) {
        let lastWidth;
        this._addressObserver = new ResizeObserver(([entry]) => {
          const width = entry.contentRect.width;
          if (width === lastWidth) return;
          lastWidth = width;
          this._fitAddresses();
        });
        this._addressObserver.observe(stats);
      }
    }
    _status(message) { const el=this.shadowRoot.getElementById("status"); if(el) el.textContent=message; }
    async _list(page) {
      if (!this._hass) return this._status("Home Assistant 尚未连接");
      const request = this._listRequest = (this._listRequest || 0) + 1;
      this._request = (this._request || 0) + 1;
      this._element("list").hidden = false;
      this._element("detail").hidden = true;
      this._element("prev").disabled = true;
      this._element("next").disabled = true;
      this._status("正在读取行程列表…");
      try {
        const start = page * PAGE_SIZE;
        const listCloud = index => this._hass.callWS({
          type:"niu/tracks", entry_id:this._entryId, index, page_size:CLOUD_PAGE_SIZE
        });
        if (this._history === null) {
          const recent = this._latest?.recent_trips ?? await listCloud("0");
          if (request !== this._listRequest || !this.isConnected) return;
          this._history = [...recent];
          const cursor = recent.at(-1)?.id;
          this._historyCursor = recent.length >= CLOUD_PAGE_SIZE && cursor !== "0" ? cursor : null;
        }
        if (start >= this._history.length && this._historyCursor) {
          const cursor = this._historyCursor;
          const earlier = await listCloud(cursor);
          if (request !== this._listRequest || !this.isConnected) return;
          const next = earlier.at(-1)?.id;
          this._historyCursor = earlier.length >= CLOUD_PAGE_SIZE && next !== cursor ? next : null;
          const known = new Set(this._history.map(trip => trip.trackId));
          this._history.push(...earlier.filter(trip => !known.has(trip.trackId)));
        }
        const tracks = this._history.slice(start, start + PAGE_SIZE);
        this._page = page;
        this._element("prev").disabled = page === 0;
        this._element("next").disabled = this._history.length <= start + PAGE_SIZE && !this._historyCursor;
        this._tracks = tracks;
        const select = this.shadowRoot.getElementById("trips");
        select.replaceChildren();
        select.scrollTop = 0;
        tracks.forEach(t => {
          const opt=document.createElement("button");
          opt.type="button"; opt.onclick=() => this._detail(t);
          const dt = `${this._time(t.startTime)} → ${this._time(t.endTime, true)}`;
          if (t.track_thumb) {
            try {
              const url = new URL(t.track_thumb, window.location.href);
              if (["https:", "http:"].includes(url.protocol)) {
                const thumbnail = document.createElement("div");
                thumbnail.className = "thumbnail";
                const image = document.createElement("img");
                image.src=url.href; image.alt="行程缩略图"; image.loading="lazy";
                image.referrerPolicy="no-referrer"; image.onerror=() => thumbnail.remove();
                thumbnail.appendChild(image);
                opt.appendChild(thumbnail);
              }
            } catch (_) { /* Keep the trip selectable if its thumbnail URL is invalid. */ }
          }
          const label = document.createElement("span");
          label.className = "trip-label";
          const time = document.createElement("strong");
          const metrics = document.createElement("span");
          metrics.className = "metrics";
          time.textContent = dt;
          for (const [metric, title, value] of [
            ["distance", "行驶距离", formatDistance(t.distance)],
            ["speed", "平均速度", formatSpeed(t.avespeed)],
            ["duration", "骑行时长", formatDuration(t.ridingtime)]
          ]) {
            const badge = document.createElement("small");
            badge.className = metric;
            badge.title = title;
            badge.textContent = value;
            metrics.appendChild(badge);
          }
          label.append(time, metrics);
          const power = formatPowerConsumption(t.power_consumption);
          if (power) {
            const row = document.createElement("span");
            row.className = "power-row";
            const badge = document.createElement("small");
            badge.className = "power";
            badge.textContent = `耗电量 ${power}`;
            row.appendChild(badge);
            label.appendChild(row);
          }
          opt.appendChild(label);
          select.appendChild(opt);
        });
        this._status(tracks.length ? "" : "没有更多骑行记录");
      } catch(e) {
        if (request !== this._listRequest || !this.isConnected) return;
        this._element("prev").disabled = this._page === 0;
        this._element("next").disabled = this._history === null ||
          (this._history.length <= (this._page + 1) * PAGE_SIZE && !this._historyCursor);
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
        track.start_address = result.start_address || track.start_address;
        track.end_address = result.end_address || track.end_address;
        this._stats(track);
        const path = result.points.map(([lng,lat]) => this._config.coordinates === "wgs84"
          ? gpsToGcj(lng,lat) : [lng,lat]);
        if (path.length < 2) return this._status("轨迹点不足，无法绘制路线");
        this._element("map").hidden = false;
        if (!await this._ensureMap(request, path[0])) return;
        if (request !== this._request || !this.isConnected) return;
        this._line=new this._AMap.Polyline({
          path, strokeColor:getComputedStyle(this._element("map")).getPropertyValue("--niu-trip-accent").trim() || "#1677ff", strokeWeight:5,
          strokeOpacity:.9, lineJoin:"round", lineCap:"round"
        });
        const marker = (position, title, color) => new this._AMap.Marker({
          position, title, anchor:"bottom-center",
          label:{content:title, direction:"top"},
          content:`<svg xmlns="http://www.w3.org/2000/svg" width="22" height="28" viewBox="0 0 22 28" style="display:block" aria-hidden="true">
            <path d="M11 27C9 23 1 17 1 11a10 10 0 0 1 20 0c0 6-8 12-10 16Z" fill="${color}" stroke="white" stroke-width="2" stroke-linejoin="round"/>
          </svg>`
        });
        this._markers = [
          marker(path[0], "起点", "#1d1d1d"),
          marker(path[path.length - 1], "终点", "#e60023")
        ];
        this._map.add([this._line,...this._markers]);
        // Endpoint pins and labels extend above the fitted polyline.
        this._map.setFitView([this._line], false, [64, 32, 32, 32]);
        this._status("");
      } catch(e) {
        if (request !== this._request || !this.isConnected) return;
        this._element("map").hidden = true;
        this._status(e?.code === "not_ready" ? "轨迹尚未同步，将在下次更新时重试" : "轨迹地图加载失败");
      }
    }
  }
  if (!customElements.get("niu-track-map")) customElements.define("niu-track-map",NiuTrackMap);
  window.customCards=window.customCards||[];
  window.customCards.push({type:"niu-track-map",name:"小牛真实轨迹地图",description:"小牛云端 GPS 轨迹与高德地图"});
})();
