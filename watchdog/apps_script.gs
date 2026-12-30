/**
 * Hidden Opportunity Radar：未執行偵測的 Email 版（選用）。
 * 主要提醒是 GitHub 的 watchdog 排程發送 Slack；這個版本在 Google Apps Script 免費執行，
 * 用來補足 GitHub 整體故障或所有排程被停用時的提醒。
 * 只讀取公開的 data/status.json，異常時寄信給自己；不需要 Slack Webhook 或任何金鑰。
 * 安裝：填好 STATUS_URL → 執行一次 install() → 授權。
 */
const STATUS_URL = "https://raw.githubusercontent.com/你的帳號/hidden-opportunity-radar/main/data/status.json";
const TZ = "Asia/Taipei";
const day = ms => Utilities.formatDate(new Date(ms), TZ, "yyyy-MM-dd");

function install() {
  ScriptApp.getProjectTriggers().forEach(t => ScriptApp.deleteTrigger(t));
  // 08:47 執行 + 2 小時以上寬限，因此在 11 點多檢查。
  ScriptApp.newTrigger("check").timeBased().atHour(11).nearMinute(30).everyDays(1).inTimezone(TZ).create();
  check();
}

function check() {
  const props = PropertiesService.getScriptProperties();
  let last = null;
  try {
    const r = UrlFetchApp.fetch(STATUS_URL + "?t=" + Date.now(), {muteHttpExceptions: true});
    if (r.getResponseCode() === 200) last = JSON.parse(r.getContentText()).last_success_at;
  } catch (e) {
    console.log("讀取狀態失敗"); // 視為異常，寧可多提醒
  }
  // 以日期判斷；上午 11 點前手動執行時，以昨天為準。
  const late = !last || day(new Date(last).getTime()) < day(Date.now() - 11 * 3600 * 1000);
  const alerted = Number(props.getProperty("alertedAt") || 0);
  const to = Session.getEffectiveUser().getEmail();
  if (late && Date.now() - alerted > 23 * 3600 * 1000) {
    MailApp.sendEmail(to, "🔴 ERROR｜hidden-opportunity-radar｜任務未執行或未完成",
      "最後成功時間：" + (last || "無法讀取") + "\n原因：已超過預定時間，每日任務仍未成功完成\n建議：開啟 GitHub Actions 查看 daily-radar 的執行紀錄，並確認排程沒有被停用");
    props.setProperty("alertedAt", String(Date.now()));
  } else if (!late && alerted) {
    MailApp.sendEmail(to, "🟢 SUCCESS｜hidden-opportunity-radar｜已恢復", "最後成功時間：" + last);
    props.deleteProperty("alertedAt");
  }
}
