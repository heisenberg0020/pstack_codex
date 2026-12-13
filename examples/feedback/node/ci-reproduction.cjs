// This regression intentionally fails on the example's original cart.
const { spawnSync } = require('node:child_process');

for (const quantity of [2, 12, 101, 1234]) {
  const { status, stdout, stderr } = spawnSync(process.execPath, [require.resolve('./cart.cjs')], {
    input: quantity + '\n', encoding: 'utf8', timeout: 2500
  });
  if (status !== 0 || stderr) throw new Error('Unexpected cart error for quantity ' + quantity);
  if (stdout !== '$' + 7 * quantity + '\n') {
    if (quantity === 12 && stdout === '$7\n') {
      console.error('::error file=examples/feedback/node/cart.cjs,title=Poteto regression::Unit price $7. For stdin 12 plus newline, got $7, expected $84 and newline. Keep positive integer quantities including 2 printing $14.');
    } else {
      console.error('Incorrect total for quantity ' + quantity);
    }
    process.exit(1);
  }
}
console.log('OK');
