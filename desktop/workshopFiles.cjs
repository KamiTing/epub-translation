const fs = require('node:fs');
const path = require('node:path');

const MAX_VOLUMES = 128;
const MAX_VISITED = 10000;
const compare = new Intl.Collator('zh-TW', { numeric: true }).compare;

function collectBooks(selections, directory = false) {
  const found = new Set();
  let visited = 0;
  function visit(file, depth) {
    if (++visited > MAX_VISITED || depth > 24) throw Error('資料夾項目或層級過多，請選取較小範圍');
    const stat = fs.lstatSync(file);
    if (stat.isSymbolicLink()) return;
    if (stat.isDirectory() && directory) {
      for (const item of fs.readdirSync(file).sort(compare)) visit(path.join(file, item), depth + 1);
    } else if (stat.isFile() && ['.epub','.txt'].includes(path.extname(file).toLowerCase())) {
      found.add(fs.realpathSync(file));
      if (found.size > MAX_VOLUMES) throw Error('一次最多掃描 128 份 EPUB 或 TXT');
    }
  }
  for (const file of selections) visit(file, 0);
  if (!found.size) throw Error('所選位置沒有可掃描的 EPUB 或 TXT');
  return [...found];
}

module.exports = {collectBooks};
