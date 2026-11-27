/**
 * Viral Tasks Community Pulse: a Google Apps Script web app that serves the latest
 * dashboard from GitHub, so the Google Site can show it with Insert > Embed > By URL
 * and never needs new code pasted. The nightly GitHub job rebuilds
 * data/vt_site_embed.html on main; this script fetches it on every page view.
 *
 * Setup (once):
 *   1. script.google.com > New project, paste this file over Code.gs.
 *   2. Project Settings > Script properties > add GITHUB_TOKEN = a fine-grained GitHub
 *      token with read-only "Contents" access to deanned-tf/bran-scan only.
 *   3. Deploy > New deployment > Web app. Execute as: Me. Who has access: anyone in
 *      talentfront.com. Copy the web app URL.
 *   4. In the Site: Insert > Embed > By URL, paste the URL, then Publish.
 */
const REPO = 'deanned-tf/bran-scan';
const FILE = 'data/vt_site_embed.html';

function doGet() {
  const token = PropertiesService.getScriptProperties().getProperty('GITHUB_TOKEN');
  let html;
  if (!token) {
    html = message('Setup isn\'t finished: add the GITHUB_TOKEN script property.');
  } else {
    const res = UrlFetchApp.fetch(
      'https://api.github.com/repos/' + REPO + '/contents/' + FILE + '?ref=main', {
        headers: {
          Authorization: 'Bearer ' + token,
          Accept: 'application/vnd.github.raw',
          'X-GitHub-Api-Version': '2022-11-28',
        },
        muteHttpExceptions: true,
      });
    html = res.getResponseCode() === 200
      ? res.getContentText('UTF-8')
      : message('The dashboard couldn\'t be loaded (GitHub answered ' + res.getResponseCode() +
                '). If this persists, check that the GITHUB_TOKEN hasn\'t expired.');
  }
  return HtmlService.createHtmlOutput(html)
    .setTitle('Viral Tasks Community Pulse')
    .addMetaTag('viewport', 'width=device-width, initial-scale=1')
    .setXFrameOptionsMode(HtmlService.XFrameOptionsMode.ALLOWALL);
}

function message(text) {
  return '<p style="font:15px/1.5 system-ui,sans-serif;padding:24px;color:#2B2019">' + text + '</p>';
}
