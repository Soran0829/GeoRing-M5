(() => {
  "use strict";

  // Default view: Tokyo Station until GPS fix or PC geolocation updates it
  const DEFAULT_CENTER = [35.681236, 139.767125];

  const osmLayer = L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxNativeZoom: 19,
    maxZoom: 22,
    attribution: "&copy; OpenStreetMap contributors",
  });

  const gsiStdLayer = L.tileLayer("https://cyberjapandata.gsi.go.jp/xyz/std/{z}/{x}/{y}.png", {
    maxNativeZoom: 18,
    maxZoom: 22,
    attribution: "&copy; 国土地理院",
  });

  const gsiPhotoLayer = L.tileLayer(
    "https://cyberjapandata.gsi.go.jp/xyz/seamlessphoto/{z}/{x}/{y}.jpg",
    {
      maxNativeZoom: 18,
      maxZoom: 22,
      attribution: "&copy; 国土地理院",
    }
  );

  const satelliteLayer = L.tileLayer(
    "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
    {
      maxNativeZoom: 17,
      maxZoom: 22,
      attribution: "Tiles &copy; Esri",
    }
  );

  const map = L.map("map", {
    center: DEFAULT_CENTER,
    zoom: 17,
    maxZoom: 22,
    layers: [osmLayer],
  });

  L.control
    .layers({
      "標準地図 (OSM)": osmLayer,
      "地理院地図 (標準)": gsiStdLayer,
      "地理院 航空写真 (日本)": gsiPhotoLayer,
      "Esri 航空写真": satelliteLayer,
    })
    .addTo(map);

  // Auth token helper (automatically used when GEORING_API_TOKEN is enabled on server)
  const urlParams = new URLSearchParams(location.search);
  let apiToken = urlParams.get("token") || localStorage.getItem("georing_api_token") || "";
  if (urlParams.get("token")) {
    localStorage.setItem("georing_api_token", apiToken);
  }

  function apiFetch(path, options = {}) {
    const headers = new Headers(options.headers || {});
    if (apiToken) {
      headers.set("Authorization", `Bearer ${apiToken}`);
    }
    return fetch(path, { ...options, headers });
  }

  // State
  let uiWs = null;
  let interactionMode = "zone"; // "zone" | "simulate"
  let zones = [];
  let latestDevice = null;
  let detectedServerIps = [];
  let activePublicUrl = null;
  let hasCenteredOnDevice = false;
  let lastBeepAt = 0;

  // Map layers
  const zoneLayers = new Map();
  let previewCircle = null;
  let previewMarker = null;
  let deviceMarker = null;
  let trackPolyline = L.polyline([], {
    color: "#2563eb",
    weight: 4,
    opacity: 0.85,
  }).addTo(map);

  // DOM elements
  const m5StatusBadge = document.getElementById("m5StatusBadge");
  const wsUiBadge = document.getElementById("wsUiBadge");
  const serverIpList = document.getElementById("serverIpList");
  const sosBanner = document.getElementById("sosBanner");
  const sosDetail = document.getElementById("sosDetail");
  const clearSosBtn = document.getElementById("clearSosBtn");
  const alertBanner = document.getElementById("alertBanner");
  const alertTitle = document.getElementById("alertTitle");
  const alertDetail = document.getElementById("alertDetail");
  const showQrBtn = document.getElementById("showQrBtn");
  const qrModalBackdrop = document.getElementById("qrModalBackdrop");
  const closeQrBtn = document.getElementById("closeQrBtn");
  const qrUrlInput = document.getElementById("qrUrlInput");
  const qrCodeBox = document.getElementById("qrCodeBox");
  const qrPayloadPreview = document.getElementById("qrPayloadPreview");
  const simSosBtn = document.getElementById("simSosBtn");
  const lastSeenText = document.getElementById("lastSeenText");
  const metricFix = document.getElementById("metricFix");
  const metricDist = document.getElementById("metricDist");
  const metricLat = document.getElementById("metricLat");
  const metricLon = document.getElementById("metricLon");
  const metricSpeedHdop = document.getElementById("metricSpeedHdop");
  const metricBatteryUart = document.getElementById("metricBatteryUart");

  const buzzerTestBtn = document.getElementById("buzzerTestBtn");
  const muteToggleBtn = document.getElementById("muteToggleBtn");
  const modePickZoneBtn = document.getElementById("modePickZoneBtn");
  const modeSimBtn = document.getElementById("modeSimBtn");
  const modeHintText = document.getElementById("modeHintText");
  const mapFloatingBanner = document.getElementById("mapFloatingBanner");

  const zoneForm = document.getElementById("zoneForm");
  const zoneNameInput = document.getElementById("zoneNameInput");
  const zoneModeSelect = document.getElementById("zoneModeSelect");
  const zoneLatInput = document.getElementById("zoneLatInput");
  const zoneLonInput = document.getElementById("zoneLonInput");
  const zoneRadiusRange = document.getElementById("zoneRadiusRange");
  const zoneRadiusInput = document.getElementById("zoneRadiusInput");
  const radiusValueLabel = document.getElementById("radiusValueLabel");
  const zoneListEl = document.getElementById("zoneList");
  const zoneCountBadge = document.getElementById("zoneCountBadge");

  const autoFollowCheck = document.getElementById("autoFollowCheck");
  const pcBeepCheck = document.getElementById("pcBeepCheck");
  const locatePcBtn = document.getElementById("locatePcBtn");
  const clearTrackBtn = document.getElementById("clearTrackBtn");
  const toastEl = document.getElementById("toast");

  let toastTimer = null;
  function showToast(msg) {
    toastEl.textContent = msg;
    toastEl.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastEl.classList.add("hidden"), 2600);
  }

  function playBrowserBeep() {
    if (!pcBeepCheck.checked) return;
    const now = Date.now();
    if (now - lastBeepAt < 1200) return;
    lastBeepAt = now;
    try {
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.value = 1800;
      gain.gain.value = 0.12;
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start();
      osc.stop(ctx.currentTime + 0.18);
    } catch (_) {}
  }

  function setInteractionMode(mode) {
    interactionMode = mode;
    modePickZoneBtn.classList.toggle("active", mode === "zone");
    modeSimBtn.classList.toggle("active", mode === "simulate");

    if (mode === "zone") {
      modeHintText.textContent =
        "地図上をクリックすると中心座標が自動入力され、青いプレビュー円が表示されます。";
      mapFloatingBanner.classList.add("hidden");
    } else {
      modeHintText.textContent =
        "地図上をクリックすると仮想M5Stackをその座標へ移動させ、範囲判定をテストできます。";
      mapFloatingBanner.textContent = "仮想GPS移動テスト中：地図をクリックして移動";
      mapFloatingBanner.classList.remove("hidden");
    }
  }

  modePickZoneBtn.addEventListener("click", () => setInteractionMode("zone"));
  modeSimBtn.addEventListener("click", () => setInteractionMode("simulate"));

  function updatePreviewCircle() {
    const lat = parseFloat(zoneLatInput.value);
    const lon = parseFloat(zoneLonInput.value);
    const radius = parseFloat(zoneRadiusInput.value) || 20;
    radiusValueLabel.textContent = `${Math.round(radius)} m`;

    if (Number.isNaN(lat) || Number.isNaN(lon)) return;

    if (!previewCircle) {
      previewCircle = L.circle([lat, lon], {
        radius,
        color: "#2563eb",
        weight: 2,
        dashArray: "6 6",
        fillColor: "#3b82f6",
        fillOpacity: 0.14,
      }).addTo(map);
      previewMarker = L.circleMarker([lat, lon], {
        radius: 5,
        color: "#1d4ed8",
        fillColor: "#ffffff",
        fillOpacity: 1,
        weight: 2,
      }).addTo(map);
    } else {
      previewCircle.setLatLng([lat, lon]).setRadius(radius);
      previewMarker.setLatLng([lat, lon]);
    }
  }

  function clearPreviewCircle() {
    if (previewCircle) {
      map.removeLayer(previewCircle);
      previewCircle = null;
    }
    if (previewMarker) {
      map.removeLayer(previewMarker);
      previewMarker = null;
    }
  }

  zoneRadiusRange.addEventListener("input", () => {
    zoneRadiusInput.value = zoneRadiusRange.value;
    updatePreviewCircle();
  });

  zoneRadiusInput.addEventListener("input", () => {
    const val = parseFloat(zoneRadiusInput.value);
    if (!Number.isNaN(val)) {
      zoneRadiusRange.value = Math.min(500, Math.max(5, val));
    }
    updatePreviewCircle();
  });

  zoneLatInput.addEventListener("input", updatePreviewCircle);
  zoneLonInput.addEventListener("input", updatePreviewCircle);

  map.on("click", async (ev) => {
    const { lat, lng } = ev.latlng;
    if (interactionMode === "zone") {
      zoneLatInput.value = lat.toFixed(6);
      zoneLonInput.value = lng.toFixed(6);
      if (!zoneNameInput.value.trim()) {
        zoneNameInput.value = `エリア ${zones.length + 1}`;
      }
      updatePreviewCircle();
    } else {
      try {
        await apiFetch("/api/simulate/position", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ lat, lon: lng }),
        });
      } catch (err) {
        showToast("仮想位置の送信に失敗しました");
      }
    }
  });

  // Form submit: Create circular zone
  zoneForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const name = zoneNameInput.value.trim();
    const mode = zoneModeSelect.value || "enter";
    const lat = parseFloat(zoneLatInput.value);
    const lon = parseFloat(zoneLonInput.value);
    const radius_m = parseFloat(zoneRadiusInput.value);

    if (!name || Number.isNaN(lat) || Number.isNaN(lon) || Number.isNaN(radius_m)) {
      showToast("エリア名・座標・半径を正しく入力してください");
      return;
    }

    try {
      const res = await apiFetch("/api/zones", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, lat, lon, radius_m, enabled: true, mode }),
      });
      if (!res.ok) throw new Error("Failed");
      zoneNameInput.value = "";
      clearPreviewCircle();
      showToast(`「${name}」(${mode === "exit" ? "離脱" : "侵入"}) を登録しM5へ同期しました`);
    } catch (_) {
      showToast("エリア登録に失敗しました");
    }
  });

  // Clear SOS
  clearSosBtn.addEventListener("click", async () => {
    try {
      await apiFetch("/api/sos/clear", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      showToast("SOSアラートを解除しました");
    } catch (_) {
      showToast("SOS解除に失敗しました");
    }
  });

  // Simulate SOS test
  simSosBtn.addEventListener("click", async () => {
    try {
      await apiFetch("/api/simulate/sos", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reason: "fall", peak_g: 3.4 }),
      });
      showToast("テスト用の転倒SOSを発報しました");
    } catch (_) {
      showToast("SOSテスト送信に失敗しました");
    }
  });

  // QR Code modal for one-tap Android pairing
  function suggestQrBaseUrl() {
    if (activePublicUrl) return activePublicUrl;
    if (location.protocol === "https:") return location.origin;
    if (detectedServerIps.includes("192.168.137.1")) return "http://192.168.137.1:8000";
    if (detectedServerIps.length > 0) return `http://${detectedServerIps[0]}:8000`;
    return location.origin;
  }

  function renderQrModalCode() {
    const baseUrl = qrUrlInput.value.trim();
    const payload = JSON.stringify({ url: baseUrl, token: apiToken || "" });
    qrPayloadPreview.textContent = payload;
    qrCodeBox.innerHTML = "";
    if (typeof window.QRCode === "function") {
      new window.QRCode(qrCodeBox, {
        text: payload,
        width: 200,
        height: 200,
        correctLevel: window.QRCode.CorrectLevel.M,
      });
    } else {
      qrCodeBox.textContent = "QRライブラリ読み込み待機中（オフライン時は下の文字列を手動入力してください）";
    }
  }

  showQrBtn.addEventListener("click", () => {
    qrUrlInput.value = suggestQrBaseUrl();
    renderQrModalCode();
    qrModalBackdrop.classList.remove("hidden");
  });

  closeQrBtn.addEventListener("click", () => qrModalBackdrop.classList.add("hidden"));
  qrModalBackdrop.addEventListener("click", (ev) => {
    if (ev.target === qrModalBackdrop) qrModalBackdrop.classList.add("hidden");
  });
  qrUrlInput.addEventListener("input", renderQrModalCode);

  // Remote buzzer test
  buzzerTestBtn.addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/buzzer/test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ freq: 4000, duration_ms: 400 }),
      });
      const data = await res.json();
      if (data.sent) {
        showToast("M5Stackへブザー鳴動コマンドを送信しました");
      } else {
        showToast("M5Stackが未接続のため送信できませんでした");
      }
    } catch (_) {
      showToast("ブザー送信エラー");
    }
  });

  // Remote mute toggle
  muteToggleBtn.addEventListener("click", async () => {
    const nextMuted = !(latestDevice && latestDevice.muted);
    try {
      await apiFetch("/api/buzzer/mute", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ muted: nextMuted }),
      });
      showToast(nextMuted ? "M5ブザーをミュートに設定しました" : "M5ブザーのミュートを解除しました");
    } catch (_) {
      showToast("ミュート設定エラー");
    }
  });

  // Locate PC via browser Geolocation API
  locatePcBtn.addEventListener("click", () => {
    if (!navigator.geolocation) {
      showToast("このブラウザでは位置情報取得が利用できません");
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        map.setView([pos.coords.latitude, pos.coords.longitude], 18);
        showToast("現在地付近へ移動しました");
      },
      () => showToast("位置情報の取得が許可されませんでした"),
      { enableHighAccuracy: true, timeout: 6000 }
    );
  });

  // Clear track history
  clearTrackBtn.addEventListener("click", async () => {
    if (!confirm("保存されているGPS移動軌跡をすべてクリアしますか？")) return;
    try {
      await apiFetch("/api/history", { method: "DELETE" });
      trackPolyline.setLatLngs([]);
      showToast("軌跡をクリアしました");
    } catch (_) {
      showToast("クリアに失敗しました");
    }
  });

  function renderServerIps(ips) {
    detectedServerIps = ips || [];
    if (!ips || ips.length === 0) {
      serverIpList.innerHTML = `<span class="ip-chip">localhost:8000</span>`;
      return;
    }
    const chips = ips.map((ip) => {
      const isHotspot = ip === "192.168.137.1";
      const tag = isHotspot ? " (ホットスポット)" : "";
      return `<span class="ip-chip ${isHotspot ? "hotspot" : ""}">${ip}:8000${tag}</span>`;
    });
    if (activePublicUrl) {
      chips.unshift(`<span class="ip-chip hotspot">${escapeHtml(activePublicUrl)} (公開HTTPS)</span>`);
    }
    serverIpList.innerHTML = chips.join("");
  }

  function renderZones() {
    zoneCountBadge.textContent = `${zones.length}件`;
    const matchedSet = new Set((latestDevice && latestDevice.matched_zone_ids) || []);

    // Clear old leaflet circles
    for (const layer of zoneLayers.values()) {
      map.removeLayer(layer);
    }
    zoneLayers.clear();

    if (zones.length === 0) {
      zoneListEl.innerHTML =
        `<p class="empty-note">まだ範囲が登録されていません。地図をクリックして追加してください。</p>`;
      return;
    }

    zones.forEach((z) => {
      const isMatched = matchedSet.has(z.id);
      const isExit = z.mode === "exit";
      const color = !z.enabled ? "#9ca3af" : isMatched ? "#dc2626" : isExit ? "#16a34a" : "#2563eb";
      const modeLabel = isExit ? "離脱警告" : "侵入警告";
      const circle = L.circle([z.lat, z.lon], {
        radius: z.radius_m,
        color,
        weight: isMatched ? 3 : 2,
        dashArray: isExit ? "8 6" : null,
        fillColor: color,
        fillOpacity: !z.enabled ? 0.06 : isMatched ? 0.28 : 0.14,
      })
        .bindTooltip(`[${modeLabel}] ${escapeHtml(z.name)} (半径 ${z.radius_m}m)`, { direction: "top" })
        .addTo(map);
      zoneLayers.set(z.id, circle);
    });

    zoneListEl.innerHTML = zones
      .map((z) => {
        const isMatched = matchedSet.has(z.id);
        const isExit = z.mode === "exit";
        const modePill = isExit
          ? `<span class="pill pill-exit">離脱</span>`
          : `<span class="pill">侵入</span>`;
        return `
          <div class="zone-item ${isMatched ? "matched" : ""}" data-id="${z.id}">
            <div class="zone-item-header">
              <span class="zone-item-title">${modePill} ${escapeHtml(z.name)} (${Math.round(z.radius_m)}m)</span>
              <span class="pill ${z.enabled ? "" : "pill-muted"}">${z.enabled ? "有効" : "停止中"}</span>
            </div>
            <div class="zone-item-meta">${z.lat.toFixed(6)}, ${z.lon.toFixed(6)}</div>
            <div class="zone-item-actions">
              <button class="btn btn-outline js-focus-zone" data-id="${z.id}">表示</button>
              <button class="btn btn-outline js-toggle-zone" data-id="${z.id}">
                ${z.enabled ? "無効化" : "有効化"}
              </button>
              <button class="btn btn-danger js-delete-zone" data-id="${z.id}">削除</button>
            </div>
          </div>
        `;
      })
      .join("");

    zoneListEl.querySelectorAll(".js-focus-zone").forEach((btn) => {
      btn.addEventListener("click", () => {
        const z = zones.find((item) => item.id === Number(btn.dataset.id));
        if (z) map.setView([z.lat, z.lon], 18);
      });
    });

    zoneListEl.querySelectorAll(".js-toggle-zone").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const z = zones.find((item) => item.id === Number(btn.dataset.id));
        if (!z) return;
        await apiFetch(`/api/zones/${z.id}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ enabled: !z.enabled }),
        });
      });
    });

    zoneListEl.querySelectorAll(".js-delete-zone").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = Number(btn.dataset.id);
        await apiFetch(`/api/zones/${id}`, { method: "DELETE" });
        showToast("エリアを削除しました");
      });
    });
  }

  function renderDevice(device, appendToTrack = false) {
    latestDevice = device;

    if (device.connected) {
      m5StatusBadge.textContent = "M5 オンライン";
      m5StatusBadge.className = "badge badge-online";
    } else if (device.simulated) {
      m5StatusBadge.textContent = "シミュレーター";
      m5StatusBadge.className = "badge badge-sim";
    } else {
      m5StatusBadge.textContent = "M5 未接続";
      m5StatusBadge.className = "badge badge-offline";
    }

    muteToggleBtn.textContent = device.muted ? "M5ミュート: ON" : "M5ミュート: OFF";

    if (device.last_seen_at) {
      const dt = new Date(device.last_seen_at);
      lastSeenText.textContent = dt.toLocaleTimeString("ja-JP");
    }

    metricFix.textContent = device.fix
      ? `測位OK (${device.sats}衛星)`
      : `探索中 (${device.sats || 0}衛星)`;
    metricLat.textContent = device.lat != null ? device.lat.toFixed(6) : "--";
    metricLon.textContent = device.lon != null ? device.lon.toFixed(6) : "--";
    metricSpeedHdop.textContent = `${(device.speed_kmh ?? 0).toFixed(1)} km/h / ${
      device.hdop != null ? device.hdop.toFixed(1) : "--"
    }`;

    const bat = device.battery != null ? `${device.battery}%` : "--";
    const pwr = device.power_save ? "省電力" : (device.uart || "--");
    metricBatteryUart.textContent = `${bat} / ${pwr}`;

    if (device.nearest_distance_m != null) {
      metricDist.textContent = `${device.nearest_distance_m.toFixed(1)} m`;
    } else {
      metricDist.textContent = "-- m";
    }

    if (device.sos_active) {
      sosBanner.classList.remove("hidden");
      const gText = device.sos_peak_g ? ` (最大 ${device.sos_peak_g}G)` : "";
      sosDetail.textContent = `${device.device_id} で転倒・衝撃を検知しました${gText}`;
      playBrowserBeep();
    } else {
      sosBanner.classList.add("hidden");
    }

    if (device.in_zone) {
      alertBanner.classList.remove("hidden");
      const isExitAlert = device.triggered_mode === "exit";
      alertTitle.textContent = isExitAlert
        ? "安全圏から離脱中（ブザー鳴動）"
        : "範囲内に侵入中（ブザー鳴動）";
      alertDetail.textContent = device.nearest_zone_name
        ? `対象: ${device.nearest_zone_name}（中心から ${device.nearest_distance_m?.toFixed(1)} m）`
        : "設定した円形エリアの警告条件に一致しています";
      playBrowserBeep();
    } else {
      alertBanner.classList.add("hidden");
    }

    if (device.fix && device.lat != null && device.lon != null) {
      const latlng = [device.lat, device.lon];
      const markerColor = device.in_zone ? "#dc2626" : "#2563eb";
      if (!deviceMarker) {
        deviceMarker = L.circleMarker(latlng, {
          radius: 9,
          color: "#ffffff",
          weight: 3,
          fillColor: markerColor,
          fillOpacity: 1,
        })
          .bindTooltip(escapeHtml(device.device_id || "M5StickC Plus2"))
          .addTo(map);
      } else {
        deviceMarker.setLatLng(latlng).setStyle({ fillColor: markerColor });
      }

      if (appendToTrack) {
        trackPolyline.addLatLng(latlng);
      }

      if (autoFollowCheck.checked || !hasCenteredOnDevice) {
        map.panTo(latlng, { animate: true });
        hasCenteredOnDevice = true;
      }
    }

    renderZones();
  }

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function connectUiWebSocket() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const tokenQuery = apiToken ? `?token=${encodeURIComponent(apiToken)}` : "";
    const url = `${proto}//${location.host}/ws/ui${tokenQuery}`;
    uiWs = new WebSocket(url);

    uiWs.onopen = () => {
      wsUiBadge.textContent = "リアルタイム同期中";
      wsUiBadge.className = "pill";
    };

    uiWs.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data);
        if (msg.type === "snapshot") {
          activePublicUrl = msg.public_url || null;
          renderServerIps(msg.server_ips);
          zones = msg.zones || [];
          const historyLatLngs = (msg.history || []).map((p) => [p.lat, p.lon]);
          trackPolyline.setLatLngs(historyLatLngs);
          renderDevice(msg.device, false);
          if (zones.length > 0 && !(msg.device && msg.device.fix)) {
            map.setView([zones[0].lat, zones[0].lon], 17);
          }
        } else if (msg.type === "zones") {
          zones = msg.zones || [];
          renderZones();
        } else if (msg.type === "position") {
          renderDevice(msg.device, Boolean(msg.point));
        } else if (msg.type === "device") {
          renderDevice(msg.device, false);
        } else if (msg.type === "zone_alert") {
          const verb =
            msg.event === "exit_breach" ? "から離脱" :
            msg.event === "cleared" ? "の警告解除" : "へ侵入";
          showToast(`[アラート] ${msg.zone_name} ${verb}`);
        } else if (msg.type === "sos_alert") {
          if (msg.active) {
            showToast(`【緊急SOS】${msg.device_id} で転倒・衝撃検知 (${msg.peak_g}G)`);
            playBrowserBeep();
          } else {
            showToast("SOSアラートが解除されました");
          }
        } else if (msg.type === "history_cleared") {
          trackPolyline.setLatLngs([]);
        }
      } catch (_) {}
    };

    uiWs.onclose = (ev) => {
      if (ev.code === 4401) {
        wsUiBadge.textContent = "トークン認証が必要";
        wsUiBadge.className = "pill pill-muted";
        const entered = prompt("サーバーの API トークンを入力してください:");
        if (entered !== null && entered.trim()) {
          apiToken = entered.trim();
          localStorage.setItem("georing_api_token", apiToken);
          connectUiWebSocket();
        }
        return;
      }
      wsUiBadge.textContent = "再接続中...";
      wsUiBadge.className = "pill pill-muted";
      setTimeout(connectUiWebSocket, 2000);
    };
  }

  connectUiWebSocket();
})();
