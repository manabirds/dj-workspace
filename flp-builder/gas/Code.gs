/**
 * FL Studio Project Blueprint Generator (GAS + Gemini API + GitHub)
 *
 * Script Properties に以下を設定してください（コードに直書き禁止）:
 * - GEMINI_API_KEY : Google AI Studio の API キー
 * - GITHUB_TOKEN   : GitHub Personal Access Token (repo 権限)
 * - GITHUB_OWNER   : GitHub ユーザー名または Org 名 (例: "manabirds")
 * - GITHUB_REPO    : リポジトリ名 (例: "dj-workspace")
 * - GITHUB_BRANCH  : 対象ブランチ (省略時は "main")
 */

// 廃止済み gemini-2.5-flash から更新（より複雑な楽曲設計が必要な場合は "gemini-3.8-flash" を指定）
const GEMINI_MODEL = "gemini-3.5-flash-lite";
const GEMINI_THINKING_LEVEL = "LOW";

/**
 * エントリポイント例: スプレッドシートやトリガー、または手動実行から呼び出す
 */
function generateAndCommitTrack(userPrompt, outputSlug) {
  const promptText = userPrompt || "128 BPM, F#m, Melodic Techno のトラック設計。リード・ベース・パッド・ドラム構成で32小節。";
  const slug = outputSlug || "track_" + Utilities.formatDate(new Date(), "Asia/Tokyo", "yyyyMMdd_HHmmss");

  const props = PropertiesService.getScriptProperties();
  const geminiKey = props.getProperty("GEMINI_API_KEY_DSP") || props.getProperty("GEMINI_API_KEY");
  if (!geminiKey) {
    throw new Error("Script Property 'GEMINI_API_KEY_DSP' が未設定です。");
  }

  // GitHub から最新のプロンプト・スキーマ・マニフェストを取得
  const systemPrompt = fetchRepoText_("flp-builder/prompts/system_prompt.md");
  const schema = JSON.parse(fetchRepoText_("flp-builder/schemas/project_schema.json"));
  const samplesManifest = fetchRepoTextOptional_("flp-builder/manifests/samples_manifest.json") || "{}";
  const pluginsManifest = fetchRepoTextOptional_("flp-builder/manifests/plugins_manifest.json") || "{}";

  const fullUserPrompt = [
    "## ユーザー要望",
    promptText,
    "",
    "## 利用可能なローカル素材マニフェスト (samples_manifest.json)",
    "```json",
    samplesManifest,
    "```",
    "",
    "## 利用可能なプラグインマニフェスト (plugins_manifest.json)",
    "```json",
    pluginsManifest,
    "```"
  ].join("\n");

  const projectJson = callGeminiStructured_(geminiKey, systemPrompt, fullUserPrompt, schema);

  // GitHub にコミット
  const targetPath = `flp-builder/projects/${slug}.json`;
  const formatted = JSON.stringify(projectJson, null, 2);
  commitFileToGitHub_(
    targetPath,
    formatted,
    `[gemini] Add FLP blueprint: ${slug}`
  );

  Logger.log("Committed: " + targetPath);
  return projectJson;
}

/**
 * Gemini API (generateContent) を Structured Outputs 付きで呼び出す
 */
function callGeminiStructured_(apiKey, systemInstruction, userPrompt, responseSchema) {
  const url = `https://generativelanguage.googleapis.com/v1beta/models/${GEMINI_MODEL}:generateContent?key=${encodeURIComponent(apiKey)}`;

  const payload = {
    system_instruction: {
      parts: [{ text: systemInstruction }]
    },
    contents: [
      {
        role: "user",
        parts: [{ text: userPrompt }]
      }
    ],
    generationConfig: {
      responseMimeType: "application/json",
      responseSchema: responseSchema,
      temperature: 0.7,
      ...(GEMINI_MODEL.indexOf("gemini-3") === 0
        ? { thinkingConfig: { thinkingLevel: GEMINI_THINKING_LEVEL } }
        : {})
    }
  };

  const res = UrlFetchApp.fetch(url, {
    method: "post",
    contentType: "application/json",
    payload: JSON.stringify(payload),
    muteHttpExceptions: true
  });

  const code = res.getResponseCode();
  const body = res.getContentText();
  if (code < 200 || code >= 300) {
    throw new Error(`Gemini API Error (${code}): ${body}`);
  }

  const parsed = JSON.parse(body);
  if (typeof logGeminiTokenUsage_ === "function") {
    logGeminiTokenUsage_("flp-builder", "generate_blueprint", GEMINI_MODEL, parsed);
  } else if (parsed.usageMetadata) {
    console.log(JSON.stringify({
      event: "gemini_token_usage",
      app: "flp-builder",
      task: "generate_blueprint",
      model: GEMINI_MODEL,
      usageMetadata: parsed.usageMetadata
    }));
  }
  const text = parsed.candidates?.[0]?.content?.parts?.[0]?.text;
  if (!text) {
    throw new Error("Gemini API レスポンスが空です: " + body);
  }
  return JSON.parse(text);
}

/**
 * GitHub Contents API からテキストファイルを取得する
 */
function fetchRepoText_(path) {
  const text = fetchRepoTextOptional_(path);
  if (text === null) {
    throw new Error("GitHub 上にファイルが見つかりません: " + path);
  }
  return text;
}

function fetchRepoTextOptional_(path) {
  const cfg = getGitHubConfig_();
  const url = `https://api.github.com/repos/${cfg.owner}/${cfg.repo}/contents/${encodeURI(path)}?ref=${encodeURIComponent(cfg.branch)}`;
  const res = UrlFetchApp.fetch(url, {
    method: "get",
    headers: {
      Authorization: "Bearer " + cfg.token,
      Accept: "application/vnd.github+json"
    },
    muteHttpExceptions: true
  });

  if (res.getResponseCode() === 404) {
    return null;
  }
  if (res.getResponseCode() >= 300) {
    throw new Error(`GitHub GET Error (${res.getResponseCode()}): ${res.getContentText()}`);
  }

  const data = JSON.parse(res.getContentText());
  const bytes = Utilities.base64Decode(data.content.replace(/\n/g, ""));
  return Utilities.newBlob(bytes).getDataAsString("UTF-8");
}

/**
 * GitHub Contents API でファイルを新規作成または更新する
 */
function commitFileToGitHub_(path, contentText, commitMessage) {
  const cfg = getGitHubConfig_();
  const url = `https://api.github.com/repos/${cfg.owner}/${cfg.repo}/contents/${encodeURI(path)}`;
  const headers = {
    Authorization: "Bearer " + cfg.token,
    Accept: "application/vnd.github+json"
  };

  // 既存ファイルがある場合は sha を取得
  let existingSha = null;
  const getRes = UrlFetchApp.fetch(`${url}?ref=${encodeURIComponent(cfg.branch)}`, {
    method: "get",
    headers: headers,
    muteHttpExceptions: true
  });
  if (getRes.getResponseCode() === 200) {
    existingSha = JSON.parse(getRes.getContentText()).sha;
  }

  const payload = {
    message: commitMessage,
    content: Utilities.base64Encode(Utilities.newBlob(contentText, "text/plain", "utf-8").getBytes()),
    branch: cfg.branch
  };
  if (existingSha) {
    payload.sha = existingSha;
  }

  const putRes = UrlFetchApp.fetch(url, {
    method: "put",
    contentType: "application/json",
    headers: headers,
    payload: JSON.stringify(payload),
    muteHttpExceptions: true
  });

  if (putRes.getResponseCode() >= 300) {
    throw new Error(`GitHub PUT Error (${putRes.getResponseCode()}): ${putRes.getContentText()}`);
  }
}

function getGitHubConfig_() {
  const props = PropertiesService.getScriptProperties();
  const token = props.getProperty("GITHUB_TOKEN");
  const owner = props.getProperty("GITHUB_OWNER");
  const repo = props.getProperty("GITHUB_REPO");
  const branch = props.getProperty("GITHUB_BRANCH") || "main";
  if (!token || !owner || !repo) {
    throw new Error("GITHUB_TOKEN / GITHUB_OWNER / GITHUB_REPO を Script Properties に設定してください。");
  }
  return { token, owner, repo, branch };
}
