import { createApp } from "./app.js";
import { config } from "./config.js";
import { closeDb, initDb } from "./db.js";

async function main() {
  await initDb();
  const app = createApp();
  const server = app.listen(config.port, () => {
    console.log(`[tcmrx-backend] listening on :${config.port}  agent=${config.agentUrl}`);
  });
  const shutdown = async () => {
    server.close();
    await closeDb();
    process.exit(0);
  };
  process.on("SIGINT", shutdown);
  process.on("SIGTERM", shutdown);
}

main().catch((e) => {
  console.error("启动失败：", e);
  process.exit(1);
});
