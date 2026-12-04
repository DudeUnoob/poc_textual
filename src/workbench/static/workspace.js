// Shared review workspace client (TDD "The browser client keeps the form and patches
// everything else"):
//   * one snapshot stream per page (EventSource) patches counts, presence, banners;
//   * rows are reserved by POST /review/claim with a tab id made fresh on each page
//     load (never stored), and the claimed row form is swapped in without a reload;
//   * the reservation is renewed every 30 s while the reviewer is active;
//   * nothing here ever changes an input inside [data-review-form].
(() => {
  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || "";
  const LEASE_RENEW_MS = 30_000;
  const ACTIVE_WINDOW_MS = 120_000;
  const LEASE_MS = 120_000;
  const STATUS = {
    extracting: ["Extracting", "grey"], in_review: ["In review", "amber"],
    reviewed: ["Reviewed", "green"], not_started: ["Not started", "grey"],
  };

  // A page rendered by a claim already belongs to that claim's tab; otherwise new id.
  const leaseForm = () => document.querySelector("[data-review-form][data-lease-token]");
  const tabId = leaseForm()?.dataset.leaseTab
    || (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(16).slice(2)}`);

  const live = (name, root = document) => [...root.querySelectorAll(`[data-live="${name}"]`)];
  const setLive = (name, value, root) => live(name, root).forEach((node) => { node.textContent = value; });
  const percent = (done, total) => (total ? Math.round((100 * done) / total) : 0);
  const initials = (email) => {
    const local = (email || "?").split("@")[0];
    const parts = local.split(/[._-]+/).filter(Boolean);
    return (parts.length > 1 ? parts.slice(0, 2).map((p) => p[0]).join("") : local.slice(0, 2)).toUpperCase();
  };

  // ------------------------------------------------------------------ live status
  function setStatus(state) {
    document.querySelectorAll("[data-live-status]").forEach((badge) => {
      badge.hidden = false;
      badge.textContent = state === "live" ? "Live" : "Reconnecting…";
      badge.classList.toggle("is-reconnecting", state !== "live");
    });
  }

  // ------------------------------------------------------------------ batch + review pages
  function patchBatch(data, me) {
    setLive("rows_left", data.rows_left);
    setLive("rows_done", data.rows_done);
    setLive("rows_total", data.rows_total);
    setLive("deferred", data.deferred);
    live("bar").forEach((bar) => { bar.style.width = `${percent(data.rows_done, data.rows_total)}%`; });
    const reserved = data.reserved.map((r) => `${r.by} (page ${r.page}, line ${r.line})`).join(", ");
    setLive("reserved", reserved || "nobody");
    document.querySelectorAll("[data-review-link]").forEach((link) => { link.hidden = !data.rows_left; });
    const offer = document.querySelector("[data-switch-offer]");
    if (offer && data.newer_run_id) {
      offer.hidden = false;
      setLive("newer_run_id", data.newer_run_id);
    }
    if (window.renderRunCards) window.renderRunCards(data.run_cards);
    patchNearby(data, me);
  }

  function patchNearby(data, me) {
    const banner = document.querySelector("[data-nearby-banner]");
    const pageId = Number(document.querySelector("[data-workspace-stream]")?.dataset.pageId);
    if (!banner || !pageId) return;
    const mine = leaseForm();
    const myLine = mine ? Number(mine.dataset.leaseLine) : null;
    const others = (items) => items.filter((item) => item.by !== me && item.page_id === pageId && item.line !== myLine);
    const saved = others(data.recent_saves || [])[0];
    const reserving = others(data.reserved || []);
    const parts = [];
    if (saved) parts.push(`${saved.by} just saved line ${saved.line} on this page`);
    if (reserving.length) parts.push(`${reserving.map((r) => `${r.by} is on line ${r.line}`).join(", ")}`);
    banner.textContent = parts.join(" · ");
    banner.hidden = !parts.length;
  }

  // ------------------------------------------------------------------ dashboard
  function patchDashboard(data, me) {
    const byId = Object.fromEntries(data.batches.map((b) => [String(b.batch_id), b]));
    document.querySelectorAll("[data-batch-id]").forEach((card) => {
      const b = byId[card.dataset.batchId];
      if (!b) return;
      const others = b.present.filter((email) => email !== me);
      const pill = card.querySelector('[data-live="status"]');
      if (pill && STATUS[b.status]) {
        pill.textContent = STATUS[b.status][0];
        pill.className = `ws-pill ${STATUS[b.status][1]}`;
      }
      const extracting = b.status === "extracting" && b.run;
      live("bar", card).forEach((bar) => {
        bar.style.width = `${extracting ? percent(b.run.completed_pages, b.run.total_pages) : percent(b.rows_done, b.rows_total)}%`;
      });
      const stats = card.querySelector('[data-live="stats"]');
      if (stats) {
        stats.replaceChildren(...(extracting
          ? [statSpan("Page ", b.run.completed_pages, ` of ${b.run.total_pages}`)]
          : [statSpan("", b.rows_done, `/${b.rows_total} rows done`), statSpan("", b.rows_left, " left"),
             statSpan("", b.deferred, " deferred")]));
      }
      const people = card.querySelector('[data-live="people"]');
      if (people) {
        people.replaceChildren(...b.present.map((email) => {
          const av = document.createElement("span");
          av.className = "av";
          av.title = email;
          av.textContent = initials(email);
          return av;
        }));
      }
      const changed = card.querySelector('[data-live="changed"]');
      if (changed) {
        changed.textContent = b.changed_fields
          ? `Changed by ${b.changed_by.join(", ")} · ${b.changed_fields} field${b.changed_fields === 1 ? "" : "s"}`
          : "";
        changed.hidden = !b.changed_fields;
      }
      setLive("rows_left", b.rows_left, card);
      setLive("rows_total", b.rows_total, card);
      setLive("others", others.length ? `${others.join(", ")} ${others.length === 1 ? "is" : "are"} reviewing here now` : "", card);
    });
  }

  function statSpan(before, value, after) {
    const span = document.createElement("span");
    const bold = document.createElement("b");
    bold.textContent = value;
    span.append(before, bold, after);
    return span;
  }

  // ------------------------------------------------------------------ stream
  function startStream() {
    const holder = document.querySelector("[data-workspace-stream]");
    if (!holder || !window.EventSource) return;
    const me = holder.dataset.me;
    const source = new EventSource(holder.dataset.workspaceStream);
    source.addEventListener("open", () => setStatus("live"));
    source.addEventListener("error", () => setStatus("reconnecting"));
    source.addEventListener("snapshot", (event) => {
      setStatus("live");
      const data = JSON.parse(event.data);
      if (Array.isArray(data.batches)) patchDashboard(data, me);
      else patchBatch(data, me);
    });
    source.addEventListener("signed_out", (event) => {
      source.close();
      window.location.assign(JSON.parse(event.data).location || "/login");
    });
  }

  // ------------------------------------------------------------------ claims
  function stampTabIds(root = document) {
    root.querySelectorAll('[data-claim-form] input[name="tab_id"]').forEach((input) => {
      if (!input.closest("[data-review-form]")) input.value = tabId;
    });
  }

  async function claim(form) {
    const button = form.querySelector('button[type="submit"], button:not([type])');
    if (button) button.disabled = true;
    stampTabIds(form.parentElement || document);
    try {
      const response = await fetch(form.action, {
        method: "POST", body: new FormData(form), credentials: "same-origin",
        headers: { "X-CSRF-Token": csrfToken, Accept: "text/html" },
      });
      const type = response.headers.get("content-type") || "";
      if (!type.includes("text/html")) {
        if (response.status === 401) { window.location.assign("/login"); return; }
        throw new Error((await response.text()) || `HTTP ${response.status}`);
      }
      swapMain(await response.text());
    } catch (error) {
      if (button) button.disabled = false;
      const note = document.createElement("p");
      note.className = "error";
      note.textContent = `Couldn't open a row (${error.message}). Use the button to try again.`;
      form.append(note);
    }
  }

  function swapMain(html) {
    const doc = new DOMParser().parseFromString(html, "text/html");
    const incoming = doc.querySelector("main");
    const main = document.querySelector("main");
    if (!incoming || !main) { document.open(); document.write(html); document.close(); return; }
    main.replaceChildren(...[...incoming.childNodes].map((node) => document.importNode(node, true)));
    if (doc.title) document.title = doc.title;
    const form = leaseForm();
    if (form?.dataset.rowUrl) history.replaceState(null, "", form.dataset.rowUrl);
    lease.claimedAt = Date.now();
    lease.lastRenewed = Date.now();
    hideLeaseBanner();
    stampTabIds();
    if (window.initReviewKeys) window.initReviewKeys();
    window.scrollTo(0, 0);
  }

  document.addEventListener("submit", (event) => {
    const form = event.target.closest("[data-claim-form]");
    if (!form || !window.fetch || !window.DOMParser) return;
    event.preventDefault();
    claim(form);
  });

  // ------------------------------------------------------------------ lease renewal
  const lease = { lastActivity: Date.now(), lastRenewed: Date.now(), claimedAt: Date.now(), lost: false };
  ["keydown", "input", "pointerdown", "focusin"].forEach((type) => document.addEventListener(type, () => {
    const wasIdle = Date.now() - lease.lastActivity > LEASE_RENEW_MS;
    lease.lastActivity = Date.now();
    if (wasIdle) renewSoon();
  }, { passive: true }));

  function leaseBanner() { return document.querySelector("[data-lease-banner]"); }
  function hideLeaseBanner() { const b = leaseBanner(); if (b) b.hidden = true; lease.lost = false; }
  function showLeaseBanner(text) { const b = leaseBanner(); if (b) { b.textContent = text; b.hidden = false; } }

  let renewing = false;
  async function renew() {
    const form = leaseForm();
    if (!form || renewing || lease.lost) return;
    renewing = true;
    const body = new FormData();
    body.append("run_id", form.dataset.leaseRun);
    body.append("page_id", form.dataset.leasePage);
    body.append("line", form.dataset.leaseLine);
    body.append("tab_id", form.dataset.leaseTab);
    body.append("token", form.dataset.leaseToken);
    try {
      const response = await fetch("/review/leases/renew", {
        method: "POST", body, credentials: "same-origin", headers: { "X-CSRF-Token": csrfToken },
      });
      if (response.status === 401) { window.location.assign("/login"); return; }
      const result = await response.json();
      if (result.ok) {
        lease.lastRenewed = Date.now();
        hideLeaseBanner();
      } else {
        lease.lost = true;
        showLeaseBanner(result.holder
          ? `Your reservation lapsed and ${result.holder} has this row now. Your values stay on screen; saving will show who has it.`
          : "Your reservation lapsed. Your values stay on screen; saving still checks that nobody changed the row.");
      }
    } catch (_) {
      // Offline: the stream badge already says "Reconnecting…"; try again next tick.
    } finally {
      renewing = false;
    }
  }

  function renewSoon() { if (leaseForm()) renew(); }

  setInterval(() => {
    if (!leaseForm() || lease.lost) return;
    const now = Date.now();
    if (now - lease.lastActivity < ACTIVE_WINDOW_MS) {
      renew();
    } else if (now - lease.lastRenewed > LEASE_MS - 40_000) {
      showLeaseBanner("Still there? Your reservation lapses soon. Type or click anywhere to keep it.");
    }
  }, LEASE_RENEW_MS);

  // ------------------------------------------------------------------ start
  stampTabIds();
  startStream();
  const auto = document.querySelector("[data-auto-claim]");
  if (auto && window.fetch && window.DOMParser) claim(auto);
})();
