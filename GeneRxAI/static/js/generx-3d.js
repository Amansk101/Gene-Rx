/* ==========================================================================
   GeneRx AI — shared scientific 3D viewers
   --------------------------------------------------------------------------
   One declarative runtime for every WebGL surface in the platform:

     [data-generx-viewer="dna"]        animated double helix (decorative)
     [data-generx-viewer="molecule"]   real 2D/3D chemical structure (3Dmol.js)
     [data-generx-viewer="protein"]    real PDB structure (3Dmol.js)
     [data-generx-viewer="network"]    node-link graph from real node weights
     [data-generx-helix]               bare animated helix (hero decoration)
     [data-helix-shell]               frame that helix in a decorative capsule
                                      (no measured meaning)
     [data-dna-bg]                     fixed ambient helix behind a page

   Design rules (kept deliberately honest):
     • Libraries are loaded lazily, only when a viewer of that kind exists.
     • Every viewer reserves its space up-front and shows a genuine fallback
       when WebGL is unavailable, the CDN fails, or no real structure exists.
     • Reduced-motion visitors get a single static frame, never a loop.
     • Viewers only ever render data passed in from the server (data-src /
       data-model). Nothing here invents a structure.

   Data attributes
     data-generx-viewer   dna | molecule | protein | network (required)
     data-src             absolute URL of a real structure  (molecule/protein)
     data-graph           id of a <script type="application/json"> holding
                          {"center": "...", "nodes": [{"label","weight"}]}
                                                           (network)
     data-format          sdf | mol2 | pdb | xyz | cif | mmcif (default: by type)
     data-style           stick | sphere | cartoon          (default: by type)
     data-caption         short label shown bottom-left
     data-legend          "Label:#hex,Label:#hex" colour key (molecule/protein)
     data-height          CSS height, e.g. "420px"          (default: 340px)
     data-fallback        honest message shown when the view cannot render
     data-title           accessible name for the stage
     data-nospin          disable the optional spin control
   ========================================================================== */
(function () {
  "use strict";

  var THREE_URL = "https://cdn.jsdelivr.net/npm/three@0.149.0/build/three.min.js";
  var MOL_URL   = "https://cdn.jsdelivr.net/npm/3dmol@2.4.2/build/3Dmol-min.js";

  var _libs = {};

  /* ---------------------------------------------------------------- utils */

  function loadScript(url) {
    if (_libs[url]) return _libs[url];
    _libs[url] = new Promise(function (resolve, reject) {
      var s = document.createElement("script");
      s.src = url;
      s.async = true;
      s.onload = function () { resolve(); };
      s.onerror = function () { reject(new Error("Unable to load " + url)); };
      document.head.appendChild(s);
    });
    return _libs[url];
  }

  function webglAvailable() {
    try {
      var c = document.createElement("canvas");
      return !!(window.WebGLRenderingContext &&
        (c.getContext("webgl") || c.getContext("experimental-webgl")));
    } catch (e) { return false; }
  }

  function prefersReducedMotion() {
    try { return window.matchMedia("(prefers-reduced-motion: reduce)").matches; }
    catch (e) { return false; }
  }

  function cssVar(name, fallback) {
    try {
      var v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
      return v || fallback;
    } catch (e) { return fallback; }
  }

  function esc(s) { return String(s == null ? "" : s); }

  function parseLegend(spec) {
    if (!spec) return [];
    return spec.split(",").map(function (pair) {
      var i = pair.indexOf(":");
      if (i < 0) return null;
      return { label: pair.slice(0, i).trim(), color: pair.slice(i + 1).trim() };
    }).filter(function (x) { return x && x.label; });
  }

  /* ------------------------------------------------------------ shell ----- */

  function buildShell(host) {
    var type = (host.getAttribute("data-generx-viewer") || "dna").toLowerCase();
    var height = host.getAttribute("data-height");
    var caption = host.getAttribute("data-caption");
    var fallback = host.getAttribute("data-fallback") ||
      "This interactive structure view is unavailable in your browser.";
    var title = host.getAttribute("data-title") || "Interactive 3D structure";
    var legend = parseLegend(host.getAttribute("data-legend"));
    var nospin = host.hasAttribute("data-nospin");

    host.classList.add("viewer");
    if (caption || legend) host.classList.add("has-overlay");

    var legendHTML = legend.length
      ? '<div class="viewer__legend">' + legend.map(function (l) {
          return '<span><i style="background:' + esc(l.color) + '"></i>' + esc(l.label) + "</span>";
        }).join("") + "</div>"
      : "";

    var toolbar = '<div class="viewer__toolbar">' +
      '<button type="button" class="viewer__btn" data-v-reset title="Reset view" aria-label="Reset view"><i class="bi bi-arrow-counterclockwise"></i></button>' +
      (nospin ? "" : '<button type="button" class="viewer__btn" data-v-spin title="Toggle rotation" aria-label="Toggle rotation" aria-pressed="false"><i class="bi bi-arrow-repeat"></i></button>') +
      '<button type="button" class="viewer__btn" data-v-full title="Toggle fullscreen" aria-label="Toggle fullscreen"><i class="bi bi-arrows-fullscreen"></i></button>' +
      "</div>";

    host.innerHTML =
      '<div class="viewer__stage"' + (height ? ' style="--viewer-h:' + esc(height) + '"' : "") +
        ' role="img" aria-label="' + esc(title) + '"></div>' +
      '<div class="viewer__loading"><i class="bi bi-arrow-repeat"></i> Loading structure…</div>' +
      legendHTML + toolbar +
      (caption ? '<div class="viewer__caption"><i class="bi bi-badge-3d"></i> ' + esc(caption) + "</div>" : "") +
      '<div class="viewer__fallback"><i class="bi bi-box"></i><strong>3D view unavailable</strong>' +
        "<p>" + esc(fallback) + "</p></div>";

    return {
      type: type,
      stage: host.querySelector(".viewer__stage"),
      reset: host.querySelector("[data-v-reset]"),
      spin: host.querySelector("[data-v-spin]"),
      full: host.querySelector("[data-v-full]")
    };
  }

  function fail(host, msg) {
    host.classList.remove("is-ready");
    host.classList.add("is-fallback");
    if (msg) {
      var p = host.querySelector(".viewer__fallback p");
      if (p) p.textContent = msg;
    }
    if (window.console && console.warn) {
      console.warn("[GeneRx 3D]", msg || "viewer fell back", host);
    }
  }

  /* ------------------------------------------------------- DNA helix ------ */

  var dnaCache = null;
  function buildHelix(THREE, opts) {
    opts = opts || {};
    var tealA = cssVar("--teal-2", "#14b8a6");
    var tealB = cssVar("--teal-deep", "#115e59");
    var violet = cssVar("--violet", "#7c3aed");

    var group = new THREE.Group();
    var nodeA = new THREE.MeshStandardMaterial({ color: new THREE.Color(tealA), roughness: 0.35, metalness: 0.1 });
    var nodeB = new THREE.MeshStandardMaterial({ color: new THREE.Color(tealB), roughness: 0.4, metalness: 0.1 });
    var rungMat = new THREE.MeshStandardMaterial({ color: new THREE.Color(violet), roughness: 0.5, transparent: true, opacity: 0.5 });
    var sphere = new THREE.SphereGeometry(opts.nodeR || 0.34, 18, 18);
    var rod = new THREE.CylinderGeometry(0.055, 0.055, 1, 10, 1, true);
    var up = new THREE.Vector3(0, 1, 0);

    var N = opts.n || 26, turns = opts.turns || 4.2, radius = opts.radius || 2.5, rise = opts.rise || 0.62;
    for (var i = 0; i < N; i++) {
      var ang = (i / (N - 1)) * Math.PI * 2 * turns;
      var y = (i - (N - 1) / 2) * rise;
      var p1 = new THREE.Vector3(Math.cos(ang) * radius, y, Math.sin(ang) * radius);
      var p2 = new THREE.Vector3(Math.cos(ang + Math.PI) * radius, y, Math.sin(ang + Math.PI) * radius);

      var a = new THREE.Mesh(sphere, nodeA); a.position.copy(p1); group.add(a);
      var b = new THREE.Mesh(sphere, nodeB); b.position.copy(p2); group.add(b);

      var dir = p2.clone().sub(p1);
      var rung = new THREE.Mesh(rod, rungMat);
      rung.position.copy(p1.clone().add(p2).multiplyScalar(0.5));
      rung.scale.set(1, dir.length(), 1);
      rung.quaternion.setFromUnitVectors(up, dir.clone().normalize());
      group.add(rung);
    }
    group.rotation.z = (opts.tilt == null ? 0.16 : opts.tilt);
    dnaCache = { sphere: sphere, rod: rod, materials: [nodeA, nodeB, rungMat] };
    return group;
  }

  function disposeHelix() {
    if (!dnaCache) return;
    try {
      dnaCache.sphere.dispose(); dnaCache.rod.dispose();
      dnaCache.materials.forEach(function (m) { m.dispose(); });
      if (dnaCache.particles) {
        dnaCache.particles.geo.dispose();
        dnaCache.particles.mat.dispose();
      }
      if (dnaCache.shell) {
        dnaCache.shell.geo.dispose();
        dnaCache.shell.materials.forEach(function (m) { m.dispose(); });
      }
    } catch (e) { /* noop */ }
    dnaCache = null;
  }

  /* Translucent faceted capsule that frames the hero helix. Purely decorative —
     it portrays no measured data and the UI labels it as such. */
  function buildShellMesh(THREE, radius) {
    var teal = cssVar("--teal-2", "#14b8a6");
    var geo = new THREE.IcosahedronGeometry(radius, 4);
    var glass = new THREE.MeshStandardMaterial({
      color: new THREE.Color(0xffffff), transparent: true, opacity: 0.06,
      roughness: 0.12, metalness: 0.0, flatShading: true, side: THREE.FrontSide, depthWrite: false
    });
    var wire = new THREE.MeshBasicMaterial({
      color: new THREE.Color(teal), transparent: true, opacity: 0.1, wireframe: true, depthWrite: false
    });
    var group = new THREE.Group();
    group.add(new THREE.Mesh(geo, glass));
    group.add(new THREE.Mesh(geo, wire));
    if (dnaCache) dnaCache.shell = { geo: geo, materials: [glass, wire] };
    return group;
  }

  /* Builds the renderer + loop for one helix inside `container`.
     Returns { play, pause, reset, reduce } or null when THREE is missing. */
  function helixScene(container, opts) {
    if (typeof THREE === "undefined") return null;
    var reduce = prefersReducedMotion();
    var renderer, scene, camera, group, raf = null, running = false, t = 0;
    var size = function () { return { w: container.clientWidth, h: container.clientHeight }; };

    renderer = new THREE.WebGLRenderer({ antialias: (opts && opts.antialias) !== false, alpha: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    var s = size();
    renderer.setSize(s.w || 1, s.h || 1, false);
    container.appendChild(renderer.domElement);

    scene = new THREE.Scene();
    camera = new THREE.PerspectiveCamera(opts && opts.fov ? opts.fov : 38, (s.w || 1) / (s.h || 1), 0.1, 200);
    camera.position.set(0, 0, (opts && opts.cameraZ) || 16);

    scene.add(new THREE.AmbientLight(0xffffff, 0.85));
    var key = new THREE.DirectionalLight(0xffffff, 0.9); key.position.set(6, 8, 12); scene.add(key);
    var rim = new THREE.PointLight(new THREE.Color(cssVar("--teal-2", "#14b8a6")), 1.1, 80); rim.position.set(-8, -4, 6); scene.add(rim);

    group = buildHelix(THREE, opts && opts.geometry);
    scene.add(group);

    var shellGroup = null;
    if (opts && opts.shell) {
      shellGroup = buildShellMesh(THREE, (opts.shellRadius) || 6);
      scene.add(shellGroup);
    }

    var onResize = function () {
      var d = size(); if (!d.w || !d.h) return;
      renderer.setSize(d.w, d.h, false);
      camera.aspect = d.w / d.h; camera.updateProjectionMatrix();
      if (reduce) renderer.render(scene, camera);
    };
    window.addEventListener("resize", onResize);

    var speed = (opts && opts.speed) || 0.006;
    var bob = (opts && opts.bob) == null ? 0.18 : opts.bob;
    var step = function () {
      t += speed;
      group.rotation.y = t;
      group.position.y = Math.sin(t * 0.9) * bob;
      if (shellGroup) shellGroup.rotation.y = -t * 0.5;
      renderer.render(scene, camera);
      raf = requestAnimationFrame(step);
    };
    var play = function () { if (!running && !reduce) { running = true; raf = requestAnimationFrame(step); } };
    var pause = function () { if (running) { running = false; if (raf) cancelAnimationFrame(raf); } };
    var reset = function () {
      t = 0; group.rotation.set(0, 0, (opts && opts.geometry && opts.geometry.tilt) == null ? 0.16 : opts.geometry.tilt);
      group.position.set(0, 0, 0);
      if (shellGroup) shellGroup.rotation.set(0, 0, 0);
      renderer.render(scene, camera);
    };

    renderer.render(scene, camera);

    if (reduce) return { play: function () {}, pause: function () {}, reset: reset, reduce: true };

    if ("IntersectionObserver" in window) {
      new IntersectionObserver(function (entries) {
        entries.forEach(function (e) { if (e.isIntersecting) play(); else pause(); });
      }, { threshold: 0.02 }).observe(container);
    }
    document.addEventListener("visibilitychange", function () { document.hidden ? pause() : play(); });

    return { play: play, pause: pause, reset: reset, reduce: false };
  }

  function mountDNA(host, shell) {
    if (!webglAvailable()) { fail(host, "WebGL is unavailable, so the animated helix cannot render."); return; }

    loadScript(THREE_URL).then(function () {
      var stage = shell.stage;
      var ctl;
      try {
        ctl = helixScene(stage, {});
        if (!ctl) { fail(host, "The 3D library could not be loaded."); return; }
      } catch (e) {
        disposeHelix();
        fail(host, "The 3D scene could not be initialised on this device.");
        return;
      }

      if (shell.reset) shell.reset.addEventListener("click", function () { ctl.reset(); ctl.play(); });
      if (shell.spin) shell.spin.addEventListener("click", function () {
        var paused = shell.spin.getAttribute("aria-pressed") === "true";
        shell.spin.setAttribute("aria-pressed", String(!paused));
        if (paused) ctl.play(); else ctl.pause();
      });

      host.classList.add("is-ready");
      if (!ctl.reduce) ctl.play();
    }).catch(function () { fail(host, "The 3D library could not be loaded from the network."); });
  }

  /* Bare, shell-less helix used by the landing hero decoration. */
  function mountBareHelix(el) {
    if (el.getAttribute("data-generx-ready") === "1") return;
    el.setAttribute("data-generx-ready", "1");

    var build = function () {
      var framed = el.hasAttribute("data-helix-shell");
      try {
        var ctl = helixScene(el, {
          speed: framed ? 0.005 : 0.006,
          bob: framed ? 0.16 : 0.18,
          antialias: true,
          cameraZ: framed ? 18 : 16,
          shell: framed,
          shellRadius: 6,
          geometry: framed
            ? { n: 22, turns: 3.6, radius: 2.0, rise: 0.5, nodeR: 0.3, tilt: 0.12 }
            : { n: 26, turns: 4.2, radius: 2.5, rise: 0.62, nodeR: 0.34, tilt: 0.16 }
        });
        if (ctl && !ctl.reduce) ctl.play();
      } catch (e) { el.innerHTML = ""; }
    };

    if (!webglAvailable()) return;
    loadScript(THREE_URL).then(function () {
      if (typeof THREE === "undefined") return;
      build();
    }).catch(function () { /* hero simply falls back to the CSS bloom */ });
  }

  /* --------------------------------------------- 3Dmol molecule/protein --- */

  function styleFor(viewer, model, style) {
    if (style === "sphere") {
      model.setStyle({}, { sphere: { scale: 0.85, colorscheme: "Jmol" } });
    } else if (style === "cartoon") {
      model.setStyle({}, { cartoon: { color: "spectrum", opacity: 1.0 } });
      model.setStyle({ hetflag: true }, { stick: { radius: 0.18, colorscheme: "Jmol" } });
    } else {
      model.setStyle({}, { stick: { radius: 0.16, colorscheme: "Jmol" }, sphere: { scale: 0.28 } });
    }
  }

  function mount3Dmol(host, shell) {
    var src = host.getAttribute("data-src");
    var type = shell.type;
    var format = (host.getAttribute("data-format") || (type === "protein" ? "pdb" : "sdf")).toLowerCase();
    var style = (host.getAttribute("data-style") || (type === "protein" ? "cartoon" : "stick")).toLowerCase();
    var reduce = prefersReducedMotion();

    if (!webglAvailable()) { fail(host, "WebGL is unavailable, so this molecular view cannot render."); return; }
    if (!src) { fail(host, "No structure reference is available for this record."); return; }

    var bg = "#0b1220";
    var chain = loadScript(MOL_URL).then(function () {
      if (typeof $3Dmol === "undefined") throw new Error("3Dmol unavailable");
      return fetch(src, { credentials: "same-origin" });
    }).then(function (res) {
      if (!res.ok) throw new Error("HTTP " + res.status);
      return res.text();
    }).then(function (data) {
      if (!data || data.length < 24) throw new Error("empty structure");
      var viewer = $3Dmol.createViewer(shell.stage, { backgroundColor: bg, backgroundAlpha: 0 });
      var model = viewer.addModel(data, format);
      styleFor(viewer, model, style);
      viewer.zoomTo();
      viewer.render();
      host.classList.add("is-ready");

      var onResize = function () { try { viewer.resize(); viewer.render(); } catch (e) {} };
      window.addEventListener("resize", onResize);

      if (shell.reset) shell.reset.addEventListener("click", function () {
        try { viewer.zoomTo(); viewer.render(); } catch (e) {}
      });
      if (shell.spin) shell.spin.addEventListener("click", function () {
        var on = shell.spin.getAttribute("aria-pressed") === "true";
        shell.spin.setAttribute("aria-pressed", String(!on));
        try { on ? viewer.spin(false) : viewer.spin("y", 0.6); } catch (e) {}
      });
      if (!reduce) { try { viewer.spin("y", 0.6); shell.spin && shell.spin.setAttribute("aria-pressed", "true"); } catch (e) {} }
      return viewer;
    });

    chain.catch(function (err) {
      fail(host, "The structure could not be retrieved (" + (err && err.message ? err.message : "network error") + ").");
    });
  }

  /* --------------------------------------------- 3D network (real data) --- */

  function mixColor(a, b, t) {
    var ca = new THREE.Color(a), cb = new THREE.Color(b);
    return ca.lerp(cb, t);
  }

  function readGraph(host) {
    var id = host.getAttribute("data-graph");
    if (!id) return null;
    var el = document.getElementById(id);
    if (!el) return null;
    try { return JSON.parse(el.textContent || "{}"); }
    catch (e) { return null; }
  }

  /* Node-link graph whose node size and edge weight encode a real,
     server-supplied numeric weight (e.g. permutation feature importance).
     It renders topology only — it is never presented as a causal graph. */
  function mountNetwork(host, shell) {
    if (!webglAvailable()) { fail(host, "WebGL is unavailable, so this network cannot render."); return; }
    var graph = readGraph(host);
    if (!graph || !graph.nodes || !graph.nodes.length) {
      fail(host, "No real feature data is available to build this network.");
      return;
    }

    loadScript(THREE_URL).then(function () {
      if (typeof THREE === "undefined") { fail(host, "The 3D library could not be loaded."); return; }
      var stage = shell.stage;
      try {
        var reduce = prefersReducedMotion();
        var w = stage.clientWidth || 480, h = stage.clientHeight || 320;
        var renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
        renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
        renderer.setSize(w, h, false);
        stage.appendChild(renderer.domElement);

        var scene = new THREE.Scene();
        var camera = new THREE.PerspectiveCamera(42, w / h, 0.1, 200);
        camera.position.set(0, 0, 15);

        scene.add(new THREE.AmbientLight(0xffffff, 0.9));
        var key = new THREE.DirectionalLight(0xffffff, 0.9); key.position.set(6, 8, 12); scene.add(key);
        var rim = new THREE.PointLight(new THREE.Color(cssVar("--violet", "#7c3aed")), 0.9, 90); rim.position.set(-8, -5, 7); scene.add(rim);

        var tealA = cssVar("--teal-2", "#14b8a6");
        var violet = cssVar("--violet", "#7c3aed");

        var nodes = graph.nodes.slice(0, 24);
        var weights = nodes.map(function (n) { return Math.max(Number(n.weight) || 0, 0); });
        var peak = Math.max.apply(null, weights.concat([0])) || 1;

        var group = new THREE.Group();
        var hubMat = new THREE.MeshStandardMaterial({
          color: new THREE.Color(cssVar("--teal-deep", "#115e59")),
          roughness: 0.3, metalness: 0.2,
          emissive: new THREE.Color(tealA), emissiveIntensity: 0.3
        });
        group.add(new THREE.Mesh(new THREE.SphereGeometry(0.6, 28, 28), hubMat));

        var up = new THREE.Vector3(0, 1, 0);
        var radius = 5.4, golden = Math.PI * (3 - Math.sqrt(5));
        for (var i = 0; i < nodes.length; i++) {
          var t = weights[i] / peak;
          var y = nodes.length === 1 ? 0 : 1 - (i / (nodes.length - 1)) * 2;
          var r = Math.sqrt(Math.max(0, 1 - y * y));
          var theta = golden * i;
          var pos = new THREE.Vector3(Math.cos(theta) * r, y * 0.72, Math.sin(theta) * r).multiplyScalar(radius);
          var color = mixColor(tealA, violet, t);

          var leafMat = new THREE.MeshStandardMaterial({
            color: color, roughness: 0.4, metalness: 0.1,
            emissive: color, emissiveIntensity: 0.16
          });
          var leaf = new THREE.Mesh(new THREE.SphereGeometry(0.16 + 0.26 * t, 20, 20), leafMat);
          leaf.position.copy(pos);
          group.add(leaf);

          var edgeMat = new THREE.MeshStandardMaterial({
            color: color, transparent: true, opacity: 0.16 + 0.55 * t, roughness: 0.6
          });
          var edge = new THREE.Mesh(
            new THREE.CylinderGeometry(0.015 + 0.05 * t, 0.015 + 0.05 * t, pos.length(), 8, 1, true),
            edgeMat
          );
          edge.position.copy(pos.clone().multiplyScalar(0.5));
          edge.quaternion.setFromUnitVectors(up, pos.clone().normalize());
          group.add(edge);
        }
        scene.add(group);

        var onResize = function () {
          var ww = stage.clientWidth || w, hh = stage.clientHeight || h;
          if (!ww || !hh) return;
          renderer.setSize(ww, hh, false);
          camera.aspect = ww / hh; camera.updateProjectionMatrix();
          if (reduce) renderer.render(scene, camera);
        };
        window.addEventListener("resize", onResize);

        var spin = 0, tiltX = 0, tiltY = 0, raf = null, running = false;
        var step = function () {
          spin += 0.004;
          group.rotation.y = spin + tiltY;
          group.rotation.x = tiltX;
          renderer.render(scene, camera);
          raf = requestAnimationFrame(step);
        };
        var play = function () { if (!running && !reduce) { running = true; raf = requestAnimationFrame(step); } };
        var pause = function () { if (running) { running = false; if (raf) cancelAnimationFrame(raf); } };
        var reset = function () {
          spin = 0; tiltX = 0; tiltY = 0;
          group.rotation.set(0, 0, 0);
          renderer.render(scene, camera);
        };

        stage.addEventListener("mousemove", function (e) {
          var b = stage.getBoundingClientRect();
          tiltY = (((e.clientX - b.left) / b.width) - 0.5) * 0.6;
          tiltX = (((e.clientY - b.top) / b.height) - 0.5) * 0.4;
        });
        stage.addEventListener("mouseleave", function () { tiltY = 0; tiltX = 0; });

        if (shell.reset) shell.reset.addEventListener("click", function () { reset(); play(); });
        if (shell.spin) shell.spin.addEventListener("click", function () {
          var paused = shell.spin.getAttribute("aria-pressed") === "true";
          shell.spin.setAttribute("aria-pressed", String(!paused));
          if (paused) play(); else pause();
        });

        renderer.render(scene, camera);
        host.classList.add("is-ready");

        if ("IntersectionObserver" in window) {
          new IntersectionObserver(function (entries) {
            entries.forEach(function (en) { if (en.isIntersecting) play(); else pause(); });
          }, { threshold: 0.02 }).observe(stage);
        }
        document.addEventListener("visibilitychange", function () { document.hidden ? pause() : play(); });
        if (!reduce) play();
      } catch (e) {
        fail(host, "The network scene could not be initialised on this device.");
      }
    }).catch(function () { fail(host, "The 3D library could not be loaded from the network."); });
  }

  /* ---------------------------------------------------------- fullscreen -- */

  function initFullscreen(host, shell) {
    if (!shell.full) return;
    shell.full.addEventListener("click", function () {
      try {
        if (document.fullscreenElement) document.exitFullscreen();
        else if (host.requestFullscreen) host.requestFullscreen();
        else if (host.webkitRequestFullscreen) host.webkitRequestFullscreen();
      } catch (e) { /* noop */ }
    });
  }

  /* ------------------------------------------------------- dispatch ------- */

  function initViewer(host) {
    if (host.getAttribute("data-generx-ready") === "1") return;
    host.setAttribute("data-generx-ready", "1");

    var shell = buildShell(host);
    initFullscreen(host, shell);

    if (shell.type === "dna") mountDNA(host, shell);
    else if (shell.type === "network") mountNetwork(host, shell);
    else mount3Dmol(host, shell);
  }

  /* ---------------------------------------------------- ambient DNA ------- */

  function initAmbient(el) {
    if (el.getAttribute("data-generx-ready") === "1") return;
    el.setAttribute("data-generx-ready", "1");
    var reduce = prefersReducedMotion();
    if (!webglAvailable()) return;
    try { if (getComputedStyle(el).display === "none") return; } catch (e) {}

    loadScript(THREE_URL).then(function () {
      if (typeof THREE === "undefined") { el.remove(); return; }
      try {
        var renderer = new THREE.WebGLRenderer({ antialias: false, alpha: true });
        renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
        renderer.setSize(el.clientWidth || window.innerWidth, el.clientHeight || window.innerHeight, false);
        el.appendChild(renderer.domElement);

        var scene = new THREE.Scene();
        var camera = new THREE.PerspectiveCamera(42, (el.clientWidth || 1) / (el.clientHeight || 1), 0.1, 200);
        camera.position.set(0, 0, 26);
        scene.add(new THREE.AmbientLight(0xffffff, 0.8));
        var key = new THREE.DirectionalLight(0xffffff, 0.7); key.position.set(8, 10, 14); scene.add(key);

        var group = buildHelix(THREE, { n: 40, turns: 6, radius: 4.2, rise: 0.66, nodeR: 0.4, tilt: 0.5 });
        scene.add(group);

        var onResize = function () {
          var w = el.clientWidth || window.innerWidth, h = el.clientHeight || window.innerHeight;
          renderer.setSize(w, h, false); camera.aspect = w / h; camera.updateProjectionMatrix();
        };
        window.addEventListener("resize", onResize);

        var raf = null, running = false, t = 0;
        var step = function () {
          t += 0.0022;
          group.rotation.y = t;
          renderer.render(scene, camera);
          raf = requestAnimationFrame(step);
        };
        var play = function () { if (!running && !reduce) { running = true; raf = requestAnimationFrame(step); } };
        var pause = function () { if (running) { running = false; if (raf) cancelAnimationFrame(raf); } };

        renderer.render(scene, camera);
        if (reduce) return;

        play();
        document.addEventListener("visibilitychange", function () { document.hidden ? pause() : play(); });
      } catch (e) { el.remove(); }
    }).catch(function () { el.remove(); });
  }

  /* ------------------------------------------------------------ boot ------ */

  function init(root) {
    var scope = root || document;
    scope.querySelectorAll("[data-generx-viewer]").forEach(initViewer);
    scope.querySelectorAll("[data-generx-helix]").forEach(mountBareHelix);
    scope.querySelectorAll("[data-dna-bg]").forEach(initAmbient);
  }

  window.generx3d = { init: init, loadScript: loadScript };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", function () { init(); });
  } else {
    init();
  }
})();
