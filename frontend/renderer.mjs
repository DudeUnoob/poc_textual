// FastAPI owns the public routes. Only accept page models from our parent process.
import { createServer } from "node:http";
import next from "next";

const app = next({ dev: false, hostname: "127.0.0.1" });
const handle = app.getRequestHandler();
process.stdin.on("end", () => process.exit(0)).resume();
await app.prepare();
const server = createServer((req, res) => {
  if (
    !process.env.RENDER_KEY ||
    req.headers.authorization !== process.env.RENDER_KEY ||
    req.method !== "POST"
  ) {
    res.writeHead(403).end();
    return;
  }
  return handle(req, res);
});
server.listen(0, "127.0.0.1", () => {
  process.stdout.write("READY " + server.address().port + "\n");
});
