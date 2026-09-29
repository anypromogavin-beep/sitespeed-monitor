// Repeat View 测速脚本(browsertime scripting)
// 口径同 WebPageTest 的 Repeat View：同一浏览器先完整打开一次页面预热缓存(不计入结果)，
// 再打开一次并测量，得到热缓存下的 Speed Index 等指标。
// 每个 URL 之间清空缓存和 Cookie，保证每个页面的预热只来自它自己。
// URL 列表读取容器工作目录(/sitespeed.io)下的文件，文件名由环境变量 URL_FILE 指定，默认 urls.txt。

import { readFileSync } from 'node:fs';

export default async function (context, commands) {
  const urlFile = process.env.URL_FILE || 'urls.txt';
  const urls = readFileSync(urlFile, 'utf8')
    .split(/\r?\n/)
    .map(s => s.trim())
    .filter(s => s && !s.startsWith('#'));

  for (const url of urls) {
    await commands.cache.clear();
    // 预热：First View 加载，不测量
    await commands.navigate(url);
    // 先切到空白页，否则录屏起点还残留上一次的页面画面，Speed Index 等视觉指标会算错(同 WebPageTest 做法)
    await commands.navigate('about:blank');
    // 测量：Repeat View 加载
    await commands.measure.start(url);
  }
}
