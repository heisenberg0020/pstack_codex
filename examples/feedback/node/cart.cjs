const {readFileSync} = require('node:fs');
const total = quantity => 7 * Number(quantity[0]);
if (require.main === module) console.log('$' + total(readFileSync(0, 'utf8').trim()));
module.exports = total;
