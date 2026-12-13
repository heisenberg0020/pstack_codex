const http = require("node:http");
const total = require("./src/calc.cjs");
http.createServer((req,res) => {
  res.setHeader("Content-Type", "text/html");
  res.end('<button onclick="this.textContent=\'Sum ' + total("12,3") + '\'">Compute</button>');
}).listen(Number(process.env.PORT), '127.0.0.1');
