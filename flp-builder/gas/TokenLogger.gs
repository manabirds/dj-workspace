/**
 * Shared Gemini API Token & JPY Cost Logger for Google Apps Script (GAS).
 *
 * 使い方:
 * 1. このファイル (TokenLogger.gs) を対象 GAS プロジェクトに追加する。
 * 2. Gemini API のレスポンス JSON を受け取った直後に以下を呼ぶ:
 *      logGeminiTokenUsage_('vj-shader-gen', 'generate_shader', model, json, { category: spec.categoryCode });
 * 3. （任意）集計用スプレッドシートへ自動追記したい場合は、
 *    スクリプトプロパティに `TOKEN_LOG_SHEET_ID` を設定する（`TokenLog` シートが自動作成されます）。
 */

const TOKEN_LOGGER_USD_TO_JPY_ = 155.0;

// 2026-12 時点の単価 (USD / 1M tokens)
// ※ gemini-3.8-flash の割引価格 ($0.75/$3.75) は 2026-12-31 まで。2027-01-01 以降は $1.50/$7.50。
const TOKEN_LOGGER_PRICING_USD_ = {
  'gemini-3.5-flash-lite': { input: 0.30, output: 2.50, cached: 0.03 },
  'gemini-3.1-flash-lite': { input: 0.25, output: 1.50, cached: 0.025 },
  'gemini-3.8-flash': { input: 0.75, output: 3.75, cached: 0.075 },
  'gemini-4-hydrogen': { input: 1.50, output: 7.50, cached: 0.15 },
  'gemini-nano-banana-2.1': { input: 1.50, output: 10.00, perImage1k: 0.0336 },
  'gemini-3.1-flash-lite-image': { input: 0.25, output: 1.50, perImage1k: 0.034 }
};

function lookupTokenPricingUsd_(model) {
  const norm = String(model || '').toLowerCase().replace(/^models\//, '');
  if (TOKEN_LOGGER_PRICING_USD_[norm]) {
    return TOKEN_LOGGER_PRICING_USD_[norm];
  }
  const keys = Object.keys(TOKEN_LOGGER_PRICING_USD_);
  for (let i = 0; i < keys.length; i++) {
    if (norm.indexOf(keys[i]) === 0) {
      return TOKEN_LOGGER_PRICING_USD_[keys[i]];
    }
  }
  return TOKEN_LOGGER_PRICING_USD_['gemini-3.5-flash-lite'];
}

/**
 * Gemini REST API のレスポンス JSON からトークン数と推定コストをログ出力し、
 * TOKEN_LOG_SHEET_ID が設定されていればスプレッドシートへも追記する。
 */
function logGeminiTokenUsage_(app, task, model, responseJson, meta, imageCount) {
  const usage = (responseJson && (responseJson.usageMetadata || responseJson.usage)) || {};
  const inputTokens = Number(usage.promptTokenCount || usage.prompt_token_count || 0);
  const outputTokens = Number(usage.candidatesTokenCount || usage.candidates_token_count || 0);
  const cachedTokens = Number(usage.cachedContentTokenCount || usage.cached_content_token_count || 0);
  let thoughtsTokens = Number(usage.thoughtsTokenCount || usage.thoughts_token_count || 0);
  let totalTokens = Number(usage.totalTokenCount || usage.total_token_count || 0);
  if (!totalTokens) {
    totalTokens = inputTokens + outputTokens + thoughtsTokens;
  } else if (!thoughtsTokens && totalTokens > inputTokens + outputTokens) {
    thoughtsTokens = Math.max(0, totalTokens - inputTokens - outputTokens);
  }

  const imgCount = Number(imageCount || 0);
  const p = lookupTokenPricingUsd_(model);
  const billableInput = Math.max(0, inputTokens - cachedTokens);
  const inCost = (billableInput / 1000000) * p.input;
  const cacheCost = (cachedTokens / 1000000) * (p.cached || p.input * 0.1);
  let outCost = ((outputTokens + thoughtsTokens) / 1000000) * p.output;
  if (imgCount > 0 && p.perImage1k) {
    outCost = imgCount * p.perImage1k + (thoughtsTokens / 1000000) * p.output;
  }
  const estUsd = inCost + cacheCost + outCost;
  const estJpy = estUsd * TOKEN_LOGGER_USD_TO_JPY_;

  const timestamp = Utilities.formatDate(new Date(), 'Asia/Tokyo', "yyyy-MM-dd'T'HH:mm:ss+09:00");
  const record = {
    event: 'gemini_token_usage',
    timestamp: timestamp,
    app: app,
    task: task,
    model: model,
    input_tokens: inputTokens,
    output_tokens: outputTokens,
    thoughts_tokens: thoughtsTokens,
    cached_tokens: cachedTokens,
    total_tokens: totalTokens,
    image_count: imgCount,
    est_cost_usd: Number(estUsd.toFixed(6)),
    est_cost_jpy: Number(estJpy.toFixed(4))
  };
  if (meta) {
    record.meta = meta;
  }

  console.log(JSON.stringify(record));

  try {
    const sheetId = PropertiesService.getScriptProperties().getProperty('TOKEN_LOG_SHEET_ID');
    if (sheetId) {
      const ss = SpreadsheetApp.openById(sheetId);
      let sheet = ss.getSheetByName('TokenLog');
      if (!sheet) {
        sheet = ss.insertSheet('TokenLog');
        sheet.appendRow([
          'timestamp', 'app', 'task', 'model',
          'input_tokens', 'output_tokens', 'thoughts_tokens', 'cached_tokens',
          'total_tokens', 'image_count', 'est_cost_usd', 'est_cost_jpy', 'meta'
        ]);
      }
      sheet.appendRow([
        record.timestamp,
        record.app,
        record.task,
        record.model,
        record.input_tokens,
        record.output_tokens,
        record.thoughts_tokens,
        record.cached_tokens,
        record.total_tokens,
        record.image_count,
        record.est_cost_usd,
        record.est_cost_jpy,
        meta ? JSON.stringify(meta) : ''
      ]);
    }
  } catch (err) {
    console.warn('[TokenLogger] Failed to append to sheet: ' + err.message);
  }

  return record;
}
