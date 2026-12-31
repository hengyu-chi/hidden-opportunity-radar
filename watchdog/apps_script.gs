/**
 * Hidden Opportunity Radar：Google Apps Script 觸發與 Email 提醒（選用）。
 *
 * trigger()：約 08:47 請 GitHub 啟動 daily-radar。GitHub 自己的 10:17 排程是備援。
 * check()  ：約 11:30 讀取公開的 data/status.json，今天還沒成功就寄 Email 給自己。
 *
 * Token 只放在「專案設定 → 指令碼屬性」的 GH_DISPATCH_TOKEN，不要寫進程式碼，也不要共用這個專案。
 * 這裡不需要、也不應該放 Slack Webhook。安裝步驟與 Token 權限見 README。
 */
const REPO = "hengyu-chi/hidden-opportunity-radar";
const TZ = "Asia/Taipei";
const APP = "hidden-opportunity-radar";
const WORKFLOW_API = "https://api.github.com/repos/" + REPO + "/actions/workflows/daily.yml";
const STATUS_URL = "https://raw.githubusercontent.com/" + REPO + "/main/data/status.json";
const day = ms => Number.isFinite(ms) ? Utilities.formatDate(new Date(ms), TZ, "yyyy-MM-dd") : ""; // 無效日期視為最早

/** 只需手動執行一次；重複執行不會產生多餘的觸發器。不會啟動每日任務，也不會寄信。 */
function install() {
  const code = github("get", WORKFLOW_API);
  if (code !== 200) throw new Error("無法讀取 daily-radar（" + code + "）：" + advice(code));
  ScriptApp.getProjectTriggers().filter(t => ["trigger", "check"].includes(t.getHandlerFunction())).forEach(t => ScriptApp.deleteTrigger(t));
  const daily = (name, hour, minute) => ScriptApp.newTrigger(name).timeBased().atHour(hour).nearMinute(minute).everyDays(1).inTimezone(TZ).create();
  daily("trigger", 8, 47);
  daily("check", 11, 30);
}

/** 啟動每日任務。重複觸發也安全：GitHub 端每天只會成功執行一次，且這裡固定不使用 force。 */
function trigger() {
  let code;
  for (let i = 0; i < 3; i++) {
    if (i) Utilities.sleep(5000 * i);
    code = github("post", WORKFLOW_API + "/dispatches", {ref: "main"});
    if (code >= 200 && code < 300) return;
    if (code !== "NETWORK_ERROR" && code !== 429 && !(code >= 500)) break; // 只重試暫時性錯誤
  }
  mail("🟡 WARNING", "GAS 無法啟動每日任務",
    "結果代碼：" + code + "\n影響：今天改由 GitHub 的 10:17 備援排程執行\n建議：" + advice(code));
}

/** 回傳 HTTP 狀態碼或固定代碼。不記錄 Token、回應內容或原始錯誤訊息。 */
function github(method, url, body) {
  const token = (PropertiesService.getScriptProperties().getProperty("GH_DISPATCH_TOKEN") || "").trim();
  if (!token) return "NO_TOKEN";
  const options = {method, muteHttpExceptions: true, followRedirects: false, // 不轉址，避免 Token 送到其他網站
    headers: {Authorization: "Bearer " + token, Accept: "application/vnd.github+json"}};
  if (body) Object.assign(options, {contentType: "application/json", payload: JSON.stringify(body)});
  try {
    return UrlFetchApp.fetch(url, options).getResponseCode();
  } catch (e) {
    return "NETWORK_ERROR";
  }
}

function advice(code) {
  return {
    NO_TOKEN: "到專案設定的指令碼屬性新增 GH_DISPATCH_TOKEN",
    401: "Token 已到期或撤銷，請建立新的 Token 並更新指令碼屬性",
    403: "確認 Token 的 Actions 權限是 Read and write",
    404: "確認 Token 有選取這個 Repository，且 daily.yml 存在",
    422: "確認 daily-radar 沒有被停用，且預設分支是 main",
  }[code] || "可能是 GitHub 或網路暫時異常；若連續多天出現，再查看 GitHub 狀態";
}

function mail(level, title, body) {
  MailApp.sendEmail(Session.getEffectiveUser().getEmail(), level + "｜" + APP + "｜" + title, body);
}

function check() {
  const props = PropertiesService.getScriptProperties();
  let status = {};
  try {
    const r = UrlFetchApp.fetch(STATUS_URL + "?t=" + Date.now(), {muteHttpExceptions: true});
    if (r.getResponseCode() === 200) status = JSON.parse(r.getContentText()) || {};
  } catch (e) {
    console.log("讀取狀態失敗"); // 視為異常，寧可多提醒
  }
  // 以日期判斷；上午 11 點前手動執行時，以昨天為準。
  const lastDay = day(Date.parse(status.last_success_at)), last = lastDay ? status.last_success_at : null;
  const late = lastDay < day(Date.now() - 11 * 3600 * 1000);
  const err = status.active_error || {};
  // 本月額度用完是預期的停止，GitHub 端已通知過。
  if (late && String(err.code).startsWith("MONTHLY_") && day(Date.parse(err.last_at)).slice(0, 7) === day(Date.now()).slice(0, 7)) return;
  const alerted = Number(props.getProperty("alertedAt") || 0);
  if (late && day(alerted) !== day(Date.now())) { // 每天最多寄一次
    mail("🔴 ERROR", "任務未執行或未完成",
      "最後成功時間：" + (last || "無法讀取") + "\n原因：已超過預定時間，每日任務仍未成功完成\n建議：開啟 GitHub Actions 查看 daily-radar 的執行紀錄，並確認排程沒有被停用");
    props.setProperty("alertedAt", String(Date.now()));
  } else if (!late && alerted) {
    mail("🟢 SUCCESS", "已恢復", "最後成功時間：" + last);
    props.deleteProperty("alertedAt");
  }
}
