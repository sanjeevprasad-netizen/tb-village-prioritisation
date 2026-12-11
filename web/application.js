/* The village map and follow-up list. Section 12.
 *
 * Plain JavaScript and Leaflet, no build step: the page is served as written, which keeps what
 * runs in the browser the same as what is in the repository.
 *
 * The map and the list are two views of one filtered set. Whenever the filters change, the list
 * is fetched once and the map dims whatever is not in it, so the two can never show different
 * answers to the same question.
 */

"use strict";

const BAND_COLOURS = {
  LOW: "#fee8c8",
  MODERATE: "#fdbb84",
  HIGH: "#ef6548",
  CRITICAL: "#990000",
  INSUFFICIENT_DATA: "#bdbdbd",
};
const BAND_ORDER = ["CRITICAL", "HIGH", "MODERATE", "LOW", "INSUFFICIENT_DATA"];
const BAND_LABELS = {
  LOW: "Low", MODERATE: "Moderate", HIGH: "High", CRITICAL: "Critical",
  INSUFFICIENT_DATA: "Needs data",
};
const HOTSPOT_OUTLINE = "#1f3a93";
// Three line weights for the three confidence levels, so the strength of the evidence is visible.
const HOTSPOT_WEIGHTS = { HOT_99: 4, HOT_95: 3, HOT_90: 2 };

const state = {
  summary: null,
  villagesByIdentifier: new Map(),
  villageLayers: new Map(),
  visibleIdentifiers: new Set(),
  selectedIdentifier: null,
  map: null,
  villageLayerGroup: null,
  hotspotLayerGroup: null,
  clusterLayerGroup: null,
};

/* --- helpers ------------------------------------------------------------------------------- */

function element(id) {
  return document.getElementById(id);
}

async function fetchJson(path) {
  const response = await fetch(path);
  if (!response.ok) {
    const detail = await response.json().catch(() => ({}));
    throw new Error(detail.detail || `Request to ${path} failed (${response.status})`);
  }
  return response.json();
}

function currentFilterParameters() {
  const parameters = new URLSearchParams();
  const district = element("district-select").value;
  const block = element("block-select").value;
  const search = element("search-box").value.trim();
  const minimumScore = Number(element("minimum-score").value);

  if (district) parameters.set("district", district);
  if (block) parameters.set("block", block);
  if (search) parameters.set("search", search);
  if (minimumScore > 0) parameters.set("minimum_score", String(minimumScore));
  if (element("stale-only").checked) parameters.set("stale_only", "true");
  if (element("hotspot-only").checked) parameters.set("hotspot_only", "true");
  if (element("insufficient-only").checked) parameters.set("insufficient_data_only", "true");

  document.querySelectorAll(".band-checkbox:checked").forEach((checkbox) => {
    parameters.append("band", checkbox.value);
  });

  const [sortBy, sortDirection] = element("sort-select").value.split(":");
  parameters.set("sort_by", sortBy);
  parameters.set("sort_direction", sortDirection);
  return parameters;
}

/* --- the map ------------------------------------------------------------------------------- */

function buildMap(summary) {
  const [west, south, east, north] = summary.map_extent;
  const extent = L.latLngBounds([south, west], [north, east]);
  // Ten per cent of padding, so a village on the edge is not pinned against the frame.
  const paddedExtent = extent.pad(0.1);

  const map = L.map("map", {
    maxBounds: paddedExtent,
    // At 1 the map refuses to be dragged outside the study area rather than springing back.
    maxBoundsViscosity: 1,
    zoomControl: true,
  });
  map.fitBounds(extent);
  // Whatever zoom fits the study area becomes the furthest out anyone can go, so tiles are only
  // ever requested for this area.
  map.setMinZoom(map.getBoundsZoom(extent));

  L.tileLayer(summary.tile_url, {
    attribution: summary.tile_attribution,
    bounds: paddedExtent,
    maxZoom: 16,
  }).addTo(map);

  state.map = map;
  return map;
}

function styleForVillage(properties) {
  return {
    className: "village-shape",
    color: properties.risk_band === "INSUFFICIENT_DATA" ? "#7a7a7a" : "#6b6b6b",
    weight: 1,
    dashArray: properties.risk_band === "INSUFFICIENT_DATA" ? "4 3" : null,
    fillColor: BAND_COLOURS[properties.risk_band] || "#cccccc",
    fillOpacity: 0.65,
  };
}

async function drawBoundaries(map) {
  const boundaries = await fetchJson("/api/map/boundaries");
  L.geoJSON(boundaries, {
    interactive: false,
    style: (feature) =>
      feature.properties.boundary_kind === "district"
        ? { color: "#333333", weight: 3, fill: false }
        : { color: "#777777", weight: 1, fill: false },
  }).addTo(map);
}

async function drawVillages(map) {
  const villages = await fetchJson("/api/map/villages");

  state.villageLayerGroup = L.geoJSON(villages, {
    style: (feature) => styleForVillage(feature.properties),
    onEachFeature: (feature, layer) => {
      const identifier = feature.properties.village_identifier;
      state.villageLayers.set(identifier, layer);
      layer.bindTooltip(
        `${feature.properties.village_name} — ${BAND_LABELS[feature.properties.risk_band]}`,
        { sticky: true }
      );
      layer.on("click", () => selectVillage(identifier, { fromMap: true }));
    },
  }).addTo(map);

  // Hotspots sit above the fill as an outline, so a village can show its band and its hotspot
  // status at once.
  state.hotspotLayerGroup = L.geoJSON(villages, {
    interactive: false,
    filter: (feature) => feature.properties.hotspot_classification in HOTSPOT_WEIGHTS,
    style: (feature) => ({
      color: HOTSPOT_OUTLINE,
      weight: HOTSPOT_WEIGHTS[feature.properties.hotspot_classification],
      fill: false,
    }),
  });

  const clusters = await fetchJson("/api/map/clusters");
  state.clusterLayerGroup = L.layerGroup(
    clusters.clusters.map((cluster) =>
      L.circleMarker([cluster.latitude, cluster.longitude], {
        // Area grows with the case count, so a cluster twice as big looks twice as big.
        radius: Math.max(6, Math.sqrt(cluster.case_count) * 2.2),
        color: "#5a1a6b",
        weight: 2,
        fillColor: "#8e44ad",
        fillOpacity: 0.45,
      }).bindPopup(
        `<strong>Case cluster ${cluster.cluster_number}</strong><br>` +
          `${cluster.case_count} cases across ${cluster.village_count} village(s)<br>` +
          `${cluster.earliest_notified_date} to ${cluster.latest_notified_date}`
      )
    )
  );

  L.control
    .layers(null, { Hotspots: state.hotspotLayerGroup, "Case clusters": state.clusterLayerGroup },
      { collapsed: false })
    .addTo(map);
}

function dimVillagesOutsideFilter() {
  state.villageLayers.forEach((layer, identifier) => {
    const element_ = layer.getElement && layer.getElement();
    const isVisible = state.visibleIdentifiers.has(identifier);
    if (element_) element_.classList.toggle("village-dimmed", !isVisible);
  });
}

/* --- the list ------------------------------------------------------------------------------- */

function villageRow(village) {
  const item = document.createElement("li");
  item.className = "village-row";
  item.dataset.identifier = String(village.village_identifier);
  item.tabIndex = 0;
  item.setAttribute("role", "button");

  const flags = [];
  if (village.hotspot_classification && village.hotspot_classification.startsWith("HOT")) {
    flags.push('<span class="flag hotspot">hotspot</span>');
  }
  if (village.is_in_case_cluster) flags.push('<span class="flag">in cluster</span>');
  if (village.has_stale_data) flags.push('<span class="flag">out of date</span>');

  item.innerHTML = `
    <span class="village-rank">${village.overall_rank === null ? "–" : village.overall_rank}</span>
    <span>
      <span class="village-name">${village.village_name}</span>
      <span class="band-tag band-${village.risk_band}">${BAND_LABELS[village.risk_band]}</span>
      <span class="village-where">${village.block_name}, ${village.district_name} · ${village.population.toLocaleString()} people</span>
      <span class="row-flags">${flags.join(" ")}</span>
    </span>
    <span class="village-score">${village.risk_score.toFixed(1)}</span>
  `;

  item.addEventListener("click", () => selectVillage(village.village_identifier, {}));
  item.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      selectVillage(village.village_identifier, {});
    }
  });
  return item;
}

async function refreshList() {
  const parameters = currentFilterParameters();
  const payload = await fetchJson(`/api/villages?${parameters.toString()}`);

  state.villagesByIdentifier = new Map(
    payload.villages.map((village) => [village.village_identifier, village])
  );
  state.visibleIdentifiers = new Set(payload.villages.map((v) => v.village_identifier));

  const list = element("village-list");
  list.innerHTML = "";
  payload.villages.forEach((village) => list.appendChild(villageRow(village)));

  element("list-count").textContent =
    payload.village_count === 1 ? "1 village" : `${payload.village_count} villages`;

  dimVillagesOutsideFilter();
}

/* --- the detail panel ------------------------------------------------------------------------- */

function indicatorRow(indicator) {
  if (indicator.is_missing) {
    return `<tr><td>${indicator.label || indicator.indicator_code}</td>
            <td colspan="2" class="indicator-missing">not reported</td></tr>`;
  }
  const level = Math.round((indicator.risk_fraction || 0) * 100);
  const value = indicator.smoothed_value === null ? "–" : indicator.smoothed_value.toFixed(1);
  return `<tr>
      <td class="${indicator.is_stale ? "indicator-stale" : ""}">${indicator.label || indicator.indicator_code}</td>
      <td class="numeric">${value} <span class="village-where">${indicator.unit || ""}</span></td>
      <td class="numeric">${level}%</td>
    </tr>`;
}

async function selectVillage(identifier, { fromMap }) {
  state.selectedIdentifier = identifier;
  const payload = await fetchJson(`/api/villages/${identifier}`);
  const village = payload.village;

  const clusterText = village.clusters && village.clusters.length
    ? village.clusters
        .map((c) => `cluster ${c.cluster_number} (${c.case_count_in_village} of ${c.case_count_in_cluster} cases here)`)
        .join(", ")
    : "none";

  element("detail-content").innerHTML = `
    <h2>${village.village_name}</h2>
    <p class="detail-where">${village.block_name}, ${village.district_name} ·
       ${village.population.toLocaleString()} people · code ${village.village_code}</p>
    <div class="detail-headline">
      <span class="detail-score">${village.risk_score.toFixed(1)}</span>
      <span class="band-tag band-${village.risk_band}">${BAND_LABELS[village.risk_band]}</span>
      <span class="village-where">${
        village.overall_rank === null
          ? "not ranked"
          : `rank ${village.overall_rank} overall, ${village.rank_within_district} in ${village.district_name}`
      }</span>
    </div>
    <p class="detail-explanation">${village.explanation_text}</p>
    <table class="indicator-table">
      <thead><tr><th>Indicator</th><th class="numeric">Value</th><th class="numeric">Toward full risk</th></tr></thead>
      <tbody>${(village.indicators || []).map(indicatorRow).join("")}</tbody>
    </table>
    <div class="detail-facts">
      <div>Data coverage: ${Math.round(village.data_coverage_fraction * 100)}% of the scoring weight</div>
      <div>Oldest data used: ${village.oldest_data_date || "unknown"}</div>
      <div>Hotspot: ${village.hotspot_classification.replace("_", " at ").toLowerCase()}</div>
      <div>Case clusters: ${clusterText}</div>
    </div>
  `;
  element("detail-panel").hidden = false;

  document.querySelectorAll(".village-row").forEach((row) => {
    const isSelected = Number(row.dataset.identifier) === identifier;
    row.classList.toggle("highlighted", isSelected);
    if (isSelected && fromMap) row.scrollIntoView({ block: "nearest", behavior: "smooth" });
  });

  const layer = state.villageLayers.get(identifier);
  if (layer && !fromMap) state.map.fitBounds(layer.getBounds(), { maxZoom: 13 });

  if (window.matchMedia("(max-width: 767px)").matches && fromMap) showPane("list");
}

function closeDetail() {
  element("detail-panel").hidden = true;
  state.selectedIdentifier = null;
  document.querySelectorAll(".village-row").forEach((row) => row.classList.remove("highlighted"));
}

/* --- chrome -------------------------------------------------------------------------------- */

function buildBandCheckboxes() {
  const container = element("band-checkboxes");
  BAND_ORDER.forEach((band) => {
    const label = document.createElement("label");
    label.innerHTML = `
      <input type="checkbox" class="band-checkbox" value="${band}">
      <span class="band-swatch" style="background:${BAND_COLOURS[band]}"></span>${BAND_LABELS[band]}`;
    container.appendChild(label);
  });
}

function buildSummaryStrip(summary) {
  const strip = element("summary-strip");
  strip.innerHTML = "";
  BAND_ORDER.forEach((band) => {
    const count = summary.band_counts[band] || 0;
    const item = document.createElement("button");
    item.type = "button";
    item.className = "summary-item";
    item.setAttribute("aria-pressed", "false");
    item.innerHTML = `<span class="band-swatch" style="background:${BAND_COLOURS[band]}"></span>
      ${BAND_LABELS[band]} <span class="count">${count}</span>`;
    // Clicking a band filters to it. "Needs data" matters most here: those villages are ranked
    // last by design, so without a way to jump to them they would never be looked at.
    item.addEventListener("click", () => {
      const checkbox = document.querySelector(`.band-checkbox[value="${band}"]`);
      checkbox.checked = !checkbox.checked;
      item.setAttribute("aria-pressed", String(checkbox.checked));
      refreshList();
    });
    strip.appendChild(item);
  });
}

function buildLegend() {
  element("legend").innerHTML = `
    <h3>Risk band</h3>
    ${BAND_ORDER.map(
      (band) =>
        `<div class="legend-row"><span class="legend-swatch" style="background:${BAND_COLOURS[band]}"></span>${BAND_LABELS[band]}</div>`
    ).join("")}
    <h3 style="margin-top:0.4rem">Hotspot confidence</h3>
    ${Object.entries(HOTSPOT_WEIGHTS)
      .map(
        ([classification, weight]) =>
          `<div class="legend-row"><span class="legend-line" style="border-top-width:${weight}px"></span>${classification.replace("HOT_", "")}%</div>`
      )
      .join("")}
  `;
}

function populateDistricts(summary) {
  const districtSelect = element("district-select");
  summary.districts.forEach((district) => {
    const option = document.createElement("option");
    option.value = district.district_name;
    option.textContent = district.district_name;
    districtSelect.appendChild(option);
  });

  districtSelect.addEventListener("change", () => {
    const blockSelect = element("block-select");
    blockSelect.innerHTML = '<option value="">All blocks</option>';
    const chosen = summary.districts.find((d) => d.district_name === districtSelect.value);
    const blocks = chosen
      ? chosen.blocks
      : [...new Set(summary.districts.flatMap((d) => d.blocks))].sort();
    blocks.forEach((block) => {
      const option = document.createElement("option");
      option.value = block;
      option.textContent = block;
      blockSelect.appendChild(option);
    });
    refreshList();
  });
  districtSelect.dispatchEvent(new Event("change"));
}

function showPane(which) {
  document.body.classList.toggle("showing-map", which === "map");
  document.body.classList.toggle("showing-list", which === "list");
  element("tab-map").classList.toggle("active", which === "map");
  element("tab-list").classList.toggle("active", which === "list");
  element("tab-map").setAttribute("aria-selected", String(which === "map"));
  element("tab-list").setAttribute("aria-selected", String(which === "list"));
  if (which === "map" && state.map) state.map.invalidateSize();
}

function wireControls() {
  ["stale-only", "hotspot-only", "insufficient-only", "block-select", "sort-select"].forEach(
    (id) => element(id).addEventListener("change", refreshList)
  );

  const scoreSlider = element("minimum-score");
  scoreSlider.addEventListener("input", () => {
    element("minimum-score-output").textContent = scoreSlider.value;
  });
  scoreSlider.addEventListener("change", refreshList);

  let searchTimer = null;
  element("search-box").addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(refreshList, 250);
  });

  element("reset-filters").addEventListener("click", () => {
    element("district-select").value = "";
    element("block-select").value = "";
    element("search-box").value = "";
    scoreSlider.value = 0;
    element("minimum-score-output").textContent = "0";
    ["stale-only", "hotspot-only", "insufficient-only"].forEach((id) => (element(id).checked = false));
    document.querySelectorAll(".band-checkbox").forEach((checkbox) => (checkbox.checked = false));
    document.querySelectorAll(".summary-item").forEach((item) => item.setAttribute("aria-pressed", "false"));
    element("district-select").dispatchEvent(new Event("change"));
  });

  // The export carries the filters that are on screen, so the file matches what is being looked at.
  element("export-csv").addEventListener("click", () => {
    window.location.href = `/api/followup-list.csv?${currentFilterParameters().toString()}`;
  });

  element("close-detail").addEventListener("click", closeDetail);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeDetail();
  });

  element("filters-toggle").addEventListener("click", () => {
    const bar = document.querySelector(".filter-bar");
    const isOpen = bar.classList.toggle("filters-open");
    element("filters-toggle").setAttribute("aria-expanded", String(isOpen));
  });

  element("tab-map").addEventListener("click", () => showPane("map"));
  element("tab-list").addEventListener("click", () => showPane("list"));
}

/* --- start ---------------------------------------------------------------------------------- */

async function start() {
  try {
    const summary = await fetchJson("/api/summary");
    state.summary = summary;

    const publishedAt = new Date(summary.published_at);
    element("run-details").textContent =
      `Data for ${summary.reporting_month.slice(0, 7)}, updated ${publishedAt.toLocaleString()}, ` +
      `run ${summary.pipeline_run_identifier} · ${summary.village_count} villages · ` +
      `${summary.hotspot_village_count} hotspots · ${summary.stale_village_count} with out-of-date data`;

    buildBandCheckboxes();
    buildSummaryStrip(summary);
    buildLegend();
    wireControls();
    populateDistricts(summary);

    const map = buildMap(summary);
    await drawBoundaries(map);
    await drawVillages(map);
    await refreshList();

    showPane("map");
  } catch (error) {
    element("run-details").textContent = `Could not load: ${error.message}`;
  }
}

document.addEventListener("DOMContentLoaded", start);
