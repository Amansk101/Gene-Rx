/* ==========================================================================
   GeneRx AI — front-end runtime
   Theme handling, toasts, modals, fetch helpers, chart theming, form helpers.
   No framework: plain ES2020, works in evergreen browsers.
   ========================================================================== */
(function () {
  "use strict";

  /* ------------------------------------------------------------- theme */
  const THEME_KEY = "generx-theme";
  function applyTheme(mode) {
    document.documentElement.setAttribute("data-theme", mode);
    localStorage.setItem(THEME_KEY, mode);
    document.querySelectorAll("[data-theme-icon]").forEach((el) => {
      el.className = mode === "dark" ? "bi bi-moon-stars" : "bi bi-sun";
    });
    document.dispatchEvent(new CustomEvent("generx:theme", { detail: { mode } }));
  }
  window.generxApplyTheme = applyTheme;

  function initTheme() {
    const pref = document.documentElement.getAttribute("data-theme-pref");
    const stored = localStorage.getItem(THEME_KEY);
    // GeneRx AI is light-first ("Clean Clinical"): an explicit account
    // preference or a saved choice wins, otherwise the clinical light theme.
    const mode = pref === "dark" || pref === "light" ? pref : stored || "light";
    applyTheme(mode);
    document.querySelectorAll("[data-theme-toggle]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const current = document.documentElement.getAttribute("data-theme");
        const next = current === "dark" ? "light" : "dark";
        applyTheme(next);
        persistTheme(next);
      });
    });
  }

  // Persist the choice to the account when the page exposes a preferences endpoint.
  function persistTheme(mode) {
    const endpoint = document.documentElement.getAttribute("data-theme-endpoint");
    if (!endpoint) return;
    request(endpoint, { method: "POST", body: JSON.stringify({ theme: mode }) }).catch(() => {});
  }

  /* ------------------------------------------------------------ helpers */
  function csrfToken() {
    const fromCookie = document.cookie.split("; ").find((c) => c.startsWith("csrftoken="));
    if (fromCookie) return fromCookie.split("=")[1];
    const el = document.querySelector("input[name=csrfmiddlewaretoken]");
    return el ? el.value : "";
  }

  function escapeHtml(value) {
    return String(value === null || value === undefined ? "" : value)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#039;");
  }

  async function request(url, options) {
    const opts = Object.assign({ headers: {} }, options || {});
    opts.headers["X-Requested-With"] = "XMLHttpRequest";
    if (opts.body && !(opts.body instanceof FormData)) {
      opts.headers["Content-Type"] = "application/json";
    }
    if (opts.method && opts.method.toUpperCase() !== "GET") {
      opts.headers["X-CSRFToken"] = csrfToken();
    }
    const res = await fetch(url, opts);
    const contentType = res.headers.get("content-type") || "";
    let payload;
    if (contentType.includes("application/json")) {
      payload = await res.json();
    } else {
      payload = { detail: await res.text() };
    }
    if (!res.ok) {
      const message = payload.detail || payload.error || payload.message ||
        ("Request failed with status " + res.status);
      const err = new Error(typeof message === "string" ? message : JSON.stringify(message));
      err.status = res.status;
      err.payload = payload;
      throw err;
    }
    return payload;
  }

  const api = {
    get: (url) => request(url),
    post: (url, data) => request(url, { method: "POST", body: data instanceof FormData ? data : JSON.stringify(data || {}) }),
    del: (url) => request(url, { method: "DELETE" }),
  };

  /* ------------------------------------------------------------- toasts */
  function toast(message, kind, timeout) {
    let stack = document.querySelector(".toast-stack");
    if (!stack) {
      stack = document.createElement("div");
      stack.className = "toast-stack";
      document.body.appendChild(stack);
    }
    const icons = { success: "bi-check-circle", error: "bi-exclamation-octagon", warning: "bi-exclamation-triangle", info: "bi-info-circle" };
    const type = kind || "info";
    const el = document.createElement("div");
    el.className = "toast " + type;
    el.setAttribute("role", "status");
    el.innerHTML = '<i class="bi ' + (icons[type] || icons.info) + '"></i><div class="flex-1">' + escapeHtml(message) + "</div>";
    stack.appendChild(el);
    setTimeout(() => {
      el.style.transition = "opacity .2s, transform .2s";
      el.style.opacity = "0";
      el.style.transform = "translateX(20px)";
      setTimeout(() => el.remove(), 220);
    }, timeout || 4200);
  }

  /* ------------------------------------------------------------- modals */
  function openModal(id) {
    const el = document.getElementById(id);
    if (el) el.classList.add("open");
  }
  function closeModal(id) {
    const el = document.getElementById(id);
    if (el) el.classList.remove("open");
  }

  /* ------------------------------------------------- chart theming ---------- */
  function cssVar(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }
  function chartPalette() {
    return [cssVar("--teal"), cssVar("--cyan"), cssVar("--amber"), cssVar("--violet"),
      "#f472b6", "#4ade80", "#60a5fa", cssVar("--red")];
  }
  function chartTheme() {
    return {
      paper: "transparent",
      font: cssVar("--text-muted"),
      grid: cssVar("--border"),
      title: cssVar("--text"),
      tooltipBg: cssVar("--navy") || "#0b1220",
    };
  }
  function applyChartDefaults() {
    if (window.Chart) {
      const t = chartTheme();
      Chart.defaults.color = t.font;
      Chart.defaults.borderColor = t.grid;
      Chart.defaults.font.family = "'Inter','Segoe UI',system-ui,sans-serif";
      Chart.defaults.plugins.legend.labels.boxWidth = 10;
      Chart.defaults.plugins.legend.labels.boxHeight = 10;
      Chart.defaults.plugins.legend.labels.usePointStyle = true;
      Chart.defaults.maintainAspectRatio = false;
    }
  }
  document.addEventListener("generx:theme", () => { applyChartDefaults(); });

  /* ------------------------------------------------------- sidebar toggle */
  function initShell() {
    const sidebar = document.querySelector(".sidebar");
    const overlay = document.querySelector("[data-sidebar-overlay]");
    const setSidebar = (open) => {
      if (!sidebar) return;
      sidebar.classList.toggle("open", open);
      if (overlay) overlay.classList.toggle("open", open);
      document.body.classList.toggle("sidebar-locked", open);
    };
    if (sidebar) {
      // Wire *every* trigger — the top-bar hamburger and the in-sidebar close
      // button. (The previous code bound only the first match, so the top-bar
      // button was inert because the drawer's own button precedes it in DOM.)
      document.querySelectorAll("[data-sidebar-toggle]").forEach((btn) => {
        btn.addEventListener("click", () => setSidebar(!sidebar.classList.contains("open")));
      });
      if (overlay) overlay.addEventListener("click", () => setSidebar(false));
      sidebar.querySelectorAll(".nav-item").forEach((link) =>
        link.addEventListener("click", () => setSidebar(false))
      );
      document.addEventListener("keydown", (e) => { if (e.key === "Escape") setSidebar(false); });
    }
    document.querySelectorAll("[data-modal-open]").forEach((b) => {
      b.addEventListener("click", (e) => { e.preventDefault(); openModal(b.getAttribute("data-modal-open")); });
    });
    document.querySelectorAll("[data-modal-close]").forEach((b) => {
      b.addEventListener("click", () => closeModal(b.getAttribute("data-modal-close")));
    });
    document.querySelectorAll(".modal-backdrop").forEach((backdrop) => {
      backdrop.addEventListener("click", (e) => { if (e.target === backdrop) backdrop.classList.remove("open"); });
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") document.querySelectorAll(".modal-backdrop.open").forEach((m) => m.classList.remove("open"));
    });
  }

  /* -------------------------------------------------- sidebar collapse */
  const RAIL_KEY = "generx-sidebar";
  function initSidebarRail() {
    const btn = document.querySelector("[data-sidebar-collapse]");
    const stored = localStorage.getItem(RAIL_KEY);
    if (stored === "collapsed" && window.innerWidth > 760) {
      document.documentElement.classList.add("sidebar-collapsed");
    }
    if (!btn) return;
    btn.addEventListener("click", () => {
      const collapsed = document.documentElement.classList.toggle("sidebar-collapsed");
      localStorage.setItem(RAIL_KEY, collapsed ? "collapsed" : "expanded");
      document.dispatchEvent(new CustomEvent("generx:resize"));
    });
  }

  /* ------------------------------------------------ sidebar scroll memory */
  // A full page load resets the nav scroller to the top, which is jarring when
  // you are deep in the module list. Remember the position per tab and, on the
  // first visit, bring the active item into view instead.
  function initSidebarScroll() {
    const nav = document.querySelector(".sidebar__nav");
    if (!nav) return;
    const KEY = "generx-sidebar-scroll";
    const saved = sessionStorage.getItem(KEY);
    if (saved !== null) {
      nav.scrollTop = parseInt(saved, 10) || 0;
    } else {
      const active = nav.querySelector(".nav-item.active");
      if (active) active.scrollIntoView({ block: "nearest" });
    }
    nav.addEventListener("scroll", () => {
      sessionStorage.setItem(KEY, String(nav.scrollTop));
    }, { passive: true });
  }

  /* ----------------------------------------------------------- dropdown */
  function closeDropdowns() {
    document.querySelectorAll(".dropdown.open").forEach((d) => d.classList.remove("open"));
  }
  function initDropdowns() {
    document.querySelectorAll("[data-dropdown-toggle]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.preventDefault();
        e.stopPropagation();
        const parent = btn.closest(".dropdown");
        const wasOpen = parent.classList.contains("open");
        closeDropdowns();
        if (!wasOpen) parent.classList.add("open");
      });
    });
    document.addEventListener("click", (e) => {
      if (!e.target.closest(".dropdown")) closeDropdowns();
    });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeDropdowns(); });
  }

  /* ------------------------------------------------ public marketing nav */
  function initPublicNav() {
    const toggle = document.querySelector("[data-nav-toggle]");
    const links = document.querySelector(".public-nav__links");
    const more = document.querySelector(".public-nav__more");
    const moreBtn = more ? more.querySelector("[data-more-toggle]") : null;

    // "More" overflow menu used at narrower laptop widths.
    if (more && moreBtn) {
      const setMore = (open) => {
        more.classList.toggle("open", open);
        moreBtn.setAttribute("aria-expanded", open ? "true" : "false");
      };
      moreBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        setMore(!more.classList.contains("open"));
      });
      more.querySelectorAll("a").forEach((a) => a.addEventListener("click", () => setMore(false)));
      document.addEventListener("click", (e) => {
        if (!e.target.closest(".public-nav__more")) setMore(false);
      });
      document.addEventListener("keydown", (e) => { if (e.key === "Escape") setMore(false); });
    }

    if (!toggle || !links) return;
    const setOpen = (open) => {
      links.classList.toggle("open", open);
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
      const icon = toggle.querySelector("i");
      if (icon) icon.className = open ? "bi bi-x-lg" : "bi bi-list";
    };
    toggle.addEventListener("click", (e) => {
      e.stopPropagation();
      setOpen(!links.classList.contains("open"));
    });
    links.querySelectorAll("a").forEach((a) => a.addEventListener("click", () => setOpen(false)));
    document.addEventListener("click", (e) => {
      if (!e.target.closest(".public-nav")) setOpen(false);
    });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") setOpen(false); });
  }

  /* ------------------------------------------------ password visibility */
  function initPasswordToggles() {
    document.querySelectorAll("[data-password-toggle]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const input = document.getElementById(btn.getAttribute("data-password-toggle"));
        if (!input) return;
        const reveal = input.type === "password";
        input.type = reveal ? "text" : "password";
        btn.setAttribute("aria-label", reveal ? "Hide password" : "Show password");
        const icon = btn.querySelector("i");
        if (icon) icon.className = reveal ? "bi bi-eye-slash" : "bi bi-eye";
      });
    });
  }

  /* ------------------------------------------------------- form submit UX */
  // Long-running POSTs (analyses, training, uploads, exports) get an in-flight
  // button state so a double click cannot fire two identical requests.
  function initForms() {
    document.querySelectorAll("form").forEach((form) => {
      if (form.hasAttribute("data-no-loading")) return;
      const method = (form.getAttribute("method") || "get").toLowerCase();
      if (method !== "post") return;
      form.addEventListener("submit", () => {
        if (form.dataset.submitting === "1") return;
        const btn = form.querySelector('button[type="submit"], input[type="submit"]');
        if (!btn) return;
        form.dataset.submitting = "1";
        btn.classList.add("is-loading");
        btn.setAttribute("aria-busy", "true");
        // Safety valve: if navigation never happens, restore the control.
        window.setTimeout(() => {
          btn.classList.remove("is-loading");
          btn.removeAttribute("aria-busy");
          form.dataset.submitting = "0";
        }, 25000);
      });
    });
  }

  /* ------------------------------------------------------------ charts */
  const registry = {};

  async function loadChart(id, url) {
    const el = document.getElementById(id);
    if (!el) return;
    const box = el.closest(".chart-box") || el.parentElement;
    const loading = document.createElement("div");
    loading.className = "p-16";
    loading.innerHTML = '<div class="skeleton skeleton--title"></div><div class="skeleton skeleton--chart mt-16"></div>';
    box.appendChild(loading);
    try {
      const data = await api.get(url);
      loading.remove();
      renderChart(el, data);
    } catch (err) {
      loading.innerHTML = '<div class="empty"><i class="bi bi-exclamation-triangle"></i><h3>Chart unavailable</h3><p class="small">' + escapeHtml(err.message) + "</p></div>";
    }
  }

  function hexToRgba(color, alpha) {
    if (typeof color !== "string") return color;
    const c = color.trim();
    if (c.charAt(0) !== "#") return c;
    const hex = c.length === 4
      ? "#" + c[1] + c[1] + c[2] + c[2] + c[3] + c[3]
      : c;
    const n = parseInt(hex.slice(1), 16);
    return "rgba(" + ((n >> 16) & 255) + "," + ((n >> 8) & 255) + "," + (n & 255) + "," + alpha + ")";
  }

  function renderChartEmpty(canvas, spec) {
    const box = canvas.closest(".chart-box") || canvas.parentElement;
    if (registry[canvas.id]) { registry[canvas.id].destroy(); delete registry[canvas.id]; }
    canvas.style.display = "none";
    let note = box.querySelector(".chart-empty");
    if (!note) {
      note = document.createElement("div");
      note.className = "empty chart-empty";
      box.appendChild(note);
    }
    note.innerHTML = '<i class="bi bi-bar-chart-line"></i><p class="small mb-0">' +
      escapeHtml(spec.empty_message || "No data recorded yet.") + "</p>";
  }

  function renderChart(canvas, spec) {
    if (!spec) return;
    const hasData = (spec.datasets || []).some(
      (d) => Array.isArray(d.data) && d.data.some((v) => v !== null && v !== undefined)
    );
    if (spec.empty || !hasData) { renderChartEmpty(canvas, spec); return; }
    if (!window.Chart || !spec.type) return;

    if (registry[canvas.id]) registry[canvas.id].destroy();
    canvas.style.display = "";
    const stale = canvas.closest(".chart-box") && canvas.closest(".chart-box").querySelector(".chart-empty");
    if (stale) stale.remove();

    const palette = chartPalette();
    const t = chartTheme();
    const ctx = canvas.getContext("2d");
    const isRound = spec.type === "doughnut" || spec.type === "pie" || spec.type === "polarArea";

    const datasets = (spec.datasets || []).map((ds, i) => {
      const base = Object.assign({}, ds);
      const color = base.borderColor || palette[i % palette.length];
      if (spec.type === "line") {
        base.borderColor = color;
        base.borderWidth = base.borderWidth || 2.4;
        base.tension = base.tension === undefined ? 0.38 : base.tension;
        base.pointRadius = base.pointRadius === undefined ? 0 : base.pointRadius;
        base.pointHoverRadius = base.pointHoverRadius || 5;
        base.pointBackgroundColor = color;
        base.pointBorderColor = t.paper || "#ffffff";
        base.fill = base.fill === undefined ? true : base.fill;
        if (base.fill && !base.backgroundColor) {
          const grad = ctx.createLinearGradient(0, 0, 0, 240);
          grad.addColorStop(0, hexToRgba(color, 0.30));
          grad.addColorStop(1, hexToRgba(color, 0.0));
          base.backgroundColor = grad;
        }
      } else if (spec.type === "bar") {
        base.backgroundColor = base.backgroundColor || hexToRgba(color, 0.85);
        base.hoverBackgroundColor = base.hoverBackgroundColor || color;
        base.borderRadius = base.borderRadius === undefined ? 8 : base.borderRadius;
        base.borderSkipped = false;
        base.maxBarThickness = base.maxBarThickness || 46;
      } else if (spec.type === "doughnut" || spec.type === "pie") {
        base.backgroundColor = base.backgroundColor || palette;
        base.borderColor = "transparent";
        base.borderWidth = 2;
        base.hoverOffset = 8;
      } else if (spec.type === "polarArea") {
        base.backgroundColor = palette.map((c) => hexToRgba(c, 0.72));
        base.borderColor = "transparent";
        base.borderWidth = 1;
      } else if (!base.backgroundColor) {
        base.backgroundColor = palette[i % palette.length];
      }
      if (spec.type === "radar") {
        base.backgroundColor = base.backgroundColor || "rgba(13,148,136,.18)";
        base.borderColor = palette[i % palette.length];
      }
      return base;
    });

    const scaleless = isRound || spec.type === "radar";
    const horizontal = !!(spec.options && spec.options.indexAxis === "y");
    const options = Object.assign({
      responsive: true,
      maintainAspectRatio: false,
      animation: { duration: 650, easing: "easeOutQuart" },
      interaction: { intersect: false, mode: "index" },
      plugins: {
        legend: {
          display: datasets.length > 1 || spec.legend === true || isRound,
          position: "bottom",
          labels: { color: t.font, padding: 14, boxWidth: 10, boxHeight: 10, usePointStyle: true },
        },
        tooltip: {
          backgroundColor: t.tooltipBg, titleColor: "#ffffff", bodyColor: "#e5e7eb",
          padding: 12, cornerRadius: 10, borderColor: t.grid, borderWidth: 1,
          boxPadding: 6, usePointStyle: true,
        },
      },
      scales: scaleless ? undefined : {
        x: {
          grid: { color: t.grid, drawBorder: false, drawTicks: false },
          ticks: { color: t.font, padding: 6 },
          beginAtZero: horizontal && spec.beginAtZero !== false,
        },
        y: {
          grid: { color: t.grid, drawBorder: false, drawTicks: false, display: !horizontal },
          ticks: { color: t.font, padding: 6 },
          beginAtZero: !horizontal && spec.beginAtZero !== false,
        },
      },
    }, spec.options || {});
    if (spec.type === "doughnut") options.cutout = "64%";
    if (spec.type === "polarArea") {
      options.scales = { r: { grid: { color: t.grid }, angleLines: { color: t.grid }, ticks: { color: t.font, backdropColor: "transparent" }, beginAtZero: true } };
    }
    if (spec.title) options.plugins.title = { display: true, text: spec.title, color: t.title, font: { size: 13 } };
    if (spec.stacked) { options.scales.x.stacked = true; options.scales.y.stacked = true; }
    registry[canvas.id] = new Chart(ctx, {
      type: spec.type,
      data: { labels: spec.labels || [], datasets: datasets },
      options: options,
    });
  }

  window.generx = { api, toast, openModal, closeModal, loadChart, renderChart, escapeHtml, csrfToken, chartPalette, chartTheme, applyChartDefaults, registry };

  /* --------------------------------------------------------------- init */
  document.addEventListener("DOMContentLoaded", function () {
    initTheme();
    initShell();
    initSidebarRail();
    initSidebarScroll();
    initDropdowns();
    initPublicNav();
    initPasswordToggles();
    initForms();
    applyChartDefaults();
    // Keep charts in step when the sidebar rail changes the content width.
    document.addEventListener("generx:resize", () => window.dispatchEvent(new Event("resize")));
    document.querySelectorAll("[data-notif-read]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await api.post(btn.getAttribute("data-notif-read"), {});
          document.querySelectorAll(".notif-dot").forEach((dot) => dot.remove());
          toast("Notifications marked as read", "success", 2200);
        } catch (err) { toast(err.message, "error"); }
      });
    });
    document.querySelectorAll("[data-chart-url]").forEach((el) => {
      loadChart(el.id, el.getAttribute("data-chart-url"));
    });
    document.querySelectorAll(".alert__close").forEach((btn) => {
      btn.addEventListener("click", () => btn.closest(".alert").remove());
    });
    document.querySelectorAll("[data-confirm]").forEach((el) => {
      el.addEventListener("click", (e) => {
        if (!window.confirm(el.getAttribute("data-confirm"))) { e.preventDefault(); e.stopPropagation(); }
      });
    });
    document.querySelectorAll("[data-copy]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try { await navigator.clipboard.writeText(btn.getAttribute("data-copy")); toast("Copied to clipboard", "success", 1800); }
        catch (e) { toast("Clipboard unavailable", "warning"); }
      });
    });
    document.querySelectorAll("[data-tabs]").forEach((group) => {
      const tabs = group.querySelectorAll(".tab");
      tabs.forEach((tab) => tab.addEventListener("click", () => {
        tabs.forEach((t) => t.classList.remove("active"));
        tab.classList.add("active");
        const target = tab.getAttribute("data-tab-target");
        group.querySelectorAll("[data-tab-panel]").forEach((p) => {
          p.classList.toggle("hidden", p.getAttribute("data-tab-panel") !== target);
        });
      }));
    });
    document.querySelectorAll("[data-filter-input]").forEach((input) => {
      input.addEventListener("input", () => {
        const table = document.querySelector(input.getAttribute("data-filter-input"));
        if (!table) return;
        const needle = input.value.trim().toLowerCase();
        table.querySelectorAll("tbody tr").forEach((row) => {
          row.style.display = row.textContent.toLowerCase().includes(needle) ? "" : "none";
        });
      });
    });
    document.querySelectorAll("[data-dropzone]").forEach((zone) => {
      const input = document.querySelector(zone.getAttribute("data-dropzone"));
      if (!input) return;
      zone.addEventListener("click", () => input.click());
      zone.addEventListener("dragover", (e) => { e.preventDefault(); zone.classList.add("dragover"); });
      zone.addEventListener("dragleave", () => zone.classList.remove("dragover"));
      zone.addEventListener("drop", (e) => {
        e.preventDefault(); zone.classList.remove("dragover");
        if (e.dataTransfer.files.length) { input.files = e.dataTransfer.files; input.dispatchEvent(new Event("change")); }
      });
      input.addEventListener("change", () => {
        const name = input.files.length ? input.files[0].name : "";
        const label = zone.querySelector("[data-file-label]");
        if (label) label.textContent = name;
      });
    });
    initReveal();
  });

  // Progressive scroll-reveal for marketing surfaces. Content stays visible
  // when JS is unavailable or the user prefers reduced motion.
  function initReveal() {
    const targets = document.querySelectorAll("[data-reveal]");
    if (!targets.length) return;
    if (!("IntersectionObserver" in window) ||
        (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches)) {
      return;
    }
    targets.forEach((el) => el.classList.add("reveal-init"));
    const io = new IntersectionObserver((entries) => {
      entries.forEach((entry) => {
        if (entry.isIntersecting) { entry.target.classList.add("in"); io.unobserve(entry.target); }
      });
    }, { rootMargin: "0px 0px -6% 0px", threshold: 0.06 });
    targets.forEach((el) => io.observe(el));
  }
})();
