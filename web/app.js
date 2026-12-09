"use strict";

const PAGE_SIZE = 7;

const state = {
  page: 1,
  mode: "parallel",
  lastTotal: 0,
  lastQuery: "",
};

const $ = (id) => document.getElementById(id);

function fmtTime(ms) {
  return new Date(ms).toISOString().replace("T", " ").slice(0, 19) + " UTC";
}

async function fetchJson(url) {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

async function search() {
  const q = $("q").value.trim();
  const only = $("onlyBorrowable").checked;
  const params = new URLSearchParams({
    q,
    only_borrowable: String(only),
    page: String(state.page),
    page_size: String(PAGE_SIZE),
    mode: state.mode,
  });
  state.lastQuery = q;

  const data = await fetchJson("/api/search?" + params.toString());
  state.lastTotal = data.total_matched;
  renderResults(data);
  renderPager(data);
}

function renderResults(data) {
  const filterText = data.only_borrowable ? "仅可外借" : "全部资格";
  $("meta").innerHTML =
    `查询「<b>${data.query || "（空）"}</b>」· ${filterText} · ` +
    `受理快照 ${fmtTime(data.at_ms)} · 命中 <b>${data.total_matched}</b> 件 · ` +
    `本页返回 <b>${data.total_hits}</b> 件 · ` +
    `<span class="latency">引擎耗时 ${data.elapsed_ms} ms（${data.mode === "parallel" ? "两馆并行" : "逐馆独查"}）</span>`;

  if (!data.rows.length) {
    $("results").innerHTML = '<div class="empty">当前条件下没有符合的藏品。</div>';
    return;
  }

  const rows = data.rows
    .map(
      (r) => `
      <tr class="clickable" data-id="${r.item_id}">
        <td>${r.item_id}</td>
        <td>${r.title}</td>
        <td>${r.score}</td>
        <td><span class="badge ${r.borrowable ? "ok" : "no"}">${r.borrowable ? "可外借" : "不可外借"}</span></td>
        <td class="shard">第 ${r.shard_id + 1} 馆</td>
      </tr>`
    )
    .join("");
  $("results").innerHTML = `
    <table>
      <thead><tr><th>编号</th><th>题名</th><th>相关度</th><th>资格快照</th><th>馆藏</th></tr></thead>
      <tbody>${rows}</tbody>
    </table>`;

  document.querySelectorAll("tr.clickable").forEach((tr) => {
    tr.addEventListener("click", () => openDrawer(tr.dataset.id));
  });
}

function renderPager(data) {
  const pages = Math.max(1, Math.ceil(data.total_matched / data.page_size));
  $("pageInfo").textContent = `第 ${data.page} / ${pages} 页（每页 ${data.page_size} 件）`;
  $("prevBtn").disabled = data.page <= 1;
  $("nextBtn").disabled = data.page >= pages;
}

async function openDrawer(itemId) {
  const item = await fetchJson("/api/item/" + encodeURIComponent(itemId));
  const tags = item.terms.map((t) => `<span class="tag">${t}</span>`).join("");
  const timeline = item.events
    .map(
      (e) => `
      <li>
        <span class="badge ${e.borrowable ? "ok" : "no"}">${e.borrowable ? "可外借" : "不可外借"}</span>
        <span>${fmtTime(e.at_ms)} 起生效</span>
      </li>`
    )
    .join("");
  $("drawerBody").innerHTML = `
    <h2>${item.title}</h2>
    <div class="sub">${item.item_id} · 第 ${item.shard_id + 1} 馆原件</div>
    <h3>检索词</h3>
    <div class="tag-list">${tags}</div>
    <h3>外借资格变更时间线（受理时按最新一条取快照）</h3>
    <ul class="timeline">${timeline}</ul>`;
  $("drawer").classList.add("open");
  $("mask").classList.add("open");
}

function closeDrawer() {
  $("drawer").classList.remove("open");
  $("mask").classList.remove("open");
}

function resetAndSearch() {
  state.page = 1;
  search();
}

async function init() {
  const { queries } = await fetchJson("/api/queries");
  const select = $("sampleQuery");
  select.innerHTML =
    '<option value="">— 选择示例查询 —</option>' +
    queries.map((q) => `<option value="${q}">${q}</option>`).join("");

  $("searchBtn").addEventListener("click", resetAndSearch);
  $("q").addEventListener("keydown", (e) => {
    if (e.key === "Enter") resetAndSearch();
  });
  $("onlyBorrowable").addEventListener("change", resetAndSearch);
  select.addEventListener("change", () => {
    if (select.value) {
      $("q").value = select.value;
      resetAndSearch();
    }
  });
  $("prevBtn").addEventListener("click", () => {
    if (state.page > 1) {
      state.page -= 1;
      search();
    }
  });
  $("nextBtn").addEventListener("click", () => {
    state.page += 1;
    search();
  });
  $("modeBtn").addEventListener("click", () => {
    state.mode = state.mode === "parallel" ? "sequential" : "parallel";
    $("modeBtn").textContent = "模式：" + (state.mode === "parallel" ? "并行" : "逐馆");
    resetAndSearch();
  });
  $("closeDrawer").addEventListener("click", closeDrawer);
  $("mask").addEventListener("click", closeDrawer);
}

init();
