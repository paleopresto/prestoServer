/**
 * Data Cleaning routes
 * Sits between the query page and the editor for filtered TSID paths.
 * Detects duplicate proxy records and lets the user review/remove them.
 */

const express = require('express');
const router = express.Router();
const fs = require('fs');
const path = require('path');
const axios = require('axios');
const YAML = require('yaml');
const config = require('../config');
const reconRegistry = require('../presto/reconRegistry');

const PROXY_ANALYSIS_URL = process.env.PROXY_ANALYSIS_URL || 'http://proxy-analysis:8090';
const queryDir = path.join(__dirname, '..', 'query');

// Cache the template once; the dedup strategy is injected per-request.
const datacleaningTemplate = fs.readFileSync(path.join(queryDir, 'datacleaning.html'), 'utf8');

// GET / - Serve the data cleaning page. Injects the recon's dedupStrategy so the
// client (datacleaningApp.js) can pick the right duplicate-ranking strategy
// without hardcoding recon names.
router.get('/', (req, res) => {
  const entry = reconRegistry.get(req.query.recon);
  const dedupStrategy = (entry && entry.dedupStrategy) || 'neutral';
  const html = datacleaningTemplate.replace(
    '<!--DEDUP_CONFIG-->',
    `<script>var DEDUP_STRATEGY = ${JSON.stringify(dedupStrategy)};</script>`
  );
  res.type('html').send(html);
});

// POST /analyze - Call proxy-analysis service and return results
router.post('/analyze', async (req, res) => {
  const { uniqueID, recon } = req.body;

  if (!uniqueID || !recon) {
    return res.status(400).json({ error: 'uniqueID and recon are required' });
  }

  const userReconDir = path.join(config.paths.userRecons, `${uniqueID}_${recon}`);
  const tsidsPath = path.join(userReconDir, 'TSIDs.json');

  if (!fs.existsSync(tsidsPath)) {
    return res.status(404).json({ error: 'TSIDs.json not found — query results may have expired' });
  }

  let tsids;
  try {
    tsids = JSON.parse(fs.readFileSync(tsidsPath, 'utf8')).TSIDs;
  } catch (err) {
    return res.status(500).json({ error: 'Failed to parse TSIDs.json' });
  }

  if (!Array.isArray(tsids) || tsids.length === 0) {
    return res.status(400).json({ error: 'No TSIDs found in TSIDs.json' });
  }

  // Optional user override of the spatial candidate gate (issue #51).
  const spatialKmBody = Number(req.body.spatialKm);
  const spatialOk = Number.isFinite(spatialKmBody) && spatialKmBody > 0 && spatialKmBody <= 500;

  try {
    const response = await axios.post(
      `${PROXY_ANALYSIS_URL}/analyze`,
      spatialOk ? { tsids, spatial_threshold_km: spatialKmBody } : { tsids },
      { timeout: 120000 } // 2 minutes — metadata download can be slow
    );
    res.json(response.data);
  } catch (err) {
    if (err.code === 'ECONNREFUSED' || err.code === 'ENOTFOUND') {
      return res.status(503).json({ error: 'Proxy analysis service is unavailable' });
    }
    console.error('proxy-analysis error:', err.message);
    res.status(502).json({ error: `Analysis failed: ${err.message}` });
  }
});

// GET /analyze-stream - SSE proxy: streams progress events from proxy-analysis
router.get('/analyze-stream', async (req, res) => {
  const { uniqueID, recon } = req.query;

  if (!uniqueID || !recon) {
    return res.status(400).json({ error: 'uniqueID and recon are required' });
  }

  const userReconDir = path.join(config.paths.userRecons, `${uniqueID}_${recon}`);
  const tsidsPath = path.join(userReconDir, 'TSIDs.json');

  if (!fs.existsSync(tsidsPath)) {
    return res.status(404).json({ error: 'TSIDs.json not found — query results may have expired' });
  }

  let tsids;
  try {
    tsids = JSON.parse(fs.readFileSync(tsidsPath, 'utf8')).TSIDs;
  } catch (err) {
    return res.status(500).json({ error: 'Failed to parse TSIDs.json' });
  }

  if (!Array.isArray(tsids) || tsids.length === 0) {
    return res.status(400).json({ error: 'No TSIDs found in TSIDs.json' });
  }

  // Set SSE headers
  res.setHeader('Content-Type', 'text/event-stream');
  res.setHeader('Cache-Control', 'no-cache');
  res.setHeader('Connection', 'keep-alive');
  res.setHeader('X-Accel-Buffering', 'no'); // disable nginx buffering
  res.flushHeaders();

  // Optional user override of the spatial candidate gate (issue #51),
  // passed by the client as ?spatial_km= on the SSE URL.
  const spatialKm = Number(req.query.spatial_km);
  const spatialOk = Number.isFinite(spatialKm) && spatialKm > 0 && spatialKm <= 500;

  try {
    const response = await axios.post(
      `${PROXY_ANALYSIS_URL}/analyze-stream`,
      spatialOk ? { tsids, spatial_threshold_km: spatialKm } : { tsids },
      { responseType: 'stream', timeout: 600000 } // 10 min — events flow continuously
    );

    // Pipe the SSE stream directly to the client
    response.data.pipe(res);

    // If the upstream stream errors mid-flight (proxy-analysis drops the
    // connection, etc.) the readable emits 'error'. With no listener that
    // throws as an uncaughtException and the global handler exits the whole
    // orchestrator — convert it to an SSE error frame and close instead.
    response.data.on('error', (streamErr) => {
      console.error('analyze-stream upstream error:', streamErr.message);
      if (!res.writableEnded) {
        res.write(`data: ${JSON.stringify({ phase: 'error', message: 'Analysis stream interrupted' })}\n\n`);
        res.end();
      }
    });
    // A client disconnect can make writes to res throw EPIPE; tear down upstream.
    res.on('error', () => response.data.destroy());

    // Clean up when client disconnects
    req.on('close', () => {
      response.data.destroy();
    });
  } catch (err) {
    if (err.code === 'ECONNREFUSED' || err.code === 'ENOTFOUND') {
      res.write(`data: ${JSON.stringify({ phase: "error", message: "Proxy analysis service is unavailable" })}\n\n`);
    } else {
      res.write(`data: ${JSON.stringify({ phase: "error", message: err.message })}\n\n`);
    }
    res.end();
  }
});

// POST /correlate - Compute Pearson + DTW for a specific group's TSIDs (on demand)
router.post('/correlate', async (req, res) => {
  const { tsids, display_unit } = req.body;

  if (!Array.isArray(tsids) || tsids.length < 1) {
    return res.status(400).json({ error: 'tsids array with at least 1 item is required' });
  }

  try {
    const payload = { tsids };
    if (typeof display_unit === 'string' && display_unit) payload.display_unit = display_unit;
    const response = await axios.post(
      `${PROXY_ANALYSIS_URL}/correlate`,
      payload,
      { timeout: 180000 }
    );
    res.json(response.data);
  } catch (err) {
    console.error('proxy-analysis correlate error:', err.message);
    res.status(502).json({ error: `Correlation failed: ${err.message}` });
  }
});

// POST /exact-duplicates - Find clusters of exact-duplicate records within the supplied spatial groups
router.post('/exact-duplicates', async (req, res) => {
  const { groups, include_near, near_threshold } = req.body;

  if (!Array.isArray(groups)) {
    return res.status(400).json({ error: 'groups array is required' });
  }

  try {
    const response = await axios.post(
      `${PROXY_ANALYSIS_URL}/exact-duplicates`,
      { groups, include_near: !!include_near, near_threshold: Number(near_threshold) || 0.99 },
      { timeout: 300000 }
    );
    res.json(response.data);
  } catch (err) {
    if (err.code === 'ECONNREFUSED' || err.code === 'ENOTFOUND') {
      return res.status(503).json({ error: 'Proxy analysis service is unavailable' });
    }
    console.error('proxy-analysis exact-duplicates error:', err.message);
    res.status(502).json({ error: `Exact-duplicate detection failed: ${err.message}` });
  }
});

// POST /exact-duplicates-stream - SSE streaming variant with per-group progress
router.post('/exact-duplicates-stream', async (req, res) => {
  const { groups, include_near, near_threshold } = req.body;

  if (!Array.isArray(groups)) {
    return res.status(400).json({ error: 'groups array is required' });
  }

  res.setHeader('Content-Type', 'text/event-stream');
  res.setHeader('Cache-Control', 'no-cache');
  res.setHeader('Connection', 'keep-alive');
  res.setHeader('X-Accel-Buffering', 'no');
  res.flushHeaders();

  try {
    const response = await axios.post(
      `${PROXY_ANALYSIS_URL}/exact-duplicates-stream`,
      { groups, include_near: !!include_near, near_threshold: Number(near_threshold) || 0.99 },
      { responseType: 'stream', timeout: 600000 }
    );

    response.data.pipe(res);

    // Without an 'error' listener an upstream mid-stream failure throws as an
    // uncaughtException and exits the process (see /analyze-stream).
    response.data.on('error', (streamErr) => {
      console.error('exact-duplicates-stream upstream error:', streamErr.message);
      if (!res.writableEnded) {
        res.write(`data: ${JSON.stringify({ phase: 'error', message: 'Duplicate scan stream interrupted' })}\n\n`);
        res.end();
      }
    });
    res.on('error', () => response.data.destroy());

    req.on('close', () => {
      response.data.destroy();
    });
  } catch (err) {
    if (err.code === 'ECONNREFUSED' || err.code === 'ENOTFOUND') {
      res.write(`data: ${JSON.stringify({ phase: 'error', message: 'Proxy analysis service is unavailable' })}\n\n`);
    } else {
      res.write(`data: ${JSON.stringify({ phase: 'error', message: err.message })}\n\n`);
    }
    res.end();
  }
});

// POST /dedup-stream - SSE proxy for the paper's deduplication (proxy-analysis
// dedup.py, a port of presto-recipes dedup.R) over the records kept in Step 1.
router.post('/dedup-stream', async (req, res) => {
  const { tsids, recon, options, window, recipe } = req.body || {};
  if (!Array.isArray(tsids) || tsids.length === 0) {
    return res.status(400).json({ error: 'tsids array is required' });
  }

  res.setHeader('Content-Type', 'text/event-stream');
  res.setHeader('Cache-Control', 'no-cache');
  res.setHeader('Connection', 'keep-alive');
  res.setHeader('X-Accel-Buffering', 'no');
  res.flushHeaders();

  try {
    const response = await axios.post(
      `${PROXY_ANALYSIS_URL}/dedup-stream`,
      { tsids, recon, options: (options && typeof options === 'object') ? options : null,
        window: Array.isArray(window) ? window : null,
        recipe: typeof recipe === 'string' ? recipe : null },
      { responseType: 'stream', timeout: 900000 } // cold LiPD fetches for large selections
    );

    response.data.pipe(res);

    // Without an 'error' listener an upstream mid-stream failure throws as an
    // uncaughtException and exits the process (see /analyze-stream).
    response.data.on('error', (streamErr) => {
      console.error('dedup-stream upstream error:', streamErr.message);
      if (!res.writableEnded) {
        res.write(`data: ${JSON.stringify({ phase: 'error', message: 'Deduplication stream interrupted' })}\n\n`);
        res.end();
      }
    });
    res.on('error', () => response.data.destroy());
    req.on('close', () => response.data.destroy());
  } catch (err) {
    const message = (err.code === 'ECONNREFUSED' || err.code === 'ENOTFOUND')
      ? 'Proxy analysis service is unavailable' : err.message;
    res.write(`data: ${JSON.stringify({ phase: 'error', message })}\n\n`);
    res.end();
  }
});

// GET /compilation-metadata - Proxy lipdverse compilation version dates
// (cached in-memory for the life of the process — the file changes rarely).
let _compilationMetaCache = null;
let _compilationMetaCacheAt = 0;
router.get('/compilation-metadata', async (req, res) => {
  const now = Date.now();
  const ONE_HOUR = 60 * 60 * 1000;
  if (_compilationMetaCache && (now - _compilationMetaCacheAt) < ONE_HOUR) {
    return res.json(_compilationMetaCache);
  }
  try {
    const response = await axios.get(
      'https://lipdverse.org/lipdverse/compilationMetadata.json',
      { timeout: 15000 }
    );
    _compilationMetaCache = response.data;
    _compilationMetaCacheAt = now;
    res.json(_compilationMetaCache);
  } catch (err) {
    console.error('compilation-metadata fetch error:', err.message);
    res.status(502).json({ error: 'Failed to fetch compilation metadata' });
  }
});

// GET /preload-status - Return which TSIDs are already cached (for ready indicators)
router.get('/preload-status', async (req, res) => {
  try {
    const response = await axios.get(`${PROXY_ANALYSIS_URL}/preload-status`, { timeout: 5000 });
    res.json(response.data);
  } catch (err) {
    // Non-fatal — client just won't update ready badges until next poll
    res.json({ readyTsids: [] });
  }
});

// POST /save-progress - Persist keep/remove state + notes and email the user a resume link
router.post('/save-progress', async (req, res) => {
  const {
    uniqueID, recon, urlParams,
    excludedTSIDs, excludedVariableNames, filterState,
    groupNotes, datasetNotes, savedDatasets, savedGroups,
    detectionThresholds, dedupRemoved, dedupRecipe,
  } = req.body;

  if (!uniqueID || !recon) {
    return res.status(400).json({ error: 'uniqueID and recon are required' });
  }

  const userReconDir = path.join(config.paths.userRecons, `${uniqueID}_${recon}`);
  if (!fs.existsSync(userReconDir)) {
    return res.status(404).json({ error: 'Session not found — uniqueID may have expired' });
  }

  const progress = {
    urlParams:             typeof urlParams === 'string' ? urlParams : '',
    excludedTSIDs:         Array.isArray(excludedTSIDs) ? excludedTSIDs : [],
    excludedVariableNames: Array.isArray(excludedVariableNames) ? excludedVariableNames : [],
    filterState:           (filterState && typeof filterState === 'object') ? filterState : null,
    // User-adjusted duplicate-detection thresholds (issue #51); null for
    // sessions saved before the feature existed.
    detectionThresholds:   (detectionThresholds && typeof detectionThresholds === 'object') ? detectionThresholds : null,
    groupNotes:            (groupNotes && typeof groupNotes === 'object') ? groupNotes : {},
    datasetNotes:          (datasetNotes && typeof datasetNotes === 'object') ? datasetNotes : {},
    savedDatasets:         Array.isArray(savedDatasets) ? savedDatasets : [],
    savedGroups:           Array.isArray(savedGroups) ? savedGroups : [],
    // TSIDs the dedup rules removed (as opposed to the user), so a resumed
    // session can re-run dedup on the Step 1 selection.
    dedupRemoved:          Array.isArray(dedupRemoved) ? dedupRemoved : [],
    // presto-recipes pool config the user chose for dedup; null = the default.
    dedupRecipe:           typeof dedupRecipe === 'string' ? dedupRecipe : null,
    savedAt:               new Date().toISOString(),
  };

  try {
    fs.writeFileSync(path.join(userReconDir, 'progress.json'), JSON.stringify(progress, null, 2));
  } catch (err) {
    console.error('Failed to write progress.json:', err);
    return res.status(500).json({ error: 'Failed to save progress' });
  }

  res.json({ success: true });
});

// GET /progress - Return saved progress if it exists
router.get('/progress', (req, res) => {
  const { uniqueID, recon } = req.query;
  if (!uniqueID || !recon) return res.status(400).json({ error: 'uniqueID and recon required' });

  const progressPath = path.join(config.paths.userRecons, `${uniqueID}_${recon}`, 'progress.json');
  if (!fs.existsSync(progressPath)) return res.json(null);

  try {
    res.json(JSON.parse(fs.readFileSync(progressPath, 'utf8')));
  } catch {
    res.json(null);
  }
});

// POST /email-progress - Send the user a resume link via email
router.post('/email-progress', async (req, res) => {
  const { uniqueID, recon, email, resumeUrl } = req.body;

  if (!uniqueID || !recon || !email || !resumeUrl) {
    return res.status(400).json({ error: 'uniqueID, recon, email, and resumeUrl are required' });
  }

  // Basic email validation
  if (!email.includes('@') || !email.includes('.')) {
    return res.status(400).json({ error: 'Invalid email address' });
  }

  try {
    const nodemailer = require('nodemailer');
    const transporter = nodemailer.createTransport({
      host:   config.smtp.host,
      port:   config.smtp.port,
      secure: config.smtp.port === 465,
      auth:   { user: config.smtp.user, pass: config.smtp.password },
    });

    await transporter.sendMail({
      from:    config.smtp.user,
      to:      email,
      subject: 'Your Presto data cleaning progress',
      html: `
        <p>Here is your resume link for the Presto data cleaning session:</p>
        <p><a href="${resumeUrl}">${resumeUrl}</a></p>
        <p style="color:#888;font-size:0.85em;">
          This link will restore your Keep / Remove selections and any notes you added.
          Session data is retained for <strong>30 days</strong>, so this link will remain
          valid until then.
        </p>
      `,
    });

    res.json({ success: true });
  } catch (err) {
    console.error('email-progress send error:', err.message);
    res.status(500).json({ error: 'Failed to send email: ' + err.message });
  }
});

// GET /state - Report whether prior cleaning artifacts already exist for this
// uniqueID. The page uses this on load to decide whether to re-run the SSE
// analysis or surface a "you already curated this" banner (the user got here
// via Back, or via /reuse).
router.get('/state', (req, res) => {
  const { uniqueID, recon } = req.query;
  if (!uniqueID || !recon) {
    return res.status(400).json({ error: 'uniqueID and recon required' });
  }

  const userReconDir = path.join(config.paths.userRecons, `${uniqueID}_${recon}`);
  const cleanedPath  = path.join(userReconDir, 'cleaned_TSIDs.json');
  const progressPath = path.join(userReconDir, 'progress.json');

  let hasCleaned = false;
  let hasProgress = false;
  let keptCount = 0;
  let removedCount = 0;
  let cleanedAt = null;

  try {
    if (fs.existsSync(cleanedPath)) {
      const stat = fs.statSync(cleanedPath);
      const data = JSON.parse(fs.readFileSync(cleanedPath, 'utf8'));
      hasCleaned = true;
      keptCount    = Array.isArray(data.TSIDs) ? data.TSIDs.length : 0;
      removedCount = Array.isArray(data.removedTSIDs) ? data.removedTSIDs.length : 0;
      cleanedAt = stat.mtime.toISOString();
    }
    if (fs.existsSync(progressPath)) hasProgress = true;
  } catch (err) {
    console.warn('GET /datacleaning/state read error:', err.message);
  }

  res.json({ hasCleaned, hasProgress, keptCount, removedCount, cleanedAt });
});

// POST /skip - Drop any prior cleaning artifacts (so the editor doesn't pick
// them up) and tell the client where to redirect. The client used to just
// navigate away, which silently re-applied the previous selection.
router.post('/skip', (req, res) => {
  const { uniqueID, recon } = req.body || {};
  if (!uniqueID || !recon) {
    return res.status(400).json({ error: 'uniqueID and recon required' });
  }

  const userReconDir = path.join(config.paths.userRecons, `${uniqueID}_${recon}`);
  for (const name of ['cleaned_TSIDs.json', 'cleaning_report.json', 'variable_filter.yaml', 'dedup_pairs.csv']) {
    const p = path.join(userReconDir, name);
    try {
      fs.unlinkSync(p);
      console.log(`Skip: removed ${name} for ${uniqueID}_${recon}`);
    } catch (err) {
      if (err && err.code !== 'ENOENT') {
        console.warn(`Skip: failed to remove ${p}:`, err.message);
      }
    }
  }

  res.json({ ok: true });
});

// Pairs as presto-recipes' baselines/dedup_decisions.csv (plus the rule and
// metrics), so they can be appended there as prior decisions.
function dedupPairsCsv(pairs) {
  const cols = ['TSid1', 'TSid2', 'keep1', 'keep2', 'decision_type', 'source', 'note',
                'rule', 'km', 'n', 'r', 'r_diff', 'rmse', 'rmse_diff'];
  const cell = (v) => {
    if (v === null || v === undefined) return 'NA';
    if (typeof v === 'boolean') return v ? 'TRUE' : 'FALSE';
    if (typeof v === 'number') return String(v);
    return `"${String(v).replace(/"/g, '""')}"`;
  };
  const rows = pairs.map(p => cols.map(c => cell(p[c])).join(','));
  return [cols.map(c => `"${c}"`).join(','), ...rows].join('\n') + '\n';
}

// POST /confirm - Save cleaned TSID selection, return redirect URL
router.post('/confirm', (req, res) => {
  const {
    uniqueID, recon, keptTSIDs, removedTSIDs, groupNotes, datasetNotes, cleaningGroups,
    variableFilterExcluded, excludedVariableKeys, includedVariableKeys, dedup,
  } = req.body;

  if (!uniqueID || !recon || !Array.isArray(keptTSIDs)) {
    return res.status(400).json({ error: 'uniqueID, recon, and keptTSIDs array are required' });
  }

  const userReconDir = path.join(config.paths.userRecons, `${uniqueID}_${recon}`);
  const cleanedPath = path.join(userReconDir, 'cleaned_TSIDs.json');

  try {
    // Merge variable-filter-excluded TSIDs into the single removedTSIDs list
    // so every downstream consumer (editor.js → lipdQueryJson → template)
    // sees one unified exclusion set.
    const vfExcluded = Array.isArray(variableFilterExcluded) ? variableFilterExcluded : [];
    const vfTsids = vfExcluded.map(e => e && e.tsid).filter(Boolean);
    const mergedRemoved = Array.from(new Set([
      ...(Array.isArray(removedTSIDs) ? removedTSIDs : []),
      ...vfTsids,
    ]));

    const payload = { TSIDs: keptTSIDs };
    if (mergedRemoved.length > 0) payload.removedTSIDs = mergedRemoved;
    if (vfTsids.length > 0) payload.variableFilterRemovedTSIDs = vfTsids;
    if (groupNotes && typeof groupNotes === 'object') {
      // Only persist non-empty notes
      const notes = Object.fromEntries(
        Object.entries(groupNotes).filter(([, v]) => typeof v === 'string' && v.trim())
      );
      if (Object.keys(notes).length > 0) payload.groupNotes = notes;
    }
    if (datasetNotes && typeof datasetNotes === 'object') {
      const dsNotes = Object.fromEntries(
        Object.entries(datasetNotes).filter(([, v]) => typeof v === 'string' && v.trim())
      );
      if (Object.keys(dsNotes).length > 0) payload.datasetNotes = dsNotes;
    }
    fs.writeFileSync(cleanedPath, JSON.stringify(payload, null, 2));
    console.log(`Saved cleaned_TSIDs.json: ${keptTSIDs.length} TSIDs for ${uniqueID}_${recon} (${vfTsids.length} excluded by variable filter)`);

    // Save the cleaning report (for inclusion in the repo). Schema:
    //   { groups: [...], datasetNotes?: { dataSetName: "note" } }
    // datasetNotes carries both user-typed dataset-level commentary and
    // auto-generated audit lines (e.g. perfect-duplicate auto-removals from
    // datacleaningApp.js). Older repos may have just the bare groups array;
    // readers (generate_readme.py, routes/reuse.js validator) accept both.
    // dedup (schema 2): the method that ran (presto-recipes commit, options),
    // the rule applied to every record it removed, and every duplicate pair
    // with its metrics, rule, reason and final decision (decidedBy "rule" or
    // "user"). The same pairs go to dedup_pairs.csv in the columns of
    // presto-recipes' baselines/dedup_decisions.csv, so a user's decisions
    // can be read back as prior decisions.
    const hasDedup = dedup && typeof dedup === 'object' && Array.isArray(dedup.pairs);
    if (!hasDedup) fs.rmSync(path.join(userReconDir, 'dedup_pairs.csv'), { force: true });
    const hasGroups = Array.isArray(cleaningGroups) && cleaningGroups.length > 0;
    const dsNotesForReport = (datasetNotes && typeof datasetNotes === 'object')
      ? Object.fromEntries(
          Object.entries(datasetNotes).filter(([, v]) => typeof v === 'string' && v.trim())
        )
      : {};
    const hasDsNotes = Object.keys(dsNotesForReport).length > 0;
    if (hasGroups || hasDsNotes || hasDedup) {
      const report = { groups: hasGroups ? cleaningGroups : [] };
      if (hasDsNotes) report.datasetNotes = dsNotesForReport;
      if (hasDedup) {
        report.schema = 2;
        report.dedup = dedup;
        fs.writeFileSync(path.join(userReconDir, 'dedup_pairs.csv'), dedupPairsCsv(dedup.pairs));
      }
      const reportPath = path.join(userReconDir, 'cleaning_report.json');
      fs.writeFileSync(reportPath, JSON.stringify(report, null, 2));
      console.log(`Saved cleaning_report.json: ${report.groups.length} groups, ${Object.keys(dsNotesForReport).length} dataset notes for ${uniqueID}_${recon}`);
    }

    // Write variable_filter.yaml describing the variable-filter decision so
    // the LMR / holocene_da workflows can inspect it. One file per recon dir;
    // committed to the user's repo by github.js.
    const excluded = Array.isArray(excludedVariableKeys) ? excludedVariableKeys : [];
    const included = Array.isArray(includedVariableKeys) ? includedVariableKeys : [];
    // Group excluded TSIDs by variableName for a readable YAML.
    const excludedByVariable = {};
    for (const e of vfExcluded) {
      if (!e || !e.tsid) continue;
      const k = (e.filterKey || e.variableName || 'unknown').toString();
      if (!excludedByVariable[k]) excludedByVariable[k] = [];
      excludedByVariable[k].push(e.tsid);
    }
    const variableFilter = {
      // Filter keys the user (or default blacklist) marked as excluded. These
      // are lowercased variableName values, with two synthetic keys for
      // thickness: `thickness:annual` (resolution ≤ 1 yr, varves) and
      // `thickness:nonannual` (all other thickness rows).
      excluded_variable_keys: excluded,
      // Filter keys that are present in the record set AND included (i.e.,
      // contributed TSIDs to the kept set). Useful for downstream sanity checks.
      included_variable_keys: included,
      // TSIDs dropped purely by the variable filter, grouped by filter key.
      // These are a subset of `removedTSIDs` in cleaned_TSIDs.json.
      excluded_tsids_by_variable: excludedByVariable,
      // Total TSIDs removed by the variable filter (sum across groups above).
      excluded_tsid_count: vfTsids.length,
    };
    const yamlStr =
      '# Variable filter decisions from the Presto data cleaning page.\n' +
      '# Generated automatically when the user clicks Continue.\n' +
      '#\n' +
      '# thickness:annual     = varve thickness rows with median resolution <= 1 yr\n' +
      '# thickness:nonannual  = all other thickness rows\n' +
      '#\n' +
      YAML.stringify(variableFilter);
    fs.writeFileSync(path.join(userReconDir, 'variable_filter.yaml'), yamlStr);
    console.log(`Saved variable_filter.yaml: ${excluded.length} excluded keys, ${included.length} included keys`);

    res.json({ success: true, keptCount: keptTSIDs.length });
  } catch (err) {
    console.error('Failed to write cleaned_TSIDs.json:', err);
    res.status(500).json({ error: 'Failed to save selection' });
  }
});

module.exports = router;
