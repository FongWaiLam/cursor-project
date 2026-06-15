import { google } from 'googleapis';
import fs from 'fs';
import path from 'path';
import { parse } from 'csv-parse/sync';

// ==================== CSV DATE HELPER ====================
function getLatestDateFromCSV() {
  const downloadsDir = '/home/holalam/Downloads';
  const files = fs.readdirSync(downloadsDir)
    .filter(f => f.startsWith('inventory_record_') && f.endsWith('.csv'))
    .map(f => ({
      name: f,
      time: fs.statSync(path.join(downloadsDir, f)).mtime.getTime()
    }))
    .sort((a, b) => b.time - a.time);

  if (files.length === 0) return null;

  const latestFile = path.join(downloadsDir, files[0].name);
  const content = fs.readFileSync(latestFile);
  const records = parse(content, {
    columns: true,
    skip_empty_lines: true,
    trim: true,
    bom: true
  });

  if (records.length === 0 || !records[0]['Transaction Date']) {
    console.log(`   ⚠️ CSV date column not found, falling back to DRT`);
    return null;
  }

  let maxDate = null;
  for (const r of records) {
    const dateStr = r['Transaction Date'];
    if (!dateStr) continue;
    const match = dateStr.match(/(\d{2})\/(\d{2})\/(\d{4})/);
    if (!match) continue;
    const [, day, month, year] = match;
    const d = new Date(parseInt(year), parseInt(month) - 1, parseInt(day));
    if (!maxDate || d > maxDate) maxDate = d;
  }
  return maxDate;
}

// ==================== CONFIG ====================
const KEY_PATH = '/home/holalam/Downloads/openclaw-access-494303-1dc2461ce02c.json';
const SHEET_ID = '13N3VxU3CzrE8vs_rFSkEC41yAQj8ZdbhVOTZKrt4x9o';
const OS = "'Overall Summary'";
const DRT = "'Disposal Rate Target'";

const keyData = JSON.parse(fs.readFileSync(KEY_PATH, 'utf8'));
const auth = new google.auth.JWT({
  email: keyData.client_email,
  key: keyData.private_key,
  scopes: ['https://www.googleapis.com/auth/spreadsheets']
});
const sheets = google.sheets({ version: 'v4', auth });

function colLetter(index) {
  let s = '', i = index;
  while (i >= 0) {
    s = String.fromCharCode(65 + (i % 26)) + s;
    i = Math.floor(i / 26) - 1;
  }
  return s;
}

const C_DM = 'A', C_AM = 'B', C_UM = 'C', C_SHOP = 'D', C_CAT = 'G';
const C_GMV = 'H', C_DISC = 'J', C_TDISP = 'U';

// ==================== MODE ====================
// 執行方式: node step15-dm-daily-tracking.mjs
// ⚠️ 此腳本必須在 Steps 2-5 之前執行！
// 流程: Step 14, 15 (自動凍結+寫公式) → Steps 1-5 (更新 OS) → Steps 6-18
// ❌ 不要在 Steps 2-5 之後才執行

console.log(`\n========== Step 15: DM Daily Tracking ==========\n`);

// ==================== DATE SETUP ====================
const today = new Date();
const year = today.getFullYear();
const month = today.getMonth() + 1;
const daysInMonth = new Date(year, month, 0).getDate();
const monthNames = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
const monthStr = monthNames[month - 1];
const tabSuffix = `${monthStr} ${year}`;
const dateStr = today.toISOString().split('T')[0];

const LEFT = 11;
const FIRST_DAY = LEFT;
const LAST_DAY = LEFT + daysInMonth - 1;
const MTD = LAST_DAY + 1;
const AVG = LAST_DAY + 2;
const CHG = AVG + 1;
const CHG_PCT = AVG + 2;
const firstDayCol = colLetter(FIRST_DAY);

const START_DAY_CONFIG = { 'May 2026': 16 };
const START_DAY = START_DAY_CONFIG[tabSuffix] || 1;

// Determine data date: primary source = downloaded CSV, fallback = DRT A10
console.log('1. 確定數據日期...');
const drtTitleRes = await sheets.spreadsheets.values.get({ spreadsheetId: SHEET_ID, range: `${DRT}!A10` });
const drtTitle = ((drtTitleRes.data.values || [[]])[0][0] || '');

let dataDate = new Date(year, month - 1, today.getDate());
const dateMatch = drtTitle.match(/As of (\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)/i);
if (dateMatch) {
  const day = parseInt(dateMatch[1]);
  const mIdx = ['jan','feb','mar','apr','may','jun','jul','aug','sep','oct','nov','dec'].indexOf(dateMatch[2].toLowerCase());
  if (mIdx >= 0) dataDate = new Date(year, mIdx, day);
}

// PRIMARY: read actual data date from downloaded CSV
const csvLatestDate = getLatestDateFromCSV();
if (csvLatestDate) {
  const csvDateStr = `${csvLatestDate.getFullYear()}/${csvLatestDate.getMonth()+1}/${csvLatestDate.getDate()}`;
  console.log(`   CSV latest date: ${csvDateStr}`);
  if (csvLatestDate.getMonth() + 1 === month && csvLatestDate.getFullYear() === year) {
    if (csvLatestDate >= dataDate) {
      dataDate = csvLatestDate;
      console.log(`   -> Using CSV date (newer or equal to DRT)`);
    } else {
      console.log(`   -> DRT date is newer, keeping DRT`);
    }
  } else {
    console.log(`   -> CSV date is in a different month, keeping DRT`);
  }
} else {
  console.log(`   -> CSV not available, using DRT date`);
}

const dataDay = dataDate.getDate();
const dataDateStr = `${dataDate.getFullYear()}/${dataDate.getMonth()+1}/${dataDay}`;
const todayColIdx = FIRST_DAY + dataDay - 1;
const todayCol = colLetter(todayColIdx);
const prevColIdx = todayColIdx - 1;
const prevCol = prevColIdx >= FIRST_DAY ? colLetter(prevColIdx) : null;

console.log(`   Data as of: ${dataDateStr} (Day ${dataDay})`);

// ==================== DCP MAPPING ====================
console.log('\n2. 讀取 DCP Mapping...');
const dcpData = await sheets.spreadsheets.values.get({ spreadsheetId: SHEET_ID, range: 'DCP Mapping!A2:H' });
const dcpRows = dcpData.data.values || [];

const shopInfo = {};
const dmSet = new Set();
const dmAmMap = new Map();

for (const r of dcpRows) {
  const code = (r[0] || '').toUpperCase().trim();
  const name = (r[1] || '').trim();
  const dm = (r[5] || '').trim();
  const am = (r[6] || '').trim();
  const um = (r[7] || '').trim();
  if (!code || !dm || !am || dm === 'DM') continue;
  shopInfo[code] = { name, dm, am, um };
  dmSet.add(dm);
  if (!dmAmMap.has(dm)) dmAmMap.set(dm, new Set());
  dmAmMap.get(dm).add(am);
}

const dmList = [...dmSet].sort();
const cats = ['Chilled', 'Frozen', 'Fruits', 'Grocery'];

const shopsByDm = new Map();
for (const dm of dmList) {
  shopsByDm.set(dm, Object.keys(shopInfo).filter(c => shopInfo[c]?.dm === dm).sort());
}

console.log(`   ${dmList.length} DMs: ${dmList.join(', ')}`);
for (const dm of dmList) {
  console.log(`   ${dm}: ${shopsByDm.get(dm).length} shops`);
}

// ==================== PROCESS EACH DM ====================
for (const dm of dmList) {
  const dmShops = shopsByDm.get(dm);
  const dmAms = [...dmAmMap.get(dm)].sort();
  const dmAmList = dmAms.map(am => ({ dm, am }));
  const tabName = `Daily - ${dm} - ${tabSuffix}`;

  console.log(`\n===== ${tabName} =====`);

  // Row layout
  const s1Start = 6;
  const s1End = s1Start + dmShops.length - 1;
  const catTitleRow = s1End + 2;
  const catDateRow = catTitleRow + 1;
  const catWeekdayRow = catDateRow + 1;
  const catHeaderRow = catWeekdayRow + 1;
  const catStart = catHeaderRow + 1;
  const catOverallRow = catStart + cats.length;
  const amTitleRow = catOverallRow + 2;
  const amDateRow = amTitleRow + 1;
  const amWeekdayRow = amDateRow + 1;
  const amHeaderRow = amWeekdayRow + 1;
  const amStart = amHeaderRow + 1;
  const amEnd = amStart + dmAmList.length - 1;

  const sp = await sheets.spreadsheets.get({ spreadsheetId: SHEET_ID });
  const tabExists = sp.data.sheets.some(s => s.properties.title === tabName);

  // ==================== CATCH-UP: Fix prevCol if it has formulas ====================
  if (tabExists && prevCol) {
    const prevFormulaRes = await sheets.spreadsheets.values.get({
      spreadsheetId: SHEET_ID,
      range: `'${tabName}'!${prevCol}${s1Start}:${prevCol}${s1Start}`,
      valueRenderOption: 'FORMULA'
    });
    const prevCellFormula = String((prevFormulaRes.data.values || [[null]])[0][0] || '');
    if (prevCellFormula.startsWith('=')) {
      console.log(`   🔧 CATCH-UP: prevCol ${prevCol} has formulas — correcting before freeze`);

      const rawCatchup = await sheets.spreadsheets.values.get({
        spreadsheetId: SHEET_ID, range: 'Raw!O2:T', valueRenderOption: 'UNFORMATTED_VALUE'
      });
      function isTargetDate(v) {
        const s = String(v || '');
        const dayStr = String(dataDay).padStart(2, '0');
        const monthStr = String(month).padStart(2, '0');
        return s.includes(`${dayStr}/${monthStr}/${year}`);
      }
      const targetRows = (rawCatchup.data.values || []).filter(r => isTargetDate(r[0]));

      const catchShopAE = {}, catchCatAE = {}, catchAmAE = {};
      for (const r of targetRows) {
        const shop = String(r[5] || '').trim();
        const disposal = parseFloat(r[4]) || 0;
        const cat = String(r[2] || '').trim();
        if (!shop) continue;
        const info = shopInfo[shop];
        if (!info || info.dm !== dm) continue;
        if (!catchShopAE[shop]) catchShopAE[shop] = 0;
        catchShopAE[shop] += -disposal;
        if (cat && cat !== 'NA') { if (!catchCatAE[cat]) catchCatAE[cat] = 0; catchCatAE[cat] += -disposal; }
        const key = info.am; if (!catchAmAE[key]) catchAmAE[key] = 0; catchAmAE[key] += -disposal;
      }

      const actualShopRes = await sheets.spreadsheets.values.get({
        spreadsheetId: SHEET_ID, range: `'${tabName}'!A${s1Start}:A${s1End}`, valueRenderOption: 'FORMATTED_VALUE'
      });
      const actualShops = (actualShopRes.data.values || []).map(r => String(r[0] || '').trim());
      const actualAMRes = await sheets.spreadsheets.values.get({
        spreadsheetId: SHEET_ID, range: `'${tabName}'!A${amStart}:B${amEnd}`, valueRenderOption: 'FORMATTED_VALUE'
      });
      const actualAMs = (actualAMRes.data.values || []).map(r => ({ dm: String(r[0]||'').trim(), am: String(r[1]||'').trim() }));

      const [catchShopRes, catchCatRes, catchAmRes] = await Promise.all([
        sheets.spreadsheets.values.get({ spreadsheetId: SHEET_ID, range: `'${tabName}'!${prevCol}${s1Start}:${prevCol}${s1End}`, valueRenderOption: 'UNFORMATTED_VALUE' }),
        sheets.spreadsheets.values.get({ spreadsheetId: SHEET_ID, range: `'${tabName}'!${prevCol}${catStart}:${prevCol}${catOverallRow}`, valueRenderOption: 'UNFORMATTED_VALUE' }),
        sheets.spreadsheets.values.get({ spreadsheetId: SHEET_ID, range: `'${tabName}'!${prevCol}${amStart}:${prevCol}${amEnd}`, valueRenderOption: 'UNFORMATTED_VALUE' }),
      ]);

      const catchWrites = [];
      for (let i = 0; i < actualShops.length; i++) {
        const code = actualShops[i]; if (!code) continue;
        const adCurrent = parseFloat(catchShopRes.data.values?.[i]?.[0]) || 0;
        const ae = catchShopAE[code] || 0;
        if (Math.abs(ae) > 0.001) catchWrites.push({ range: `'${tabName}'!${prevCol}${s1Start + i}`, values: [[adCurrent - ae]] });
      }
      for (let i = 0; i < cats.length; i++) {
        const cat = cats[i];
        const adCurrent = parseFloat(catchCatRes.data.values?.[i]?.[0]) || 0;
        const ae = catchCatAE[cat] || 0;
        if (Math.abs(ae) > 0.001) catchWrites.push({ range: `'${tabName}'!${prevCol}${catStart + i}`, values: [[adCurrent - ae]] });
      }
      const catOverallAD = parseFloat(catchCatRes.data.values?.[cats.length]?.[0]) || 0;
      const catOverallAE = cats.reduce((s, c) => s + (catchCatAE[c] || 0), 0);
      catchWrites.push({ range: `'${tabName}'!${prevCol}${catOverallRow}`, values: [[catOverallAD - catOverallAE]] });
      for (let i = 0; i < actualAMs.length; i++) {
        const { am } = actualAMs[i]; if (!am) continue;
        const adCurrent = parseFloat(catchAmRes.data.values?.[i]?.[0]) || 0;
        const ae = catchAmAE[am] || 0;
        if (Math.abs(ae) > 0.001) catchWrites.push({ range: `'${tabName}'!${prevCol}${amStart + i}`, values: [[adCurrent - ae]] });
      }
      if (catchWrites.length > 0) {
        await sheets.spreadsheets.values.batchUpdate({
          spreadsheetId: SHEET_ID, resource: { valueInputOption: 'USER_ENTERED', data: catchWrites }
        });
        console.log(`   ✅ Corrected ${catchWrites.length} prevCol values`);
      }
    }
  }

  // ==================== AUTO FREEZE ====================
  // 🔒 PROTECTION: Snapshot frozen values BEFORE any operation to verify integrity
  let frozenSnapshot = null;
  if (tabExists && prevCol) {
    // Step 1: Snapshot key frozen values (prevCol for category and AM rows)
    const snapCatRange = `'${tabName}'!${firstDayCol}${catStart}:${prevCol}${catOverallRow}`;
    const snapAMRange = `'${tabName}'!${firstDayCol}${amStart}:${prevCol}${amEnd}`;
    const [snapCat, snapAM] = await Promise.all([
      sheets.spreadsheets.values.get({ spreadsheetId: SHEET_ID, range: snapCatRange, valueRenderOption: 'UNFORMATTED_VALUE' }),
      sheets.spreadsheets.values.get({ spreadsheetId: SHEET_ID, range: snapAMRange, valueRenderOption: 'UNFORMATTED_VALUE' }),
    ]);
    frozenSnapshot = {
      cat: JSON.stringify(snapCat.data.values || []),
      am: JSON.stringify(snapAM.data.values || []),
      catRange: snapCatRange,
      amRange: snapAMRange,
    };
    console.log(`   📸 Snapshot frozen values for verification`);

    // Step 2: Freeze all previous daily columns (convert formulas to static values)
    console.log(`   Freezing ${firstDayCol}:${prevCol}...`);
    const freezeRange = `'${tabName}'!${firstDayCol}1:${prevCol}${amEnd}`;
    const freezeData = await sheets.spreadsheets.values.get({
      spreadsheetId: SHEET_ID,
      range: freezeRange,
      valueRenderOption: 'UNFORMATTED_VALUE'
    });

    const values = freezeData.data.values || [];
    const frozenValues = values.map(row =>
      row.map(c => (c === '' || c === undefined || c === null) ? 0 : c)
    );
    await sheets.spreadsheets.values.update({
      spreadsheetId: SHEET_ID,
      range: freezeRange,
      valueInputOption: 'USER_ENTERED',
      resource: { values: frozenValues }
    });

    // Step 3: Verify freeze worked — read back and compare
    const [verifyCat, verifyAM] = await Promise.all([
      sheets.spreadsheets.values.get({ spreadsheetId: SHEET_ID, range: snapCatRange, valueRenderOption: 'UNFORMATTED_VALUE' }),
      sheets.spreadsheets.values.get({ spreadsheetId: SHEET_ID, range: snapAMRange, valueRenderOption: 'UNFORMATTED_VALUE' }),
    ]);
    const catMatch = JSON.stringify(verifyCat.data.values || []) === frozenSnapshot.cat;
    const amMatch = JSON.stringify(verifyAM.data.values || []) === frozenSnapshot.am;
    if (!catMatch || !amMatch) {
      console.log(`   ❌ FREEZE VERIFICATION FAILED! Cat match: ${catMatch}, AM match: ${amMatch}`);
      console.log(`   ⚠️ Previous records may have been corrupted. Aborting this DM.`);
      continue; // Skip this DM tab
    }

    console.log(`   ✅ Frozen ${dm} daily columns (${firstDayCol} to ${prevCol}) — verified`);
  }

  // ==================== WRITE MODE ====================
  const isFirstRun = !tabExists;
  const writeColIdx = isFirstRun ? (FIRST_DAY + START_DAY - 1) : todayColIdx;
  const writeCol = isFirstRun ? colLetter(writeColIdx) : todayCol;
  const writePrevCol = (writeColIdx > FIRST_DAY) ? colLetter(writeColIdx - 1) : null;

  console.log(`   isFirstRun: ${isFirstRun}, writeCol: ${writeCol}, START_DAY: ${START_DAY}`);

  // ==================== CREATE TAB ====================
  if (isFirstRun) {
    console.log(`   Creating tab...`);
    await sheets.spreadsheets.batchUpdate({
      spreadsheetId: SHEET_ID,
      resource: { requests: [{ addSheet: { properties: { title: tabName } } }] }
    });

    const wkd = ['Sun','Mon','Tue','Wed','Thu','Fri','Sat'];
    const allRows = [];
    const emptyDaily = Array(daysInMonth).fill('');
    const emptySummary = ['', '', '', ''];

    // Section 1: By Shop
    allRows.push([`${dm} - O2O Disposal Tracking by Shop`, ...Array(LEFT-1).fill(''), ...emptyDaily, ...emptySummary]);
    allRows.push([`Data as of: ${dataDateStr} | Updated: ${dateStr}`, ...Array(LEFT-2).fill(''), 'Disposal Cost', ...emptyDaily, ...emptySummary]);
    const r3 = Array(LEFT).fill('');
    for (let d = 1; d <= daysInMonth; d++) r3.push(`${year}/${month}/${d}`);
    r3.push('MTD Total', 'Avg Daily', 'Chg', 'Chg %');
    allRows.push(r3);
    const r4 = Array(LEFT-1).fill('');
    r4.push(`${dm} Shops`);
    for (let d = 1; d <= daysInMonth; d++) r4.push(wkd[new Date(year, month-1, d).getDay()]);
    r4.push('', '', '', '');
    allRows.push(r4);
    const r5 = ['Shop Code','Shop Name','DM','AM','UM/SM','POS Cat','GMV','Disposal Cost','DOP (Overall Disposal) Rate','Target','vs Target'];
    r5.push(...emptyDaily, ...emptySummary);
    allRows.push(r5);
    for (const code of dmShops) {
      const info = shopInfo[code] || {};
      allRows.push([code, info.name||'', info.dm||'', info.am||'', info.um||'', '', ...Array(5).fill(''), ...emptyDaily, ...emptySummary]);
    }

    allRows.push(Array(LEFT + daysInMonth + 2).fill(''));

    // Section 2: By Category
    allRows.push([`${dm} - By Category`, ...Array(LEFT + daysInMonth + 1).fill('')]);
    // catDateRow: leave empty (no date serial numbers, Row 3 dates are sufficient)
    const cd = Array(LEFT).fill('');
    cd.push(...Array(daysInMonth).fill(''));
    cd.push('MTD Total', 'Avg Daily', 'Chg', 'Chg %');
    allRows.push(cd);
    const cw = Array(LEFT-1).fill('');
    cw.push(`${dm}`);
    for (let d = 1; d <= daysInMonth; d++) cw.push(wkd[new Date(year, month-1, d).getDay()]);
    cw.push('', '', '', '');
    allRows.push(cw);
    const ch = ['Category',...Array(5).fill(''),'GMV','Disposal Cost','DOP (Overall Disposal) Rate','Target','vs Target', ...emptyDaily, ...emptySummary];
    allRows.push(ch);
    for (const cat of cats) {
      allRows.push([cat, ...Array(10).fill(''), ...emptyDaily, ...emptySummary]);
    }
    allRows.push(['Overall', ...Array(10).fill(''), ...emptyDaily, ...emptySummary]);

    allRows.push(Array(LEFT + daysInMonth + 2).fill(''));

    // Section 3: By AM
    allRows.push([`${dm} - By AM`, ...Array(LEFT + daysInMonth + 1).fill('')]);
    // amDateRow: leave empty (no date serial numbers, Row 3 dates are sufficient)
    const ad = Array(LEFT).fill('');
    ad.push(...Array(daysInMonth).fill(''));
    ad.push('MTD Total', 'Avg Daily', 'Chg', 'Chg %');
    allRows.push(ad);
    const aw = Array(LEFT-1).fill('');
    aw.push(`${dm} AMs`);
    for (let d = 1; d <= daysInMonth; d++) aw.push(wkd[new Date(year, month-1, d).getDay()]);
    aw.push('', '', '', '');
    allRows.push(aw);
    const ah = ['DM','AM','#Shops',...Array(3).fill(''),'GMV','Disposal Cost','DOP (Overall Disposal) Rate',...Array(2).fill(''), ...emptyDaily, ...emptySummary];
    allRows.push(ah);
    for (const { am } of dmAmList) {
      const shopsCount = dmShops.filter(c => shopInfo[c]?.am === am).length;
      allRows.push([dm, am, shopsCount, ...Array(3).fill(''), ...Array(5).fill(''), ...emptyDaily, ...emptySummary]);
    }

    await sheets.spreadsheets.values.update({
      spreadsheetId: SHEET_ID,
      range: `'${tabName}'!A1`,
      valueInputOption: 'USER_ENTERED',
      resource: { values: allRows }
    });
    console.log(`   Created: ${tabName} (${allRows.length} rows)`);

    // Expand grid if needed
    const sp2 = await sheets.spreadsheets.get({ spreadsheetId: SHEET_ID });
    const newSheet = sp2.data.sheets.find(s => s.properties.title === tabName);
    if (newSheet) {
      const cols = newSheet.properties.gridProperties.columnCount || 10;
      const neededCols = CHG_PCT + 2;
      if (cols < neededCols) {
        await sheets.spreadsheets.batchUpdate({
          spreadsheetId: SHEET_ID,
          resource: { requests: [{
            updateSheetProperties: {
              properties: { sheetId: newSheet.properties.sheetId, gridProperties: { rowCount: 1000, columnCount: neededCols } },
              fields: 'gridProperties.rowCount,gridProperties.columnCount'
            }
          }]}
        });
        console.log(`   Expanded grid to ${neededCols} columns`);
      }
    }
  }

  // ==================== READ ACTUAL SHEET ORDER ====================
  // In !isFirstRun, the sheet row order may differ from dmShops order.
  // We MUST read actual A-column values and use them for formulas.
  let actualShops = [...dmShops];
  let actualAMs = [...dmAmList];
  if (!isFirstRun && tabExists) {
    const [shopRes, amRes] = await Promise.all([
      sheets.spreadsheets.values.get({ spreadsheetId: SHEET_ID, range: `'${tabName}'!A${s1Start}:A${s1End}`, valueRenderOption: 'FORMATTED_VALUE' }),
      sheets.spreadsheets.values.get({ spreadsheetId: SHEET_ID, range: `'${tabName}'!A${amStart}:B${amEnd}`, valueRenderOption: 'FORMATTED_VALUE' }),
    ]);
    const sheetShops = (shopRes.data.values || []).map(r => String(r[0] || '').trim()).filter(Boolean);
    const sheetAMs = (amRes.data.values || []).map(r => ({ dm: String(r[0] || '').trim(), am: String(r[1] || '').trim() })).filter(o => o.am);
    if (sheetShops.length > 0) actualShops = sheetShops;
    if (sheetAMs.length > 0) actualAMs = sheetAMs;
    if (sheetShops.length !== dmShops.length) {
      console.log(`   ⚠️ Sheet shop count (${sheetShops.length}) != dmShops count (${dmShops.length}). Using sheet order.`);
    }
    if (sheetAMs.length !== dmAmList.length) {
      console.log(`   ⚠️ Sheet AM count (${sheetAMs.length}) != dmAmList count (${dmAmList.length}). Using sheet order.`);
    }
  }

  // ==================== WRITE FORMULAS ====================
  console.log(`   Writing formulas...`);
  const writes = [];

  writes.push({ range: `'${tabName}'!A2`, values: [[`Data as of: ${dataDateStr} | Updated: ${dateStr}`]] });

  // --- Section 1: By Shop ---
  for (let i = 0; i < actualShops.length; i++) {
    const code = actualShops[i];
    const r = s1Start + i;

    writes.push({ range: `'${tabName}'!F${r}`, values: [[`=IF(COUNTUNIQUE(FILTER(${OS}!${C_CAT}:${C_CAT},${OS}!${C_SHOP}:${C_SHOP}="${code}"))=4,"All",COUNTUNIQUE(FILTER(${OS}!${C_CAT}:${C_CAT},${OS}!${C_SHOP}:${C_SHOP}="${code}"))&" cat")`]] });
    writes.push({ range: `'${tabName}'!G${r}`, values: [[`=SUMIFS(${OS}!${C_GMV}:${C_GMV},${OS}!${C_SHOP}:${C_SHOP},"${code}")`]] });
    writes.push({ range: `'${tabName}'!H${r}`, values: [[`=-SUMIFS(${OS}!${C_TDISP}:${C_TDISP},${OS}!${C_SHOP}:${C_SHOP},"${code}")`]] });
    writes.push({ range: `'${tabName}'!I${r}`, values: [[`=IF(G${r}>0,H${r}/G${r},0)`]] });
    writes.push({ range: `'${tabName}'!J${r}`, values: [[`=${DRT}!B7`]] });
    writes.push({ range: `'${tabName}'!K${r}`, values: [[`=IF(J${r}>0,I${r}-J${r},"")`]] });

    const baseFormula = `=-SUMIFS(${OS}!${C_TDISP}:${C_TDISP},${OS}!${C_SHOP}:${C_SHOP},"${code}")`;
    const dailyFormula = writePrevCol ? `${baseFormula}-SUM(L${r}:${writePrevCol}${r})` : baseFormula;
    writes.push({ range: `'${tabName}'!${writeCol}${r}`, values: [[dailyFormula]] });

    writes.push({ range: `'${tabName}'!${colLetter(MTD)}${r}`, values: [[`=SUM(${firstDayCol}${r}:${colLetter(LAST_DAY)}${r})`]] });
    writes.push({ range: `'${tabName}'!${colLetter(AVG)}${r}`, values: [[`=IF(${colLetter(MTD)}${r}>0,${colLetter(MTD)}${r}/${dataDay},0)`]] });
  }

  // Row 4: DM totals
  writes.push({ range: `'${tabName}'!G4`, values: [[`=SUM(G${s1Start}:G${s1End})`]] });
  writes.push({ range: `'${tabName}'!H4`, values: [[`=SUM(H${s1Start}:H${s1End})`]] });
  writes.push({ range: `'${tabName}'!I4`, values: [[`=IF(G4>0,H4/G4,0)`]] });
  writes.push({ range: `'${tabName}'!J4`, values: [[`=${DRT}!B7`]] });
  writes.push({ range: `'${tabName}'!K4`, values: [[`=IF(J4>0,I4-J4,"")`]] });
  writes.push({ range: `'${tabName}'!${writeCol}4`, values: [[`=SUM(${writeCol}${s1Start}:${writeCol}${s1End})`]] });
  writes.push({ range: `'${tabName}'!${colLetter(MTD)}4`, values: [[`=SUM(${firstDayCol}4:${colLetter(LAST_DAY)}4)`]] });
  writes.push({ range: `'${tabName}'!${colLetter(AVG)}4`, values: [[`=IF(${colLetter(MTD)}4>0,${colLetter(MTD)}4/${dataDay},0)`]] });

  // --- Section 2: By Category (filtered by DM) ---
  for (let i = 0; i < cats.length; i++) {
    const cat = cats[i];
    const r = catStart + i;
    const targetDRTrow = 3 + i;

    writes.push({ range: `'${tabName}'!G${r}`, values: [[`=SUMIFS(${OS}!${C_GMV}:${C_GMV},${OS}!${C_DM}:${C_DM},"${dm}",${OS}!${C_CAT}:${C_CAT},"${cat}")`]] });
    writes.push({ range: `'${tabName}'!H${r}`, values: [[`=-SUMIFS(${OS}!${C_TDISP}:${C_TDISP},${OS}!${C_DM}:${C_DM},"${dm}",${OS}!${C_CAT}:${C_CAT},"${cat}")`]] });
    writes.push({ range: `'${tabName}'!I${r}`, values: [[`=IF(G${r}>0,H${r}/G${r},0)`]] });
    writes.push({ range: `'${tabName}'!J${r}`, values: [[`=${DRT}!B${targetDRTrow}`]] });
    writes.push({ range: `'${tabName}'!K${r}`, values: [[`=IF(J${r}>0,I${r}-J${r},"")`]] });

    const baseFormula = `=-SUMIFS(${OS}!${C_TDISP}:${C_TDISP},${OS}!${C_DM}:${C_DM},"${dm}",${OS}!${C_CAT}:${C_CAT},"${cat}")`;
    const dailyFormula = writePrevCol ? `${baseFormula}-SUM(L${r}:${writePrevCol}${r})` : baseFormula;
    writes.push({ range: `'${tabName}'!${writeCol}${r}`, values: [[dailyFormula]] });

    writes.push({ range: `'${tabName}'!${colLetter(MTD)}${r}`, values: [[`=SUM(${firstDayCol}${r}:${colLetter(LAST_DAY)}${r})`]] });
    writes.push({ range: `'${tabName}'!${colLetter(AVG)}${r}`, values: [[`=IF(${colLetter(MTD)}${r}>0,${colLetter(MTD)}${r}/${dataDay},0)`]] });
  }

  // Category Overall
  const cr = catOverallRow;
  writes.push({ range: `'${tabName}'!G${cr}`, values: [[`=SUM(G${catStart}:G${catStart+cats.length-1})`]] });
  writes.push({ range: `'${tabName}'!H${cr}`, values: [[`=SUM(H${catStart}:H${catStart+cats.length-1})`]] });
  writes.push({ range: `'${tabName}'!I${cr}`, values: [[`=IF(G${cr}>0,H${cr}/G${cr},0)`]] });
  writes.push({ range: `'${tabName}'!J${cr}`, values: [[`=${DRT}!B7`]] });
  writes.push({ range: `'${tabName}'!K${cr}`, values: [[`=IF(J${cr}>0,I${cr}-J${cr},"")`]] });
  writes.push({ range: `'${tabName}'!${writeCol}${cr}`, values: [[`=SUM(${writeCol}${catStart}:${writeCol}${catStart+cats.length-1})`]] });
  writes.push({ range: `'${tabName}'!${colLetter(MTD)}${cr}`, values: [[`=SUM(${firstDayCol}${cr}:${colLetter(LAST_DAY)}${cr})`]] });
  writes.push({ range: `'${tabName}'!${colLetter(AVG)}${cr}`, values: [[`=IF(${colLetter(MTD)}${cr}>0,${colLetter(MTD)}${cr}/${dataDay},0)`]] });

  // Category weekday total
  writes.push({ range: `'${tabName}'!${writeCol}${catWeekdayRow}`, values: [[`=SUM(${writeCol}${catStart}:${writeCol}${catStart+cats.length-1})`]] });

  // --- Section 3: By AM ---
  for (let i = 0; i < actualAMs.length; i++) {
    const am = actualAMs[i].am;
    const r = amStart + i;
    const shopsCount = actualShops.filter(c => shopInfo[c]?.am === am).length;

    writes.push({ range: `'${tabName}'!C${r}`, values: [[shopsCount]] });
    writes.push({ range: `'${tabName}'!G${r}`, values: [[`=SUMIFS(${OS}!${C_GMV}:${C_GMV},${OS}!${C_DM}:${C_DM},"${dm}",${OS}!${C_AM}:${C_AM},"${am}")`]] });
    writes.push({ range: `'${tabName}'!H${r}`, values: [[`=-SUMIFS(${OS}!${C_TDISP}:${C_TDISP},${OS}!${C_DM}:${C_DM},"${dm}",${OS}!${C_AM}:${C_AM},"${am}")`]] });
    writes.push({ range: `'${tabName}'!I${r}`, values: [[`=IF(G${r}>0,H${r}/G${r},0)`]] });

    const baseFormula = `=-SUMIFS(${OS}!${C_TDISP}:${C_TDISP},${OS}!${C_DM}:${C_DM},"${dm}",${OS}!${C_AM}:${C_AM},"${am}")`;
    const dailyFormula = writePrevCol ? `${baseFormula}-SUM(L${r}:${writePrevCol}${r})` : baseFormula;
    writes.push({ range: `'${tabName}'!${writeCol}${r}`, values: [[dailyFormula]] });

    writes.push({ range: `'${tabName}'!${colLetter(MTD)}${r}`, values: [[`=SUM(${firstDayCol}${r}:${colLetter(LAST_DAY)}${r})`]] });
    writes.push({ range: `'${tabName}'!${colLetter(AVG)}${r}`, values: [[`=IF(${colLetter(MTD)}${r}>0,${colLetter(MTD)}${r}/${dataDay},0)`]] });
  }

  // AM All row
  writes.push({ range: `'${tabName}'!G${amWeekdayRow}`, values: [[`=SUM(G${amStart}:G${amEnd})`]] });
  writes.push({ range: `'${tabName}'!H${amWeekdayRow}`, values: [[`=SUM(H${amStart}:H${amEnd})`]] });
  writes.push({ range: `'${tabName}'!I${amWeekdayRow}`, values: [[`=IF(G${amWeekdayRow}>0,H${amWeekdayRow}/G${amWeekdayRow},0)`]] });
  writes.push({ range: `'${tabName}'!${writeCol}${amWeekdayRow}`, values: [[`=SUM(${writeCol}${amStart}:${writeCol}${amEnd})`]] });
  writes.push({ range: `'${tabName}'!${colLetter(MTD)}${amWeekdayRow}`, values: [[`=SUM(${firstDayCol}${amWeekdayRow}:${colLetter(LAST_DAY)}${amWeekdayRow})`]] });
  writes.push({ range: `'${tabName}'!${colLetter(AVG)}${amWeekdayRow}`, values: [[`=IF(${colLetter(MTD)}${amWeekdayRow}>0,${colLetter(MTD)}${amWeekdayRow}/${dataDay},0)`]] });

  // --- Comparison columns ---
  const startDateColIdx = FIRST_DAY + START_DAY - 1;
  const canCompare = prevColIdx > startDateColIdx;

  if (canCompare && prevCol) {
    const chgCol = colLetter(CHG);
    const chgPctCol = colLetter(CHG_PCT);

    // Row 4
    writes.push({ range: `'${tabName}'!${chgCol}4`, values: [[`=${todayCol}4-${prevCol}4`]] });
    writes.push({ range: `'${tabName}'!${chgPctCol}4`, values: [[`=IFERROR(IF(${prevCol}4<>0,${chgCol}4/${prevCol}4,""),"")`]] });

    // Section 1: Shops
    for (let i = 0; i < actualShops.length; i++) {
      const r = s1Start + i;
      writes.push({ range: `'${tabName}'!${chgCol}${r}`, values: [[`=${todayCol}${r}-${prevCol}${r}`]] });
      writes.push({ range: `'${tabName}'!${chgPctCol}${r}`, values: [[`=IFERROR(IF(${prevCol}${r}<>0,${chgCol}${r}/${prevCol}${r},""),"")`]] });
    }

    // Section 2: Category weekday + data + overall
    writes.push({ range: `'${tabName}'!${chgCol}${catWeekdayRow}`, values: [[`=${todayCol}${catWeekdayRow}-${prevCol}${catWeekdayRow}`]] });
    writes.push({ range: `'${tabName}'!${chgPctCol}${catWeekdayRow}`, values: [[`=IFERROR(IF(${prevCol}${catWeekdayRow}<>0,${chgCol}${catWeekdayRow}/${prevCol}${catWeekdayRow},""),"")`]] });
    for (const r of [...Array(cats.length + 1).keys()].map(i => catStart + i)) {
      writes.push({ range: `'${tabName}'!${chgCol}${r}`, values: [[`=${todayCol}${r}-${prevCol}${r}`]] });
      writes.push({ range: `'${tabName}'!${chgPctCol}${r}`, values: [[`=IFERROR(IF(${prevCol}${r}<>0,${chgCol}${r}/${prevCol}${r},""),"")`]] });
    }

    // Section 3: AM weekday + data
    writes.push({ range: `'${tabName}'!${chgCol}${amWeekdayRow}`, values: [[`=${todayCol}${amWeekdayRow}-${prevCol}${amWeekdayRow}`]] });
    writes.push({ range: `'${tabName}'!${chgPctCol}${amWeekdayRow}`, values: [[`=IFERROR(IF(${prevCol}${amWeekdayRow}<>0,${chgCol}${amWeekdayRow}/${prevCol}${amWeekdayRow},""),"")`]] });
    for (let i = 0; i < actualAMs.length; i++) {
      const r = amStart + i;
      writes.push({ range: `'${tabName}'!${chgCol}${r}`, values: [[`=${todayCol}${r}-${prevCol}${r}`]] });
      writes.push({ range: `'${tabName}'!${chgPctCol}${r}`, values: [[`=IFERROR(IF(${prevCol}${r}<>0,${chgCol}${r}/${prevCol}${r},""),"")`]] });
    }
  }

  // 🔒 PROTECTION: Verify writeCol does NOT overlap with frozen range
  if (tabExists && prevCol && writeColIdx <= prevColIdx) {
    console.log(`   ❌ SAFETY ABORT: writeCol (${writeCol}) <= prevCol (${prevCol})! Cannot write to already-frozen column.`);
    continue;
  }

  // Batch write
  await sheets.spreadsheets.values.batchUpdate({
    spreadsheetId: SHEET_ID,
    resource: { valueInputOption: 'USER_ENTERED', data: writes }
  });
  console.log(`   Wrote ${writes.length} values/formulas`);

  // 🔒 PROTECTION: Post-write verification — frozen values must be unchanged
  if (frozenSnapshot) {
    const [postCat, postAM] = await Promise.all([
      sheets.spreadsheets.values.get({ spreadsheetId: SHEET_ID, range: frozenSnapshot.catRange, valueRenderOption: 'UNFORMATTED_VALUE' }),
      sheets.spreadsheets.values.get({ spreadsheetId: SHEET_ID, range: frozenSnapshot.amRange, valueRenderOption: 'UNFORMATTED_VALUE' }),
    ]);
    const postCatMatch = JSON.stringify(postCat.data.values || []) === frozenSnapshot.cat;
    const postAMMatch = JSON.stringify(postAM.data.values || []) === frozenSnapshot.am;
    if (!postCatMatch || !postAMMatch) {
      console.log(`   ❌ POST-WRITE VERIFICATION FAILED! Frozen data was altered!`);
      console.log(`   ⚠️ Cat match: ${postCatMatch}, AM match: ${postAMMatch}`);
    } else {
      console.log(`   🔒 Post-write verification OK — previous records intact`);
    }
  }

  // ==================== FORMULA CONSISTENCY CHECK ====================
  // Auto-detect mismatch: SUMIFS criteria must match the row's shop/cat/AM
  console.log(`   Checking formula consistency...`);
  let formulaErrors = 0;

  // Check Section 1: By Shop
  const checkShopCodes = await sheets.spreadsheets.values.get({
    spreadsheetId: SHEET_ID, range: `'${tabName}'!A${s1Start}:A${s1End}`, valueRenderOption: 'FORMATTED_VALUE'
  });
  const sheetShopCodes = (checkShopCodes.data.values || []).map(r => String(r[0] || '').trim());
  const checkShopFormulas = await sheets.spreadsheets.values.get({
    spreadsheetId: SHEET_ID, range: `'${tabName}'!${firstDayCol}${s1Start}:${colLetter(LAST_DAY)}${s1End}`, valueRenderOption: 'FORMULA'
  });
  const shopFormulaRows = checkShopFormulas.data.values || [];
  for (let i = 0; i < sheetShopCodes.length; i++) {
    const code = sheetShopCodes[i];
    if (!code) continue;
    const rowFormulas = shopFormulaRows[i] || [];
    for (let j = 0; j < rowFormulas.length; j++) {
      const f = String(rowFormulas[j] || '');
      if (f.startsWith('=') && f.includes('SUMIFS') && !f.includes(`"${code}"`)) {
        const col = colLetter(FIRST_DAY + j);
        console.log(`     ❌ Shop Row ${s1Start + i}, Col ${col}: A="${code}", Formula=${f.substring(0, 70)}`);
        formulaErrors++;
      }
    }
  }

  // Check Section 2: By Category
  const checkCatFormulas = await sheets.spreadsheets.values.get({
    spreadsheetId: SHEET_ID, range: `'${tabName}'!A${catStart}:${colLetter(LAST_DAY)}${catOverallRow}`, valueRenderOption: 'FORMULA'
  });
  const catFormulaRows = checkCatFormulas.data.values || [];
  for (let i = 0; i < catFormulaRows.length; i++) {
    const row = catFormulaRows[i];
    const catName = String(row[0] || '').trim();
    if (!catName) continue;
    for (let j = FIRST_DAY; j <= LAST_DAY; j++) {
      const f = String(row[j] || '');
      if (f.startsWith('=') && f.includes('SUMIFS') && !f.includes(`"${catName}"`)) {
        const col = colLetter(j);
        console.log(`     ❌ Cat Row ${catStart + i}, Col ${col}: A="${catName}", Formula=${f.substring(0, 70)}`);
        formulaErrors++;
      }
    }
  }

  // Check Section 3: By AM
  const checkAMRows = await sheets.spreadsheets.values.get({
    spreadsheetId: SHEET_ID, range: `'${tabName}'!A${amStart}:B${amEnd}`, valueRenderOption: 'FORMATTED_VALUE'
  });
  const sheetAMDM = (checkAMRows.data.values || []).map(r => ({
    dm: String(r[0] || '').trim(), am: String(r[1] || '').trim()
  }));
  const checkAMFormulas = await sheets.spreadsheets.values.get({
    spreadsheetId: SHEET_ID, range: `'${tabName}'!${firstDayCol}${amStart}:${colLetter(LAST_DAY)}${amEnd}`, valueRenderOption: 'FORMULA'
  });
  const amFormulaRows = checkAMFormulas.data.values || [];
  for (let i = 0; i < sheetAMDM.length; i++) {
    const { dm, am } = sheetAMDM[i];
    if (!dm || !am) continue;
    const rowFormulas = amFormulaRows[i] || [];
    for (let j = 0; j < rowFormulas.length; j++) {
      const f = String(rowFormulas[j] || '');
      if (f.startsWith('=') && f.includes('SUMIFS') && (!f.includes(`"${dm}"`) || !f.includes(`"${am}"`))) {
        const col = colLetter(FIRST_DAY + j);
        console.log(`     ❌ AM Row ${amStart + i}, Col ${col}: DM="${dm}" AM="${am}", Formula=${f.substring(0, 80)}`);
        formulaErrors++;
      }
    }
  }

  if (formulaErrors > 0) {
    console.log(`   ⚠️  Found ${formulaErrors} formula mismatch(es)! Please investigate.`);
  } else {
    console.log(`   ✅ All SUMIFS formulas match their row identifiers.`);
  }

  // ==================== FORMAT ====================
  if (isFirstRun) {
    console.log(`   Formatting...`);
    const sp2 = await sheets.spreadsheets.get({ spreadsheetId: SHEET_ID });
    const sheet = sp2.data.sheets.find(s => s.properties.title === tabName);
    if (sheet) {
      const gid = sheet.properties.sheetId;
      const dkBlue = { red: 0.15, green: 0.35, blue: 0.65 };
      const ltBlue = { red: 0.85, green: 0.90, blue: 0.95 };
      const teal = { red: 0.10, green: 0.50, blue: 0.45 };
      const lastCol = CHG_PCT + 1;

      await sheets.spreadsheets.batchUpdate({
        spreadsheetId: SHEET_ID,
        resource: { requests: [
          { updateSheetProperties: { properties: { sheetId: gid, gridProperties: { frozenRowCount: 5, frozenColumnCount: LEFT } }, fields: 'gridProperties.frozenRowCount,gridProperties.frozenColumnCount' }},
          // Row 3: date format for daily columns (L to AP)
          { repeatCell: { range: { sheetId: gid, startRowIndex: 2, endRowIndex: 3, startColumnIndex: FIRST_DAY, endColumnIndex: LAST_DAY + 1 }, cell: { userEnteredFormat: { numberFormat: { type: 'DATE', pattern: 'yyyy/m/d' } } }, fields: 'userEnteredFormat.numberFormat' }},
          { repeatCell: { range: { sheetId: gid, startRowIndex: 0, endRowIndex: 2, startColumnIndex: 0, endColumnIndex: LEFT }, cell: { userEnteredFormat: { textFormat: { bold: true, fontSize: 12, foregroundColor: { red:1, green:1, blue:1 } }, backgroundColor: dkBlue } }, fields: 'userEnteredFormat(textFormat,backgroundColor)' }},
          { repeatCell: { range: { sheetId: gid, startRowIndex: 2, endRowIndex: 5, startColumnIndex: 0, endColumnIndex: lastCol }, cell: { userEnteredFormat: { textFormat: { bold: true }, backgroundColor: ltBlue } }, fields: 'userEnteredFormat(textFormat,backgroundColor)' }},
          { repeatCell: { range: { sheetId: gid, startRowIndex: 5, endRowIndex: amEnd + 1, startColumnIndex: 6, endColumnIndex: 8 }, cell: { userEnteredFormat: { numberFormat: { type: 'NUMBER', pattern: '#,##0.00' } } }, fields: 'userEnteredFormat.numberFormat' }},
          { repeatCell: { range: { sheetId: gid, startRowIndex: 5, endRowIndex: amEnd + 1, startColumnIndex: 8, endColumnIndex: 11 }, cell: { userEnteredFormat: { numberFormat: { type: 'PERCENT', pattern: '0.00%' } } }, fields: 'userEnteredFormat.numberFormat' }},
          { repeatCell: { range: { sheetId: gid, startRowIndex: 3, endRowIndex: amEnd + 1, startColumnIndex: FIRST_DAY, endColumnIndex: MTD }, cell: { userEnteredFormat: { numberFormat: { type: 'NUMBER', pattern: '#,##0.00' } } }, fields: 'userEnteredFormat.numberFormat' }},
          { repeatCell: { range: { sheetId: gid, startRowIndex: catTitleRow-1, endRowIndex: catTitleRow, startColumnIndex: 0, endColumnIndex: LEFT }, cell: { userEnteredFormat: { textFormat: { bold: true, fontSize: 11, foregroundColor: { red:1, green:1, blue:1 } }, backgroundColor: teal } }, fields: 'userEnteredFormat(textFormat,backgroundColor)' }},
          { repeatCell: { range: { sheetId: gid, startRowIndex: amTitleRow-1, endRowIndex: amTitleRow, startColumnIndex: 0, endColumnIndex: LEFT }, cell: { userEnteredFormat: { textFormat: { bold: true, fontSize: 11, foregroundColor: { red:1, green:1, blue:1 } }, backgroundColor: teal } }, fields: 'userEnteredFormat(textFormat,backgroundColor)' }},
          { repeatCell: { range: { sheetId: gid, startRowIndex: 3, endRowIndex: amEnd + 1, startColumnIndex: CHG, endColumnIndex: CHG + 1 }, cell: { userEnteredFormat: { numberFormat: { type: 'NUMBER', pattern: '#,##0.00' } } }, fields: 'userEnteredFormat.numberFormat' }},
          { repeatCell: { range: { sheetId: gid, startRowIndex: 3, endRowIndex: amEnd + 1, startColumnIndex: CHG_PCT, endColumnIndex: CHG_PCT + 1 }, cell: { userEnteredFormat: { numberFormat: { type: 'PERCENT', pattern: '0.00%' } } }, fields: 'userEnteredFormat.numberFormat' }},
          { addConditionalFormatRule: { rule: { ranges: [{ sheetId: gid, startRowIndex: 3, endRowIndex: amEnd + 1, startColumnIndex: CHG, endColumnIndex: CHG + 1 }], booleanRule: { condition: { type: 'NUMBER_GREATER', values: [{ userEnteredValue: '0' }] }, format: { backgroundColor: { red: 1, green: 0.85, blue: 0.85 }, textFormat: { foregroundColor: { red: 0.8, green: 0, blue: 0 } } } } }, index: 0 }},
          { addConditionalFormatRule: { rule: { ranges: [{ sheetId: gid, startRowIndex: 3, endRowIndex: amEnd + 1, startColumnIndex: CHG, endColumnIndex: CHG + 1 }], booleanRule: { condition: { type: 'NUMBER_LESS', values: [{ userEnteredValue: '0' }] }, format: { backgroundColor: { red: 0.85, green: 0.92, blue: 0.82 }, textFormat: { foregroundColor: { red: 0, green: 0.5, blue: 0 } } } } }, index: 1 }},
          { addConditionalFormatRule: { rule: { ranges: [{ sheetId: gid, startRowIndex: 3, endRowIndex: amEnd + 1, startColumnIndex: CHG_PCT, endColumnIndex: CHG_PCT + 1 }], booleanRule: { condition: { type: 'NUMBER_GREATER', values: [{ userEnteredValue: '0' }] }, format: { backgroundColor: { red: 1, green: 0.85, blue: 0.85 }, textFormat: { foregroundColor: { red: 0.8, green: 0, blue: 0 } } } } }, index: 2 }},
          { addConditionalFormatRule: { rule: { ranges: [{ sheetId: gid, startRowIndex: 3, endRowIndex: amEnd + 1, startColumnIndex: CHG_PCT, endColumnIndex: CHG_PCT + 1 }], booleanRule: { condition: { type: 'NUMBER_LESS', values: [{ userEnteredValue: '0' }] }, format: { backgroundColor: { red: 0.85, green: 0.92, blue: 0.82 }, textFormat: { foregroundColor: { red: 0, green: 0.5, blue: 0 } } } } }, index: 3 }},
        ]}
      });
      console.log(`   Formatted`);
    }
  } else {
    console.log(`   格式化: 跳過 (tab 已存在)`);
  }

  console.log(`   ✅ ${dm} done`);
}

console.log(`\n✅ Step 15 完成 — ${dmList.length} DM daily tabs`);
console.log(`   Sheet: https://docs.google.com/spreadsheets/d/${SHEET_ID}`);
