# Migration runbook: template repos `DaveEdge1` → `paleopresto`

Revised 2026-12-09. Scope: **repositories only, with standard names.** The
container images stay on Docker Hub (`davidedge/*`) for now. The published run
repos hard-code those images, so Docker Hub has to stay alive in any case, and
`.github/workflows/dockerhub-keepalive.yml` stops the 6-month deletion. The
earlier combined repos + GHCR plan (2026-08-10) is in git history at
`5a5cdd0b` if the image move is taken up later.

`prestoServer` already lives at `paleopresto/prestoServer`.

## Repos

Templates are named `presto-<method name on paleopresto.com>`.

| Now | After | Notes |
|---|---|---|
| `DaveEdge1/LMR2` | `paleopresto/presto-2k-DA` | template, Pages on |
| `DaveEdge1/presto-BayGMST` | `paleopresto/presto-2k-BayGMST` | template, Pages on |
| `DaveEdge1/presto-holocene_da` | `paleopresto/presto-12k-DA` | template; hosts the `model-data-v1` release |
| `DaveEdge1/presto-Temp12k_Composites` | `paleopresto/presto-12k-MultiMethod` | template, Pages on |
| `DaveEdge1/lipd-downloads` | `paleopresto/presto-LiPD-Download` | template |
| `DaveEdge1/presto-template` | `paleopresto/presto-template` | template, Pages on |
| `DaveEdge1/presto-viz` | `paleopresto/presto-viz` | reusable workflow; **stub left at the old name** |
| `DaveEdge1/lipdverseR-union` | `paleopresto/lipdverseR-union` | installed by `run_update.R` |
| `DaveEdge1/presto-LMR-presto2k` | `paleopresto/presto-LMR-presto2k` | PReSto2k 2025 reference run, cited by presto-paper |
| `DaveEdge1/presto-LMR-Workshop_Exercise_1` | `paleopresto/presto-LMR-Workshop_Exercise_1` | workshop exercise |

**Not moving:**
- `presto-graphem` stays at DaveEdge1 under its current name, by decision; nothing about it changes, so it keeps working.
- Personal test recons (`presto-*-17…`), old 2023 repos, and the repro fork `presto-Temp12k-run-2026-10-08b`.
- The published run repos already in paleopresto keep their names.

Each move is one API call that transfers and renames together:
`gh api repos/DaveEdge1/<old>/transfer -f new_owner=paleopresto -f new_name=<new>`.
GitHub then redirects the old URL (web, git, API) to the new one.

## What keeps working through redirects

- Git clones, web links and API calls to the old names, including
  `remotes::install_github("DaveEdge1/lipdverseR-union")`.
- Release downloads. Every published HoloceneDA run repo has
  `RELEASE_REPO="DaveEdge1/presto-holocene_da"`; check this in step 5.
- The "Template repository" flag, releases, tags, issues and Actions all come
  across with the repo.
- OAuth login: the app is paleopresto's and doesn't change.
- Existing user reconstruction repos live in the users' own accounts. Their
  `uses: DaveEdge1/presto-viz/...` keeps working through the stub.

## What breaks, and how the plan handles it

1. **Creating a recon from a template fails after the template moves.**
   `createUsingTemplate` (`services/github.js`) 404s on a redirected slug. Fix:
   build the orchestrator image with the new registry **before** any template
   moves (step 1), then deploy it right after the templates move (step 4). The
   outage lasts minutes.
2. **`uses:` does not follow redirects.** Every published run repo (about 30
   in paleopresto) and every user repo calls
   `DaveEdge1/presto-viz/.github/workflows/presto-viz-reusable.yml@main`.
   Four Temp12k runs call `@add-temp12k` instead. Fix: a stub repo at
   `DaveEdge1/presto-viz` with branches `main` and `add-temp12k`. Each branch's
   workflow forwards to `paleopresto/presto-viz/...@<same branch>` with that
   branch's inputs. `main` has 10 inputs; `add-temp12k` has the first 5. There
   is one output, `visualization_artifact`, and no secrets or permissions.
   Callers pinned to a commit SHA cannot be stubbed; the only one is the
   DaveEdge1 repro fork, which gets repointed.
3. **presto-viz checks itself out by name.** `presto-viz-reusable.yml` does
   `actions/checkout` with `repository: DaveEdge1/presto-viz` on `main`,
   `add-temp12k` and `temp12k-2026-10-08b`. Once the stub exists, that name
   would fetch the stub. Fix all three branches to `paleopresto/presto-viz`
   **before** creating the stub. The `main` and `add-temp12k` checkouts have no
   `ref:`, so both run `main`'s scripts; this is unchanged.
4. **GitHub Pages URLs aren't redirected.** The four Pages-enabled templates
   re-publish at `paleopresto.github.io/<new name>`. Only the templates' own
   READMEs, plus presto-viz's GITHUB_PAGES_SETUP.md example, link to the old
   sites. The published run repos are already in paleopresto, so their Pages
   don't change.
5. **The production `.env.production` is not involved.** The anonymous GitHub
   App path, which uses the local `templates/` copies, isn't active in prod:
   the container doesn't see `GITHUB_APP_ID`.

## Procedure

### Step 1: prepare (nothing moves yet)

prestoServer branch `migrate-templates-to-paleopresto`:

- [ ] `presto/reconRegistry.json`: set `template.owner` to `paleopresto` and
      `template.name` to the new name for `lipdDownload`, `holocene_da`, `LMR`,
      `BayGMST` and `temp12k`; also update their `lib.github` URLs. Leave
      `graph_em` alone. Regenerate with `node presto/generateReconLib.js`.
- [ ] `run_update.R`: `paleopresto/lipdverseR-union`.
- [ ] Local template copies: in `templates/workflows/*.yml`, the presto-viz
      `uses:` and `RELEASE_REPO`; `templates/scripts/generate_readme.py`;
      `templates/Dockerfile` comments.
- [ ] `scripts/update_holocene_da_template.py`, `cleanup_lmr2_template.py`,
      `preprocess_models*.py` (slugs and release targets).
- [ ] `prestoForm/temp12k/*.yml` (they cite a nonexistent
      `DaveEdge1/presto-temp12k`), README, `.github/PULL_REQUEST_TEMPLATE.md`,
      `jsonEditor/package.json` (dead `DaveEdge1/jsonEditor` links), and the
      docs that name the templates.
- [ ] Leave every `davidedge/...` image reference as it is.
- [ ] Check: `git grep -n -i -E 'DaveEdge1/(LMR2|presto-holocene_da|presto-BayGMST|presto-Temp12k_Composites|lipd-downloads|presto-template|presto-viz|lipdverseR-union)'`
      shows only intentional hits (docs/archive, this runbook).
- [ ] Merge, build and push the orchestrator as
      `davidedge/presto-orchestrator:v<date>-migration` only. **Do not move
      `:latest` yet**, because prod would pick it up before the templates move.
- [ ] Pre-write each template's patch: its own-name refs
      (`scripts/generate_readme.py` `TEMPLATE_REPO`, `CITATION.cff`, README
      and Pages links, ADAPTING.md), and `uses: paleopresto/presto-viz/...`.
      Leave the `presto-holocene_da:local` docker tag names alone; they are
      local build names.
- [ ] Pre-write the stub's two workflow files.

### Step 2: low-risk moves (no caller depends on them by `uses:`)

- [ ] Transfer `lipdverseR-union`, `presto-LMR-presto2k`,
      `presto-LMR-Workshop_Exercise_1` and `presto-template`.
- [ ] Check that `presto-template` is still marked as a template.

### Step 3: presto-viz (do it in one sitting)

- [ ] Transfer it.
- [ ] Immediately fix the self-checkout on `main`, `add-temp12k` and
      `temp12k-2026-10-08b` (item 3 above).
- [ ] Create `DaveEdge1/presto-viz` (public) containing only the stub, with
      branches `main` and `add-temp12k`.
- [ ] Test it: from a scratch repo, call the stub at `@main` and at
      `@add-temp12k`. Then re-run the visualize workflow of one published run
      repo, e.g. `presto-LMR-run-presto2k-test-2026-11`.
- [ ] Repoint the repro fork's `visualize.yml` to
      `paleopresto/presto-viz/...@<new head of temp12k-2026-10-08b>`. Not
      `c8e26f1`: that commit still checks out `DaveEdge1/presto-viz` at
      `548e3f3`, which the stub doesn't have.
- [ ] Fix presto-viz's own docs: README `uses:` examples and links,
      GITHUB_PAGES_SETUP.md, and the `dataset_source_url` values in
      `1_format_data_daholocene_graphem.py`.

Between the transfer and the stub, `DaveEdge1/presto-viz` calls fail. Keep
that gap to a few minutes.

### Step 4: the five templates, then deploy

- [ ] Transfer and rename the five templates back to back.
- [ ] Deploy right away: retag `v<date>-migration` as `:latest`, then on the
      droplet (`/root/presto-production`):
      `docker compose -f docker-compose.do.yml pull presto-orchestrator && docker compose -f docker-compose.do.yml up -d --no-deps presto-orchestrator`.
- [ ] Check each new repo: "Template repository" is still ticked; on
      `presto-12k-DA`, the `model-data-v1` release and its `.nc` assets are
      there.
- [ ] Apply the pre-written patch to each template, one commit per repo.

### Step 5: verify

- [ ] Log in to the site with GitHub and create a LiPD Download recon (the
      fastest). The orchestrator log should show the repo being created from
      `paleopresto/presto-LiPD-Download`.
- [ ] Create a 12k-DA recon and let it run. This exercises the release
      download, presto-viz and the template.
- [ ] Release download through the old name:
      `gh release view model-data-v1 -R DaveEdge1/presto-holocene_da`.
- [ ] Pages: the four sites re-publish under `paleopresto.github.io/<new name>`.
      Run each template's Pages workflow once if a site doesn't appear.

### Step 6: follow-ups outside prestoServer

- [ ] paleopresto-site: `contributing.html` and README links, and the README's
      `uses:` example.
- [ ] presto-paper: `manuscript/presto.tex:793` should cite
      `github.com/paleopresto/prestoServer`; the analysis notes cite
      `DaveEdge1/presto-LMR-presto2k`.
- [ ] presto-recipes: the `runs/README.md` template table.
- [ ] prestoRecons: its legacy README links (low priority).
- [ ] The published run repos: leave them as published. They work through
      redirects and the stub.

## Rollback

- **Template creation:** transfer the template back with its old name
  (`gh api repos/paleopresto/<new>/transfer -f new_owner=DaveEdge1 -f new_name=<old>`)
  and put the orchestrator back on the previous image tag. A registry change
  alone can't undo it: the server 404s on a redirected slug.
- **presto-viz:** the stub is additive. To undo the move, delete the stub
  first, then transfer presto-viz back.
- Keep the registry change as a single commit, and each template patch as one
  commit, so each can be reverted on its own.
