// A stand-in for a source on the web, for the smoke tests of Python scripts: orders, two to a
// page, for who sends the key. It remembers nothing. Asked for everything (since=0) it has
// five orders; asked for what changed after 5, it has a new one and one that changed; after 7,
// nothing. So a script that remembers where it was gets each row once. Node only.
import { createServer } from "node:http";

const KEY = "smoke-key-Zw9/x+47";
const order = (id, changed, total) => ({ id, changed, total, paid: id % 2 === 0, placed: `2026-01-0${id}` });
const FIRST = [1, 2, 3, 4, 5].map((id) => order(id, id, id * 10));
const LATER = [order(6, 6, 60), order(1, 7, 99.5)];

createServer((request, response) => {
  const url = new URL(request.url ?? "/", "http://fake-api");
  const answer = (status, body) => {
    response.writeHead(status, { "Content-Type": "application/json" });
    response.end(JSON.stringify(body));
  };
  if (url.pathname !== "/orders") return answer(404, { message: "no such thing" });
  if (request.headers.authorization !== `Bearer ${KEY}`) return answer(401, { message: "wrong key" });
  const since = Number(url.searchParams.get("since") ?? 0);
  const page = Number(url.searchParams.get("page") ?? 1);
  const rows = (since === 0 ? FIRST : LATER).filter((row) => row.changed > since);
  return answer(200, rows.slice(2 * page - 2, 2 * page));
}).listen(9800, "0.0.0.0");
