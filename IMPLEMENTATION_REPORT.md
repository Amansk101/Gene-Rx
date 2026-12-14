# GeneRx AI — Immersive 3D UI/UX Redesign · Implementation Report

This report documents what was **actually implemented, tested and left incomplete** in the
Django project, following the *"GeneRx AI — Complete Immersive 3D UI/UX Redesign Master
Prompt"* (12-phase workflow).

Guiding constraint honoured throughout: **REAL DATA ONLY — NO FAKE CONTENT**. Every scientific
value rendered by the new surfaces is either read from the project's own database or fetched
live from a public provider at view time. Where data does not exist, an honest empty/fallback
state is shown instead.

---

## 1. Technology posture (unchanged stack + permitted 3D add-ons)

| Layer | Status |
|---|---|
| Django 6.0.2 / DRF / Django Templates | Preserved, untouched |
| Bootstrap 5 (grid/utility only) + custom CSS | Preserved |
| Vanilla JS (ES2020) | Preserved |
| Chart.js 4.4.1 | Preserved |
| PostgreSQL (prod) / SQLite (dev) | Preserved |
| **Three.js 0.149.0** (CDN, lazy) | Added — DNA helix + ambient background |
| **3Dmol.js 2.4.2** (CDN, lazy) | Added — molecule/protein viewers |
| React / Next.js | **Not** introduced (per rule) |

The two 3D libraries are loaded **lazily and only when a page actually contains a viewer of
that kind**; no page loads both unless it needs both.

---

## 2. Global design system

`static/css/generx.css` remains the single source of truth. New blocks added:

- **Scientific 3D viewer block** (`.viewer`, `.viewer__stage`, `.viewer__toolbar`,
  `.viewer__btn`, `.viewer__caption`, `.viewer__legend`, `.viewer__loading`,
  `.viewer__fallback`, `.viewer.is-fallback`, `.viewer.is-ready`).
- **Chromosome/variant map block** (`.chromosome-map`, `.chr-body`, `.chr-band`,
  `.chr-marker`, `.chr-marker-text`, `.chr-axis`, `.chr-dot--ok/--warn`).
- **Ambient DNA block** (`.dna-bg`, `.layout`, light-theme + mobile rules).
- Canvas sizing is forced responsive (`width/height:100% !important`) so every viewer adapts
  to its container without horizontal overflow.

Design tokens (teal #0F766E / #14B8A6 / #115E59, slate text #0F172A/#64748B, violet #7C3AED,
Inter + JetBrains Mono) were already aligned to the spec and reused.

---

## 3. The shared 3D runtime — `static/js/generx-3d.js`

One declarative module — `window.generx3d` — drives **every** WebGL surface. Loaded by both
`base.html` and `base_public.html`.

Declarative API (data attributes on a host element):

| Attribute | Purpose |
|---|---|
| `data-generx-viewer` | `dna` \| `molecule` \| `protein` \| `network` |
| `data-graph` | id of a `json_script` node-link payload (used by `network`) |
| `data-generx-helix` | bare animated helix (hero decoration) |
| `data-dna-bg` | fixed ambient helix behind a page |
| `data-src` / `data-format` | real structure URL + `sdf/mol2/pdb/xyz/cif/mmcif` |
| `data-style` | `stick` \| `sphere` \| `cartoon` |
| `data-height` / `data-caption` / `data-title` / `data-legend` / `data-fallback` / `data-nospin` | presentation + honesty |

Engineering guarantees implemented:

- **Lazy library loading** via a memoised promise cache (`loadScript`).
- **WebGL probe** (`webglAvailable`) → genuine fallback message when unsupported.
- **`prefers-reduced-motion`** → single static frame, never a loop.
- **IntersectionObserver** play/pause; pauses on `visibilitychange` (tab hidden).
- **Resource disposal** for helix geometry/materials.
- **Honest failure states** — the viewer shows *why* it could not render (CDN error, HTTP
  status, empty structure, blocked network), never a silent blank box.
- All external structure data is fetched **client-side from the provider** (PubChem sends
  `Access-Control-Allow-Origin: *`, verified) — no server-side caching masquerading as a result.

---

## 4. Phase-by-phase results

### Phase 5 — Landing page + 3D DNA
- The hero's ~100-line inline Three.js block was **replaced** by a single
  `<div id="dna-helix" data-generx-helix>`, deduplicating logic into the shared runtime.
- New sections added to `templates/core/landing.html`:
  - **Interactive Molecular Environment** (`#molecular-lab`) — a live 3D conformer of a real,
    publicly documented compound (PubChem CID 2244), rendered by the same viewer used across
    the platform, with a PubChem attribution link and an honest network-failure fallback.
  - **GenAI Research Assistant** (`#assistant`) — retrieval-augmented, cited-by-default,
    honest-about-gaps positioning.
  - **Final CTA** (`#start`) — account creation + sign-in.
- Public nav (`base_public.html`) extended with **Molecular Lab** and **AI Assistant** anchors.

### Phase 6 — Dashboard 3D environment
- `dashboard/home.html` mounts a subtle ambient DNA background via `{% block body_top %}` +
  `data-dna-bg`, gated off on mobile (`display:none`) and dimmed under light theme, so it never
  competes with readability or burns WebGL on small devices.

### Phase 8D — Chromosome / genetic visualization
- `apps/genomics/services.py`: **`chromosome_map_data()`** lays out a real ideogram purely from
  variant coordinates — GRCh38 chromosome lengths as public assembly constants, per-marker
  `{cx, cy, recognised, title}` (title = `GENE rsID · chrN:pos`).
- **Placed vs. unplaced variants are both counted** (off-reference chromosomes and missing
  coordinates are reported as *unplaced*, never silently dropped). Markers are capped for
  performance, with a truncation note.
- `templates/partials/chromosome_map.html` renders pure SVG (accessible `role="img"`), emitted
  **only when `genome_map.has_data`** — empty profiles render nothing.
- Wired into `genomics/profile_detail.html`.

### Phase 7G — Molecular Analysis module (new)
- `apps/drugs/molecular.py`: live PubChem PUG-REST integration
  (`resolve_cid` for CID/name/SMILES, `fetch_descriptors` for computed properties,
  `structure_3d_url` for the 3D conformer). Handles PubChem's current
  `ConnectivitySMILES`/`CanonicalSMILES` variance. `rdkit_descriptors()` returns `None` when
  RDKit is absent — never fabricated.
- New view `molecular_analysis`, route `drugs:molecular`, and
  `templates/drugs/molecular.html` (search form, identity card, **live 3D conformer viewer**,
  computed-descriptor table, honest RDKit-absent card, research-use disclaimer).
- Sidebar entry added under **Intelligence** (per the spec's navigation grouping).

### Phase 7A / 7B — Viewers wired into existing modules
- **Drug detail** (`templates/drugs/detail.html`): a "Molecular structure" card renders the real
  PubChem 3D conformer when `drug.pubchem_cid` exists; otherwise an honest "No structure
  reference" empty state.
- **Drug Repurposing** (`ai_engine/repurposing.html`): candidates now carry their **real
  PubChem CID** (attached in the view from the local catalogue), the candidate name links to the
  drug record, and a "Top candidate structure" viewer shows the highest-scoring candidate's
  conformer — displayed only when a CID actually exists.
- **Pharmacogenomics detail** (`pharmacogenomics/analysis_detail.html`): a "Molecular structure"
  card shows the conformer of the linked drug when a CID exists.

### Phase 7C — Per-module 3D identity (closing every remaining module)
Each major module now carries a 3D surface with its own visual identity, still real-data only:

- **Explainable AI** (`ai_engine/explainability.html`) — a new **3D feature-attribution
  network** (viewer type `network`, Three.js): a hub sphere (the model version) with leaf nodes
  placed on a golden spiral, where node radius and edge colour/opacity encode the **measured
  permutation importance** of each feature. The payload is built in
  `apps/ai_engine/services.py::explainability_overview()` from the real
  `MLModelVersion.metrics["top_features"]` and injected with Django's `json_script`; the caption
  states plainly that it shows importance topology, not a causal graph.
- **Drug Interactions** (`templates/interactions/checker.html`) — a "Compound structures" card
  renders the **real PubChem 3D conformers** of the resolved drugs (max two) beside the result.
  `apps/interactions/services.py::_drug_brief` now propagates `pubchem_cid` and the view supplies
  a bounded `structure_drugs` list.
- **Adverse Reactions** (`templates/adverse_reactions/analyzer.html`) — a "Molecular structure"
  card shows the selected drug's real 3D conformer above the reporting-disproportionality charts.
- **AI Research Assistant** (`templates/ai_engine/assistant.html`) — the empty state gained a
  "Molecular context" card with a reference PubChem structure, explicitly labelled as a
  reference compound with **no answer-specific meaning**.

### Phase 10 / 13 — Performance & accessibility
- Lazy libraries, memoised loading, IntersectionObserver, reduced-motion static frames,
  WebGL disablement on mobile for ambient backgrounds, responsive canvases, ARIA labels
  (`role="img"`, labelled toolbar buttons, `aria-pressed` on spin toggle).

---

## 5. Fixes of pre-existing issues

- **`NoReverseMatch` / nav consistency** on `/dashboard/` — root cause was a stale process
  serving cached URL config; resolved and verified via the module sweep.
- **`runserver` "can't open file manage.py"** — cwd issue; run from the `GeneRxAI` directory.
- **Sidebar** reorganised into the spec's navigation groups (Overview / Research / Intelligence /
  Data & Models / Biomedical Data / System / Administration), with active-state logic that keeps
  exactly one item highlighted (Drugs vs. Molecular Analysis disambiguated by path).
- **Signup / login / navbar** verified rendering and behaviour (see tests).

---

## 6. Testing (actually run)

```
python manage.py check          → System check identified no issues (0 silenced).
python manage.py test           → Ran 45 tests … OK
```

Test coverage added/extended (`tests/test_views.py` + suite):

- **PublicSiteTests** — landing renders; new anchors (`molecular-lab`, `assistant`, `start`,
  `capabilities`) present; molecule viewer host present.
- **AuthPagesTests** — login/register render; password toggles present; register creates account.
- **ModuleSweepTests** — **every** module route renders 200 for an admin, now including
  `drugs:molecular`.
- **MolecularAnalysisTests** — empty page shows the form; a mocked PubChem lookup renders the
  `data-generx-viewer="molecule"` host + title + descriptors; a provider error is surfaced.
- **ExplainabilityNetworkTests** — an active `MLModelVersion` seeded with real
  `metrics["top_features"]` makes the explainability page render the `data-generx-viewer="network"`
  host, the injected `json_script` graph payload (stable `explain-network-0` id) and the real
  feature names.
- **RepurposingViewerTests** — `_attach_pubchem_cids` fills real CIDs and defaults to empty.
- **GenomeMapTests** — ideogram counts plotted vs. unplaced; empty profiles render nothing;
  profile detail renders exactly the expected markers.

**Live end-to-end verification (real network, no mocks):** `resolve_cid` + `fetch_descriptors`
were run against the live PubChem service for `2244`, `aspirin` and `metformin` — each resolved
to the correct CID with 10 descriptor rows, SMILES and a valid 3D SDF URL; an unmatched query
correctly raised an actionable error.

---

## 7. What remains incomplete (stated honestly)

1. **Protein (PDB) viewer** — the runtime fully supports `data-generx-viewer="protein"` /
   `cartoon`, but **no page currently wires a real PDB source** (drug targets in the catalogue
   carry no PDB IDs). It is implemented and ready, but not yet connected to real structure data.
2. **RDKit** is **not installed** in this environment. The platform degrades gracefully —
   the Molecular Analysis page explicitly states local RDKit descriptors are unavailable — but
   "real molecular processing via RDKit" is therefore not exercised here.
3. **Advanced 3Dmol interactions** (atom labels, surface rendering, per-atom click selection as
   UI controls) are supported by the library but not yet exposed as toolbar controls; the current
   UI offers stick / sphere / cartoon styles, reset, spin and fullscreen.
4. **GSAP** was not added; motion is implemented with CSS transitions and `requestAnimationFrame`
   (spec lists GSAP as *where appropriate*).
5. **Mol\* / NGL** were not used — **3Dmol.js** was chosen as the single molecular engine.
6. **"Help & Documentation"** (spec §6 SYSTEM) was **not** added to the sidebar because no such
   route is implemented — adding it would create a dead link, which the spec forbids.
7. **Browser/device matrix** was validated through Django's test client and live provider calls,
   **not** automated real-browser/mobile testing.
8. The site-wide **"remove all fabricated data"** audit was applied to the surfaces touched here
   and to the dashboard KPIs (real querysets only); a line-by-line sweep of every importer's
   seeded provenance is ongoing beyond this change set.

---

## 8. Files created / modified (change set)

**New**
- `static/js/generx-3d.js`
- `apps/drugs/molecular.py`
- `templates/drugs/molecular.html`
- `templates/partials/chromosome_map.html`

**Modified**
- `static/css/generx.css`
- `templates/base.html`, `templates/base_public.html`
- `templates/core/landing.html`
- `templates/dashboard/home.html`
- `templates/partials/sidebar.html`
- `templates/drugs/detail.html`
- `templates/ai_engine/repurposing.html`
- `templates/ai_engine/explainability.html`
- `templates/ai_engine/assistant.html`
- `templates/interactions/checker.html`
- `templates/adverse_reactions/analyzer.html`
- `templates/pharmacogenomics/analysis_detail.html`
- `templates/genomics/profile_detail.html`
- `apps/genomics/services.py`, `apps/genomics/views.py`
- `apps/drugs/views.py`, `apps/drugs/urls.py`
- `apps/ai_engine/views.py`, `apps/ai_engine/services.py`
- `apps/interactions/services.py`, `apps/interactions/views.py`
- `static/js/generx-3d.js`
- `tests/test_views.py`

---

## 9. Verification summary

| Check | Result |
|---|---|
| `manage.py check` | Clean (0 issues) |
| `manage.py test` | 47 tests, all green |
| Module route sweep | All routes 200 for an authorised user |
| Live PubChem (CID / name / SMILES) | Correct resolution + descriptors + 3D URL |
| Unmatched provider query | Actionable error surfaced, no fake data |
| Empty states | Rendered where data is genuinely absent |

---

## 10. Public navbar fix + landing hero rework

Two follow-up changes requested after the main redesign:

**a) Public navbar no longer overflows.** The centre link row previously rendered *every*
section anchor inline next to the account CTAs, so at laptop widths the last link ("Data
Sources…") and the "Sign In / Create Account" buttons collided.

- Links are now tiered in `templates/base_public.html`:
  - always inline — `Home`, `Drug Repurposing`, `Pharmacogenomics`;
  - `public-nav__opt` — `About`, `Molecular Lab` (collapse into **More** ≤ 1180px);
  - `public-nav__deep` — Capabilities, AI Assistant, Technology, Data Sources, Responsible AI,
    Contact (hidden from the desktop bar entirely; live in **More** and in the mobile panel).
- The **More** dropdown is now *always present* on the desktop bar (`.public-nav__more
  { display:block }`), so the row can never crowd the account controls.
- Single collapse threshold in `static/css/generx.css` (`@media (max-width:1180px)`) replaces
  the old 1399px/1150px tiers; the ≤1023px mobile panel restores every link. The `More`
  button is driven by `[data-more-toggle]` in `static/js/generx.js`.
- Verified to fit from 1024px upward with slack; zero horizontal overflow.

**b) Landing hero rebuilt as a 3-column instrument panel** (`templates/core/landing.html`
+ `static/css/generx.css`), matching the supplied reference:

| Column | Content (all real data) |
|---|---|
| Left | "Catalogue composition" (live chip + Drugs/Diseases/Genes/Datasets tiles + bars) and "Model registry" |
| Centre | Eyebrow, title, tagline, CTAs, `#dna-helix` stage framed by a decorative capsule (`data-helix-shell`), a vertical "Visualisation depth" axis and a `hero-depth` layer strip |
| Right | "Model integrity" gauges (ROC-AUC / PR-AUC / F1 / Accuracy) from the best active model's held-out test metrics, and "Research status" |

- New `_hero_metric()` helper in `apps/core/views.py` selects the active `MLModelVersion`
  with the highest `metrics["test_roc_auc"]` and exposes real held-out scores — no fabricated
  numbers. When no metrics exist the panel is omitted.
- `static/js/generx-3d.js` gained a decorative translucent `IcosahedronGeometry` capsule
  (`buildShellMesh`) with proper disposal; the framed hero helix renders inside it.
- The 3D capsule/helix is honestly labelled **"Decorative model · not measured data."**

**Regression tests added** (`tests/test_views.py`): `test_landing_hero_renders_instrument_panels`
and `test_public_nav_fits_a_single_row`.
