# Migration runbook: template repos `DaveEdge1` → `paleopresto` (copy, not transfer)

Revised 2026-12-09. Scope: **repositories only, with standard names, by
copying.** Each repo is copied into paleopresto under its new name, and the
`DaveEdge1` original stays where it is, unchanged except for a "moved" note in
its README. The server then switches to the copies with one deploy.

The container images stay on Docker Hub (`davidedge/*`). The published run
repos hard-code those images, and `.github/workflows/dockerhub-keepalive.yml`
stops the 6-month deletion. The earlier transfer plan (with a forwarding stub
for presto-viz) is in git history at `f30e5704`; the combined repos + GHCR
plan is at `5a5cdd0b`.

`prestoServer` already lives at `paleopresto/prestoServer`.

## Why copy instead of transfer

- **No outage.** Nothing that calls the old names breaks, because the old
  names still exist. This matters most for presto-viz: about 30 published run
  repos, and every user repo, call
  `DaveEdge1/presto-viz/.github/workflows/presto-viz-reusable.yml@main` (four
  Temp12k runs use `@add-temp12k`). `uses:` does not follow transfer
  redirects, so a transfer needed a stub repo; copying doesn't.
- **Published runs keep their release source.** Every published 12k-DA run has
  `RELEASE_REPO="DaveEdge1/presto-holocene_da"`, which keeps working.
- **Template Pages sites keep their URLs.** Workflow-built Pages content lives
  in Actions artifacts, which a copy doesn't carry, so the copies link to the
  originals' sites instead of rebuilding them.
- **Rollback is one deploy** of the previous orchestrator image.

## Repos

Templates are named `presto-<method name on paleopresto.com>`.

| Original (stays) | Copy | History | Notes |
|---|---|---|---|
| `DaveEdge1/LMR2` | `paleopresto/presto-2k-DA` | **fresh** (`main` only) | template; original history is ~12 GB, too big to push |
| `DaveEdge1/presto-BayGMST` | `paleopresto/presto-2k-BayGMST` | full | template |
| `DaveEdge1/presto-holocene_da` | `paleopresto/presto-12k-DA` | full | template; `model-data-v1` release (~1.8 GB of `.nc`) copied |
| `DaveEdge1/presto-Temp12k_Composites` | `paleopresto/presto-12k-MultiMethod` | full | template |
| `DaveEdge1/lipd-downloads` | `paleopresto/presto-LiPD-Download` | full | template |
| `DaveEdge1/presto-template` | `paleopresto/presto-template` | full | template |
| `DaveEdge1/presto-viz` | `paleopresto/presto-viz` | full | reusable workflow; self-checkout repointed |
| `DaveEdge1/lipdverseR-union` | `paleopresto/lipdverseR-union` | full | installed by `run_update.R` |
| `DaveEdge1/presto-LMR-presto2k` | `paleopresto/presto-LMR-presto2k` | full | PReSto2k 2025 reference run, cited by presto-paper |
| `DaveEdge1/presto-LMR-Workshop_Exercise_1` | `paleopresto/presto-LMR-Workshop_Exercise_1` | full | workshop exercise |

"Full" means every branch and tag is pushed. Pull-request refs are not.

**Not copied:**
- `presto-graphem` stays at DaveEdge1 under its current name, by decision.
- Personal test recons (`presto-*-17…`), old 2023 repos, and the repro fork
  `presto-Temp12k-run-2026-10-08b` (it pins `DaveEdge1/presto-viz` by SHA,
  which keeps working).
- The published run repos already in paleopresto keep their names and keep
  calling `DaveEdge1/presto-viz`.

## What a copy doesn't bring, and how each is handled

| Item | Handling |
|---|---|
| "Template repository" flag | set on the six templates |
| Releases and their assets | recreated with the same tag, title, notes and assets: `presto-holocene_da` (`model-data-v1`, `presto-holocene_da_v0.0.0`), `LMR2` (`v1.0.0`–`v1.0.2`), `presto-template` and `presto-LMR-Workshop_Exercise_1` (`recon-*`) |
| Actions workflow permissions | copied (`write` on presto-BayGMST and lipdverseR-union, `read` elsewhere) |
| Actions secrets (`DOCKER_USERNAME`/`DOCKER_PASSWORD` on LMR2) | not copied: no workflow in the copy uses them |
| GitHub Pages | not enabled; homepages point to the originals' sites |
| Issues, stars, forks, Actions history | stay on the originals |
| LMR2's history and its other branches (`gh-pages`, `presto-test`, …) | stay on the original; the copy starts from one commit of the current `main` tree |

While history is pushed, Actions is disabled on each copy so that the push
doesn't start any workflow; it is re-enabled afterwards.

## Procedure

### Step 1: prepare (done)

- prestoServer branch `migrate-templates-to-paleopresto` (PR #59): registry
  (`presto/reconRegistry.json` + regenerated `reconLib.json` /
  `reconsTable.json`), `run_update.R`, local template copies, scripts, docs.
  `graph_em` is unchanged.
- Orchestrator image `davidedge/presto-orchestrator:v2026-12-09-migration`
  built and pushed. `:latest` is untouched.
- One patch commit per repo with its own-name refs (`TEMPLATE_REPO`,
  `CITATION.cff`, `RELEASE_REPO`, README/ADAPTING links) and
  `uses: paleopresto/presto-viz/...`. presto-viz has a commit on `main`,
  `add-temp12k` and `temp12k-2026-10-08b` that checks out
  `paleopresto/presto-viz` instead of itself, plus a docs commit on `main`.
  presto-BayGMST needs no patch.

### Step 2: make the copies (no user-visible change)

For each repo in the table:

- [ ] `gh repo create paleopresto/<new> --public` with the original's
      description; homepage = the original's Pages site, if it has one.
- [ ] Disable Actions on the copy.
- [ ] Push all branches and tags from a fresh `git clone --mirror` of the
      original (LMR2: one fresh commit of the patched `main` tree).
- [ ] Push the patch commit(s) on top.
- [ ] Set the template flag (templates), workflow permissions, and re-enable
      Actions.
- [ ] Recreate releases and upload their assets.
- [ ] Check: branches, tags and release assets match the original (sizes).

Order: presto-viz first (the templates' patches call it), then the rest.

### Step 3: switch the server

- [ ] Smoke test before deploying: create a repo from each of the five copied
      templates with `gh repo create <scratch> --template paleopresto/<new>`,
      confirm it has the expected files, then delete it.
- [ ] Tag the current `:latest` as `:pre-2026-12-09-migration`, then retag
      `v2026-12-09-migration` as `:latest` and push both.
- [ ] On the droplet (`/root/presto-production`):
      `docker compose -f docker-compose.do.yml pull presto-orchestrator && docker compose -f docker-compose.do.yml up -d --no-deps presto-orchestrator`.
- [ ] Merge PR #59.

### Step 4: verify

- [ ] Log in to the site with GitHub and create a LiPD Download recon (the
      fastest). The new repo should report
      `template_repository: paleopresto/presto-LiPD-Download`.
- [ ] Create a 12k-DA recon and let it run. This exercises the release
      download from `paleopresto/presto-12k-DA`, `paleopresto/presto-viz` and
      the template.

### Step 5: mark the originals

- [ ] Add a note at the top of each original's README:
      "Moved to https://github.com/paleopresto/<new>. This copy is kept so
      that existing runs keep working; new changes go to paleopresto."
      Nothing else in the originals changes; their workflows, releases and
      template flags stay, so old runs and links keep working.
- [ ] From now on, make changes only in the paleopresto copies. The one
      exception is a fix that published runs need in presto-viz: those runs
      call `DaveEdge1/presto-viz`, so the fix must go to both.

### Step 6: follow-ups outside prestoServer

- [ ] paleopresto-site: `contributing.html` and README links, and the README's
      `uses:` example.
- [ ] presto-paper: `manuscript/presto.tex:793` should cite
      `github.com/paleopresto/prestoServer`; the analysis notes cite
      `DaveEdge1/presto-LMR-presto2k` (still valid, but the paleopresto copy
      is now canonical).
- [ ] presto-recipes: the `runs/README.md` template table.
- [ ] prestoRecons: its legacy README links (low priority).
- [ ] Later, optionally: enable Pages on the copies and rebuild the demo sites
      under `paleopresto.github.io/<new>`.

## Rollback

- **Server:** put the orchestrator back on `:pre-2026-12-09-migration`, then
  pull and `up -d` it on the droplet. The originals are untouched, so this
  fully restores the old behavior.
- **Copies:** they are additive and can be deleted
  (`gh repo delete paleopresto/<new>`) once nothing points at them.
