const total = require("./calc.cjs");
console.log(total(require("node:fs").readFileSync(0,"utf8").trim()));
