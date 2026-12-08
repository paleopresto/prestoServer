# Migration runbook: `DaveEdge1` → `paleopresto` (repos + container registry)

Two migrations, one edit pass:

1. **GitHub repos** move from the personal account `DaveEdge1` to the
   organization [`paleopresto`](https://github.com/paleopresto) (which already
   owns the OAuth App and the `paleopresto.com` domain).
2. **Container images** move from Docker Hub (`davidedge/*`) to GitHub
   Container Registry (`ghcr.io/paleopresto/*`), with proper per-image
   package names and immutable version tags. Docker Hub becomes a legacy
   mirror that exists only for pre-migration user repos.

They are combined because the edit passes touch the same files (live template
workflows, `reconRegistry.json`, compose files, docs), and because GHCR
packages are namespaced to the *account*, not the repo — mirroring straight
into the `paleopresto` org avoids ever creating packages under a personal
namespace.

**Why GHCR:** no 6-month inactivity deletion (the Docker Hub policy that
motivated this) and free public packages served from GitHub's own
infrastructure. (Don't oversell rate limits: GitHub-hosted runners are
currently exempt from Docker Hub's anonymous pull limits via an IP-whitelist
arrangement — retention is the real driver.)

> This runbook was adversarially reviewed 2026-08-10; the review corrected the
> repo inventory (see step 3), the production deploy procedure (step 2/5), and
> the rollback logic. Facts marked "verified" were checked against the live
> GitHub/Docker Hub APIs on that date.

**Scope decisions baked into this plan:**

- **Six live template repos** move (LMR2, presto-holocene_da, lipd-downloads,
  presto-BayGMST, presto-Temp12k_Composites, presto-graphem), plus
  prestoServer, presto-template, presto-viz, and lipdverseR-union.
- **Canonical images move to `ghcr.io/paleopresto/*`** per the naming map.
  All image refs (workflow `docker run` lines, Dockerfile `FROM`s, compose,
  `build-and-push.sh`, `conTag`s) ARE edited in this migration.
- **Docker Hub `davidedge/*` is NOT deleted.** Pre-migration user repos
  hard-code `davidedge/...` refs; a sync workflow (step 7) keeps those images
  alive and updated.
- **`presto-viz` transfers, and a forwarding stub is recreated at
  `DaveEdge1/presto-viz`** (step 3) — reusable-workflow `uses:` does not
  follow redirects, and pre-migration user repos across **five** template
  families call it. Same philosophy as Docker Hub: canonical under the org,
  a legacy shim at the old name. (Simpler alternative if the stub feels
  fragile: don't transfer presto-viz at all.)
- **OAuth App, SMTP, and `paleopresto.com` are already under paleopresto** — no
  change. Encrypted `github_tokens` stay valid (same `client_id`); no user
  re-auth.

## What does NOT break (verified)

- **Existing user reconstruction repos** are created under each user's own
  account (`owner = userInfo.username`, `services/github.js:138`), never under
  DaveEdge1. Their `davidedge/...` image refs keep working via the Docker Hub
  sync (step 7), and their `uses: DaveEdge1/presto-viz/...` refs keep working
  via the forwarding stub (step 3). Their own GitHub Pages are untouched.
- **OAuth tokens / login** — tied to the unchanged paleopresto OAuth `client_id`.
- **`conTag` in `reconRegistry.json` is metadata only** — no server code reads
  it (verified by grep). Updating it is for accuracy, not correctness.
- **CI in this repo**: only `.github/workflows/dockerhub-keepalive.yml`
  (secretless — public pulls only). Nothing to recreate on transfer; replaced
  by the sync workflow in step 7.

## What DOES break, and when (plan around these)

1. **`createUsingTemplate` 404s against redirected templates**
   (`services/github.js:150`). From the moment a template repo transfers until
   the orchestrator is redeployed with the new registry, **creation of that
   method fails**. Step 2 pre-stages everything so this window is minutes, not
   days. In production the fix requires an **image rebuild + push + pull** —
   `docker-compose restart` only applies in dev where source is bind-mounted
   (prod ships code inside the orchestrator image; see
   `docs/production-runbook.md`).
2. **Reusable-workflow `uses:` does not follow transfer redirects** — hence
   the presto-viz stub. Live call sites (sweep-verified): `presto-holocene_da`
   `visualize.yml:210`, `LMR2` `visualize.yml:265`,
   `presto-Temp12k_Composites` `visualize.yml:117`, `presto-graphem`
   `visualize.yml:117`, `presto-template` `visualize.yml:117` — plus every
   pre-migration user repo's copy. **And presto-viz checks out ITSELF by
   hard-coded slug** (`presto-viz-reusable.yml:65`,
   `repository: DaveEdge1/presto-viz`) — must be fixed at transfer time,
   BEFORE the stub exists, or the canonical workflow will check out the stub
   instead of the real viz code (see step 3).
3. **GitHub Pages URLs are NOT redirected on transfer.** `has_pages: true`
   (verified) on LMR2, presto-BayGMST, presto-Temp12k_Composites,
   presto-graphem, presto-template — `daveedge1.github.io/<repo>` links die
   and the sites re-publish at `paleopresto.github.io/<repo>`. Inventory
   published links (papers, workshop materials, READMEs) in step 0.
4. **No redirect equivalent exists for registries** — nothing at `ghcr.io`
   answers for `davidedge/*`. That's why Docker Hub stays alive (step 7).

---

## Image naming map (Docker Hub → GHCR)

Proper per-image packages replace the `lipd_webapps` tag-as-image-name
pattern. All names lowercase (GHCR requirement). Every image gets a moving
`:latest` plus an immutable dated tag `:vYYYY-MM-DD` at each push; the initial
mirror stamps `:v2026-08-10`.

| Docker Hub (legacy) | GHCR package (canonical) | Used by |
|---|---|---|
| `davidedge/lmr2:latest` | `ghcr.io/paleopresto/lmr2` | LMR2 `cfr-custom.yml`, `visualize.yml` |
| `davidedge/lipd_webapps:lipdGenerator` | `ghcr.io/paleopresto/lipd-generator` | data-prep step in ALL seven template-family repos (six registry templates + presto-template) |
| `davidedge/lipd_webapps:holocene_da` | `ghcr.io/paleopresto/holocene-da` | `FROM` in presto-holocene_da `Dockerfile`; `templates/scripts/run_reconstruction.sh:12` default |
| `davidedge/lipd_webapps:lipdbase2` | `ghcr.io/paleopresto/lipd-base` | `FROM` in presto-Temp12k_Composites `Dockerfile` |
| `davidedge/lipd_webapps:lipdPickler` | `ghcr.io/paleopresto/lipd-pickler` | legacy server path, `getLipds/downloadLipds.js:211` |
| `davidedge/presto-orchestrator` | `ghcr.io/paleopresto/presto-orchestrator` | compose files, `scripts/build-and-push.sh` |
| `davidedge/presto-orchestrator-base` | `ghcr.io/paleopresto/presto-orchestrator-base` | `FROM` in `Dockerfile.orchestrator` |
| `davidedge/presto-nginx` | `ghcr.io/paleopresto/presto-nginx` | compose files, `build-and-push.sh` |
| `davidedge/presto-tile-server` | `ghcr.io/paleopresto/presto-tile-server` | compose files, `build-and-push.sh` |
| `davidedge/presto-proxy-analysis` | `ghcr.io/paleopresto/presto-proxy-analysis` | compose files, `build-and-push.sh` |

`presto-orchestrator-base` additionally keeps its dated `r-2026-05-06`-style
tags (mirror the existing one verbatim).

**Deliberately NOT mirrored** (stale/phantom refs — fix, don't migrate):

- `davidedge/lipd_webapps:temp12k` — live Temp12k builds locally
  `FROM lipdbase2`; only the drifted local template and the registry `conTag`
  mention it.
- `davidedge/lipd_webapps:baygmst` — **never existed on Docker Hub**
  (verified); BayGMST builds locally `FROM rocker/r-ver:4.4.1`.
- `davidedge/lipd_webapps:holocene_da_viz` — the default in
  `templates/scripts/generate_visualizations.sh:12`, but **no such tag exists
  on Docker Hub** (verified against the full 59-tag list). Reconcile that
  default against how the live visualize workflows actually invoke it
  (they pass `DOCKER_IMAGE` explicitly) before assuming anything needs
  mirroring.

---

## Ordered procedure

### Step 0 — Pre-flight

- [ ] Confirm you are an **owner** of the `paleopresto` org (transfer-in
      requires create-repo permission there).
- [ ] Org **package settings** allow public packages: `paleopresto → Settings →
      Packages → Public package creation` enabled (or do the visibility flips
      as an org owner).
- [ ] Create a **classic PAT** with `write:packages` (+ `read:packages`) for
      the one-off mirror in step 1. (Fine-grained PATs still don't reliably
      cover GHCR; the PAT can be revoked after step 1.)
- [ ] **Find where `davidedge/lmr2` is actually built.** No live LMR2 workflow
      pushes it (verified — the `sha-*` tags came from somewhere else, last
      push 2026-03-25). Identify the build source (deleted workflow? manual?)
      so step 6 can retarget it. Do not proceed past step 5 without an answer.
- [ ] **Inventory published GitHub Pages links** for the five `has_pages`
      repos (see "What DOES break" #3) — anywhere `daveedge1.github.io` is
      cited (papers, workshop docs, READMEs) needs a post-transfer update.
- [ ] Decide the `lipdverseR-union` handling: `run_update.R:63` installs
      `DaveEdge1/lipdverseR-union@prod-update-combined`. Plain
      `install_github` follows redirects, so transferring it is safe — but it
      must be on the transfer list (it is) and `run_update.R` updated (step 2).
- [ ] Note each repo's settings that transfer carries along automatically:
      releases, tags, Actions, the **"Template repository"** flag, issues.
      (Pages "transfers" but re-publishes at the new URL — see above.)
- [ ] If `paleopresto` has **OAuth App access restrictions** enabled, the
      template repos must be **public** (they are) — generating *from* a public
      template into a user's own account does not require org approval.

### Step 1 — Mirror images to GHCR (independent of the transfer — do it now)

Nothing references GHCR yet, so this step is zero-risk and reversible. Copy
manifests registry-to-registry (no rebuild, preserves digests):

```bash
echo "$GHCR_PAT" | docker login ghcr.io -u DaveEdge1 --password-stdin

# one invocation per row of the naming map, e.g.:
docker buildx imagetools create \
  --tag ghcr.io/paleopresto/lmr2:latest \
  --tag ghcr.io/paleopresto/lmr2:v2026-08-10 \
  davidedge/lmr2:latest

# ... lipd-generator, holocene-da, lipd-base, lipd-pickler,
#     the four presto-* images ...

docker buildx imagetools create \
  --tag ghcr.io/paleopresto/presto-orchestrator-base:latest \
  --tag ghcr.io/paleopresto/presto-orchestrator-base:r-2026-05-06 \
  davidedge/presto-orchestrator-base:r-2026-05-06
```

Then, for **each of the 10 packages** — this is the #1 GHCR footgun:

- [ ] Flip visibility to **public** (package page → Package settings → Change
      visibility). Packages are **private by default on first push**; until
      flipped, anonymous pulls fail with what looks like "manifest not found".
- [ ] Verify with an **anonymous** pull: `docker logout ghcr.io && docker pull
      ghcr.io/paleopresto/<name>:latest`.
- [ ] (Deferred to step 3, after repos exist under the org) grant **Actions
      write access**: package → Package settings → **Manage Actions access** →
      add the source repo with the **write** role. Note this is a *separate*
      setting from "connect repository" (which only controls README display) —
      without it, `GITHUB_TOKEN` pushes from that repo's workflows 403 even
      with `permissions: packages: write`.

### Step 2 — Pre-stage every prestoServer change (BEFORE any transfer)

Everything here is committed on a branch and the new orchestrator image is
built and pushed — but **nothing is deployed** and no repo is transferred yet.
This is what shrinks the step-3→5 creation outage to minutes.

Runtime (must, or creation 404s after transfer):

- [ ] `presto/reconRegistry.json` — set `template.owner` to `"paleopresto"`
      on **L28** (lipd-downloads), **L80** (presto-holocene_da), **L134**
      (LMR2), **L186** (presto-BayGMST), **L238** (presto-Temp12k_Composites),
      **L290** (presto-graphem). Fix `lib.github` URLs still on DaveEdge1:
      L180 (BayGMST), L232 (temp12k), L284 (graph_em).
- [ ] `conTag`s (metadata, fix while here): holocene_da →
      `ghcr.io/paleopresto/holocene-da`; LMR → `ghcr.io/paleopresto/lmr2:latest`;
      **BayGMST → `""`** (phantom — image never existed); **temp12k → `""`**
      (builds locally from lipd-base).
- [ ] Regenerate: `node presto/generateReconLib.js`; commit the regenerated
      `reconLib.json` / `reconsTable.json` / `reconTitles.json` (never
      hand-edit those).

Build/publish pipeline (miss this and prod silently freezes):

- [ ] **`scripts/build-and-push.sh:14`** — `REGISTRY="docker.io/davidedge"` →
      `REGISTRY="ghcr.io/paleopresto"`. This is the actual publish pipeline
      for all four prod images; the compose header tells operators to use it.
- [ ] `docker-compose.prod.yml` / `docker-compose.do.yml` — four
      `docker.io/davidedge/presto-*` → `ghcr.io/paleopresto/presto-*`.
- [ ] `Dockerfile.orchestrator` — `FROM ghcr.io/paleopresto/presto-orchestrator-base:r-2026-05-06`.
- [ ] `Dockerfile.orchestrator-base` — header build/push instructions → ghcr.
- [ ] `getLipds/downloadLipds.js:211` — → `ghcr.io/paleopresto/lipd-pickler:latest`.
- [ ] **Build + push the new orchestrator image now** (via the edited
      `build-and-push.sh`) so step 5 is pull-only.

Local template mirrors (same slug AND image edits as step 4 will make live;
reconcile against live first — the local copies are drifted):

- [ ] `templates/workflows/LMR.yml`, `LiPDDownload.yml`, `holocene_da.yml`
      (incl. `RELEASE_REPO` — live copy has it at ~L197),
      `holocene_da_visualize.yml` (`uses:` slug), `temp12k.yml`
      (stale `DOCKER_IMAGE: davidedge/lipd_webapps:temp12k` — reconcile
      against live `reconstruct.yml`).
- [ ] `templates/Dockerfile` (`FROM` holocene-da).
- [ ] `templates/scripts/run_reconstruction.sh:12` (DOCKER_IMAGE default →
      ghcr holocene-da), `generate_visualizations.sh:12` (default names the
      phantom `holocene_da_viz` — reconcile, see naming-map note),
      `generate_readme.py:23` (TEMPLATE_REPO slug).

Operational scripts:

- [ ] `scripts/update_holocene_da_template.py` (L14 `REPO`, plus docstring/
      README-body refs at L141, L145), `scripts/cleanup_lmr2_template.py`
      (L3, L11, L20), `scripts/preprocess_models.py` /
      `preprocess_models_standalone.py` (release-upload targets).
- [ ] `run_update.R:63` — `remotes::install_github("paleopresto/lipdverseR-union", ...)`.

Docs + cosmetics (do them to avoid drift; `docs/archive/*` stays as-is):

- [ ] `README.md` (diagram + L79), `WORKSHOP_INTRO.md`,
      `.github/PULL_REQUEST_TEMPLATE.md` (L19, L26), `test_lipd_to_pdb.sh:29`.
- [ ] `prestoForm/graph_em/configs.yml` + `querypathconfigs.yml`
      (presto-graphem slug); `prestoForm/temp12k/configs.yml` +
      `querypathconfigs.yml` (cite nonexistent `DaveEdge1/presto-temp12k` —
      point at `paleopresto/presto-Temp12k_Composites`);
      `prestoForm/query/configs.yml` (temp12k-regional-composites slug).
- [ ] `jsonEditor/package.json` L11/L16/L18 — **already dead links**
      (`DaveEdge1/jsonEditor` is 404, verified); point at
      `paleopresto/prestoServer` or drop the fields.
- [ ] docs: `production-runbook.md`, `digitalocean-runbook.md` (image lists,
      `build-and-push.sh` mentions, pinned-tag examples — note the cited
      `v2026-04-21`/`v2026-04-27` never existed on Docker Hub; use real tags),
      `adding-a-reconstruction.md` (conTag example), `presto_input_standards.md`,
      `getLipds/README.md`, `getLipds/lipdPickler/README.md`,
      `getLipds/lipdGenerator/Dockerfile` comments,
      `jsonEditor/LMR-parameter_constraints.md`.

Verification for this step (this catches what checklists miss — the
no-trailing-slash `docker.io/davidedge"` literal evades a `davidedge/` grep):

```bash
grep -riEn 'davidedge' --exclude-dir=docs/archive --exclude-dir=node_modules .
# every remaining hit must be: paleopresto.com/SMTP, docs/archive, or an
# intentional legacy-mirror mention (sync workflow, this runbook).
```

Also pre-write the six template-repo patches (step 4) locally now, so
applying them post-transfer is copy-paste.

> **Leave alone:** every `paleopresto.com` / `no-reply@paleopresto.com`
> reference (domain/SMTP, not GitHub owner) and `docs/archive/*`.

### Step 3 — Transfer the repos on GitHub

Do **prestoServer last** so you can edit and verify from the still-named local
clone. For each: `Settings → General → Transfer ownership → paleopresto`.

| Repo | Why it matters | Referenced from |
|---|---|---|
| `LMR2` | LMR template | registry L134 |
| `presto-holocene_da` | Holocene DA template **+ hosts `model-data-v1` release** | registry L80; live `holocene_da.yml` `RELEASE_REPO` |
| `lipd-downloads` | LiPD download template | registry L28 |
| `presto-BayGMST` | BayGMST template | registry L186 |
| `presto-Temp12k_Composites` | temp12k template (**is_template, verified**) | registry L238 |
| `presto-graphem` | GraphEM template (**enabled method — do not skip**) | registry L290; `prestoForm/graph_em/*.yml` |
| `presto-template` | canonical starting point | PR template, docs |
| `presto-viz` | reusable workflow dependency (4 call-site families) | `visualize*.yml` in 4 template repos |
| `lipdverseR-union` | installed by `run_update.R:63` | update pipeline |
| `prestoServer` | the app itself | `git remote`, README |

**Removed from the old plan's list** (verified 404 / wrong repo): 
`temp12k_template` and `jsonEditor` don't exist; `graphem` is an unrelated
2023 repo — the live template is `presto-graphem`. `temp12k-regional-composites`
is already under paleopresto — no action.

Immediately after transferring `presto-viz` — **order matters here**:

- [ ] **1. Fix the self-checkout FIRST**: in the now-transferred
      `paleopresto/presto-viz`, `presto-viz-reusable.yml:65` does an
      `actions/checkout` of `repository: DaveEdge1/presto-viz` (itself, by
      old slug). Change to `paleopresto/presto-viz`. Until the stub exists
      this works via redirect, but once the stub is created the old slug
      resolves to the stub repo — an unfixed workflow would check out the
      stub's near-empty tree instead of the viz code. Fix before stubbing.
- [ ] **2. Then create the forwarding stub** `DaveEdge1/presto-viz`: a new
      public repo containing only `.github/workflows/presto-viz-reusable.yml`
      with the same `workflow_call` inputs, whose single job `uses:
      paleopresto/presto-viz/.github/workflows/presto-viz-reusable.yml@main`
      passing all inputs through (nested reusable workflows are allowed).
      This keeps every pre-migration user repo's visualization working. Note:
      recreating at the old slug permanently kills the git redirect for
      presto-viz — acceptable once the self-checkout fix (above) is in.
- [ ] **3. Test the stub** from a scratch repo before proceeding.
- [ ] While in presto-viz, fix its docs/metadata refs (sweep-verified):
      `README.md` (uses: examples L37/L165, clone URLs L47, issues/discussions
      links L276-277, and L282's "prestoServer (private)" note),
      `GITHUB_PAGES_SETUP.md` (L71, L127, L140, L192-193),
      `1_format_data_daholocene_graphem.py` L164/L389 (`dataset_source_url`
      metadata that lands in published visualizations).

After each transfer, verify on the new repo:

- [ ] **Template repos** (all six + presto-template): the **"Template
      repository"** checkbox is still ticked (`Settings → General`).
- [ ] **`presto-holocene_da`**: the `model-data-v1` release + its `.nc` assets
      came across (`Releases` tab).
- [ ] **`presto-viz`**: `.github/workflows/presto-viz-reusable.yml` on `main`.
- [ ] Grant each GHCR package **Actions write access** to its new org repo
      (deferred item from step 1).

### Step 4 — Apply the pre-staged edits to the seven live template-family repos

Six registry templates **plus `presto-template`**, whose live workflows carry
the same lipdGenerator + presto-viz refs as the others. One commit per repo
covering owner slugs AND image refs (patches pre-written in step 2). Live
workflows are the source of truth — the local `templates/workflows/` copies
are drifted mirrors; never push a local copy over a live file wholesale.

The inventory below is **sweep-verified** (2026-08-10: shallow-cloned every
transferring repo and grepped for `davidedge|daveedge` case-insensitively —
note the two spellings share no substring: `davidedge` is the Docker Hub user,
`DaveEdge1`/`daveedge1.github.io` the GitHub owner; a single-pattern grep
misses half the refs).

**LMR2**
- [ ] `cfr-custom.yml` — lipdGenerator L115/166/178; lmr2 L214/231/244/297/354/396/412.
- [ ] `visualize.yml` — lmr2 L145/182/250; `uses:` presto-viz L265 (also
      delete the stale commented `@fix/cfr-dimension-order` ref at L264).
- [ ] `scripts/generate_readme.py:23` `TEMPLATE_REPO` — **operational**: the
      update-readme workflow regenerates README.md from it.
- [ ] Docs/docstrings: `README.md` L43/47; `scripts/compare_to_presto2k.py:10`;
      `validate_recon.py:11`.

**presto-holocene_da**
- [ ] `holocene_da.yml` — lipdGenerator L81/132; `RELEASE_REPO` L197; comment L181.
- [ ] `visualize.yml` — `uses:` presto-viz L210; comment L137.
- [ ] `Dockerfile:7` — `FROM ghcr.io/paleopresto/holocene-da:latest`.
- [ ] `scripts/generate_readme.py:23` (operational, as above).
- [ ] Docs/metadata: `CITATION.cff:29`; `README.md` L37/41; `CHANGELOG.md:20`;
      docstrings in `scripts/compare_to_temp12k_v102.py:10`,
      `scripts/validate_holocene_da.py:12`.

**lipd-downloads**
- [ ] `lipd-download.yml` — lipdGenerator L95/164/176.
- [ ] `scripts/generate_readme.py` — L21 `TEMPLATE_REPO` (operational) + L199
      (image name in generated README text).

**presto-BayGMST**
- [ ] `baygmst.yml` — lipdGenerator L90/120. (Only refs in the repo —
      otherwise clean.)

**presto-Temp12k_Composites**
- [ ] `reconstruct.yml` — lipdGenerator L86/116.
- [ ] `visualize.yml` — `uses:` presto-viz L117.
- [ ] `Dockerfile:11` — `FROM ghcr.io/paleopresto/lipd-base:latest` (+ comment L3).
- [ ] Docs/metadata: `ADAPTING.md` L8/10/58/65/112-114; `CITATION.cff:10`;
      `README.md` L46-48 (incl. the `daveedge1.github.io` Pages link — dies on
      transfer, see "What DOES break" #3).

**presto-graphem**
- [ ] `reconstruct.yml` — lipdGenerator L87/117.
- [ ] `visualize.yml` — `uses:` presto-viz L117.
- [ ] Docs/metadata: `ADAPTING.md` (same lines as Temp12k); `CITATION.cff:10`;
      `scripts/validate_graphem.py:14`; `README.md` L36-38 — currently points
      at **presto-template's** URLs (template-generation leftover); fix to
      presto-graphem's own paleopresto slugs while here.

**presto-template**
- [ ] `reconstruct.yml` — lipdGenerator L87/117.
- [ ] `visualize.yml` — `uses:` presto-viz L117.
- [ ] Docs/metadata: `ADAPTING.md` (same lines); `CITATION.cff:10`;
      `README.md` L36-38 (incl. Pages link).

(`presto-viz` edits happen in step 3. Sweep-verified **clean** — zero refs:
`lipdverseR-union` (both `master` and `prod-update-combined`) and
`paleopresto/temp12k-regional-composites`.)

Final check per repo after editing:

```bash
grep -riEn 'davidedge|daveedge' . --exclude-dir=.git
# remaining hits must be intentional (e.g. a changelog's historical note).
```

### Step 5 — Deploy (closes the creation outage)

- [ ] **Production**: pull + restart with the image already pushed in step 2 —
      per `docs/production-runbook.md` (the host runs podman-compose; there is
      no bind-mounted source in prod). `docker-compose restart` is only valid
      on the dev box.
- [ ] **Dev**: merge the step-2 branch; `docker-compose restart
      presto-orchestrator`.
- [ ] The outage window (template transfer → this deploy) should be minutes.
      Announce/schedule accordingly if users are active.

### Step 6 — Flip the remaining build pipelines

- [ ] `scripts/build-and-push.sh` already retargeted (step 2) — future presto-*
      pushes land on GHCR with dated + latest tags.
- [ ] **lmr2**: retarget whatever actually builds it (identified in step 0) to
      `ghcr.io/paleopresto/lmr2`, using `GITHUB_TOKEN` with
      `permissions: packages: write` if it's a workflow (Actions access was
      granted in step 3).
- [ ] **Manual push habits** (lipd_webapps-family images, orchestrator-base):
      new routine per image:
      `docker build -t ghcr.io/paleopresto/<name>:vYYYY-MM-DD -t ghcr.io/paleopresto/<name>:latest . && docker push --all-tags ghcr.io/paleopresto/<name>`.

### Step 7 — Replace the keep-alive with a GHCR→Hub sync

`.github/workflows/dockerhub-keepalive.yml` currently pulls Docker Hub tags to
reset their 6-month clocks. Once GHCR is canonical, replace it with a sync
mirroring canonical images back to their **legacy Docker Hub names** (naming
map reversed). Double duty: pre-migration user repos keep working AND keep
receiving algorithm updates; every sync push resets the Docker Hub retention
clock with zero reliance on bot traffic.

Same shape (twice-monthly cron + `workflow_dispatch`, matrix,
`fail-fast: false`), each job:

```bash
docker buildx imagetools create \
  --tag davidedge/lmr2:latest \
  ghcr.io/paleopresto/lmr2:latest
# ... etc per naming-map row (reversed)
```

- [ ] Add repo secrets `DOCKERHUB_USERNAME` / `DOCKERHUB_TOKEN` (Docker Hub
      access token, Read & Write) to `paleopresto/prestoServer` **after** the
      transfer. GHCR side needs no auth (public).
- [ ] Only the 10 canonical images sync. Legacy `temp12k`/`baygmst` tags are
      not needed (no user workflow pulls them — verified: those builds are
      local). Note the sync covers only mapped tags — `sha-*`, `main`,
      `presto-test` on lmr2 will eventually lapse; intentional.

### Step 8 — Verify

- [ ] **Smoke test, one method end-to-end with a real GitHub login:**
      `lipd-downloads` (fastest). Orchestrator logs show `Creating repository
      from template paleopresto/...`; the run's `docker run` pulls
      `ghcr.io/paleopresto/lipd-generator` anonymously.
- [ ] **Holocene DA full run** — exercises every ref class: model-data release
      from `paleopresto/presto-holocene_da`, the transferred `presto-viz`
      reusable workflow, the ghcr `FROM` layer, the lipd-generator pull.
- [ ] **GraphEM creation** — the method the old plan forgot; confirm
      `createUsingTemplate` succeeds from `paleopresto/presto-graphem`.
- [ ] **A pre-migration user repo**: re-run its visualize workflow — confirms
      the `DaveEdge1/presto-viz` stub forwards correctly.
- [ ] **Production**: `podman-compose ... pull` succeeds **unauthenticated**
      against ghcr (public packages need no login).
- [ ] Run the step-7 sync once via `workflow_dispatch`; confirm Docker Hub
      `tag_last_pushed` timestamps update
      (`hub.docker.com/v2/repositories/davidedge/<repo>/tags/`).
- [ ] Pages: confirm the five sites re-published under
      `paleopresto.github.io/*`; update the external links inventoried in
      step 0.
- [ ] OAuth login still works (it should — unchanged app).

---

## Rollback

- **The only real rollback for creation is transferring the template repos
  back to `DaveEdge1`.** Reverting `reconRegistry.json` to `DaveEdge1` does
  NOT work once a template has transferred — `createUsingTemplate` 404s
  against redirected slugs (the same caveat that drives this plan's ordering).
  If pausing mid-way, either finish step 5 for the already-transferred
  methods, or transfer those repos back.
- **Image refs are trivially revertible**: Docker Hub images are never
  deleted, so any `ghcr.io/paleopresto/...` edit can be reverted to
  `davidedge/...` file-by-file. Both registries serve identical digests.
- Keep the registry change (owner + conTags) in a single commit, and step 4 as
  one commit per template repo, so each is atomically revertible.
- The presto-viz stub is additive and safe to leave in place under any
  rollback scenario.
