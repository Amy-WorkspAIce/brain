import { apiClient, waitHealthy } from "amy-suite-testing/testing";

const url = process.env.AMY_URL ?? "http://127.0.0.1:8550";
const call = apiClient(url);
await waitHealthy(url);

await call("POST", "/api/entries", { title: "Sam Rivera", kind: "person", details: "A friend from the climbing club." });
await call("POST", "/api/entries", { title: "Website relaunch", kind: "project", details: "The new company website, going live in March." });
await call("POST", "/api/entries", { title: "Prefers tea over coffee", kind: "preference", details: "" });
console.log("seeded");
