import { layout, type LayoutIn } from "./layout";

self.onmessage = (e: MessageEvent<{ seq: number; job: LayoutIn }>) => {
  self.postMessage({ seq: e.data.seq, out: layout(e.data.job) });
};
