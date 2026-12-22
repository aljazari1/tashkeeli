/* Background Web Worker for ONNX Runtime Web Arabic Diacritization.
 * Offloads WASM inference from the UI thread and enables OCR + Diacritization pipelining.
 */

const ORT_CDN = "https://cdn.jsdelivr.net/npm/onnxruntime-web@1.20.1/dist/";
const CACHE_NAME = "tashkeeli-assets-v1";

let session = null;
let loadingPromise = null;

async function fetchModelBytes(modelUrl) {
  try {
    if (typeof caches !== "undefined") {
      const cache = await caches.open(CACHE_NAME);
      const hit = await cache.match(modelUrl);
      if (hit && hit.ok) {
        return await hit.arrayBuffer();
      }
      const resp = await fetch(modelUrl);
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      try {
        await cache.put(modelUrl, resp.clone());
      } catch (_) {}
      return await resp.arrayBuffer();
    }
  } catch (_) {}
  const resp = await fetch(modelUrl);
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  return await resp.arrayBuffer();
}

async function ensureSession(modelUrl) {
  if (session) return session;
  if (loadingPromise) return loadingPromise;

  loadingPromise = (async () => {
    importScripts(`${ORT_CDN}ort.min.js`);
    self.ort.env.wasm.wasmPaths = ORT_CDN;
    self.ort.env.wasm.numThreads = 1;
    self.ort.env.wasm.simd = true;

    const bytes = await fetchModelBytes(modelUrl);
    session = await self.ort.InferenceSession.create(bytes, {
      executionProviders: ["wasm"],
      graphOptimizationLevel: "all",
    });
    return session;
  })();

  try {
    return await loadingPromise;
  } catch (err) {
    loadingPromise = null;
    throw err;
  }
}

async function inferChunk(sess, tokenIds) {
  const L = tokenIds.length;
  const srcData = new BigInt64Array(L);
  for (let i = 0; i < L; i++) srcData[i] = BigInt(tokenIds[i]);

  // Chunks never contain <PAD>, so every entry in the attention mask is 1
  const maskData = new Uint8Array(L * L);
  maskData.fill(1);

  const srcTensor = new self.ort.Tensor("int64", srcData, [1, L]);
  const maskTensor = new self.ort.Tensor("bool", maskData, [1, 1, L, L]);
  const results = await sess.run({ src: srcTensor, src_mask: maskTensor });
  const outKey = sess.outputNames[0];
  const logits = results[outKey].data;

  const predIds = new Int32Array(L);
  const predConfs = new Float32Array(L);

  for (let i = 0; i < L; i++) {
    const base = i * 18;
    let maxVal = -1e9;
    let bestIdx = 3;
    for (let c = 3; c < 18; c++) {
      const v = logits[base + c];
      if (v > maxVal) {
        maxVal = v;
        bestIdx = c;
      }
    }
    let sumExp = 0;
    for (let c = 3; c < 18; c++) {
      sumExp += Math.exp(logits[base + c] - maxVal);
    }
    predIds[i] = bestIdx;
    predConfs[i] = 1.0 / (sumExp || 1.0);
  }

  return { predIds, predConfs };
}

self.onmessage = async (event) => {
  const { id, type, modelUrl, tokenIds } = event.data || {};
  try {
    if (type === "init") {
      await ensureSession(modelUrl);
      self.postMessage({ id, ok: true });
    } else if (type === "infer") {
      const sess = await ensureSession(modelUrl);
      const { predIds, predConfs } = await inferChunk(sess, tokenIds);
      self.postMessage(
        { id, ok: true, predIds, predConfs },
        [predIds.buffer, predConfs.buffer]
      );
    }
  } catch (err) {
    self.postMessage({ id, ok: false, error: String(err?.message || err) });
  }
};
