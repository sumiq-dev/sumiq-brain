// Browser audio utilities for hybrid voice input:
// - 16 kHz mono 16-bit PCM WAV encoding so one universal format works across Antigravity (Gemini),
//   OpenAI `input_audio`, local Whisper/faster-whisper, and browser <audio> playback.
// - Authenticated blob URL caching for inline <audio controls> playback.
// - Capability helper to check whether the active provider/model handles raw audio natively.

import { api, type ProviderInfo, type ThreadOptions } from "./api";

const TARGET_RATE = 16_000;
const audioUrls = new Map<string, Promise<string>>();

/** Whether the active provider/model accepts raw audio input natively without prior transcription. */
export function modelSupportsAudio(providers: ProviderInfo[], options: ThreadOptions | null): boolean {
  if (!options) return false;
  const provider = providers.find((p) => p.name === options.provider);
  if (!provider) return false;
  if (options.model) {
    const model = provider.models.find((m) => m.id === options.model);
    if (model && typeof model.audio === "boolean") return model.audio;
  }
  return Boolean(provider.audio);
}

/** Resample mono Float32 PCM samples from `fromRate` to `toRate` using linear interpolation. */
export function resampleMono(samples: Float32Array, fromRate: number, toRate: number): Float32Array {
  if (fromRate <= 0 || toRate <= 0 || fromRate === toRate || samples.length === 0) return samples;
  const ratio = fromRate / toRate;
  const outLength = Math.max(1, Math.round(samples.length / ratio));
  const out = new Float32Array(outLength);
  for (let i = 0; i < outLength; i++) {
    const pos = i * ratio;
    const lo = Math.floor(pos);
    const hi = Math.min(lo + 1, samples.length - 1);
    const frac = pos - lo;
    out[i] = samples[lo] * (1 - frac) + samples[hi] * frac;
  }
  return out;
}

/** Encode mono Float32 PCM samples (-1..1) into a standard 16-bit PCM WAV Blob. */
export function encodeWav(samples: Float32Array, sampleRate = TARGET_RATE): Blob {
  const numSamples = samples.length;
  const dataSize = numSamples * 2;
  const buffer = new ArrayBuffer(44 + dataSize);
  const view = new DataView(buffer);

  const writeStr = (offset: number, str: string) => {
    for (let i = 0; i < str.length; i++) view.setUint8(offset + i, str.charCodeAt(i));
  };

  writeStr(0, "RIFF");
  view.setUint32(4, 36 + dataSize, true);
  writeStr(8, "WAVE");
  writeStr(12, "fmt ");
  view.setUint32(16, 16, true); // PCM chunk size
  view.setUint16(20, 1, true); // PCM format
  view.setUint16(22, 1, true); // mono
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true); // byte rate
  view.setUint16(32, 2, true); // block align
  view.setUint16(34, 16, true); // bits per sample
  writeStr(36, "data");
  view.setUint32(40, dataSize, true);

  let offset = 44;
  for (let i = 0; i < numSamples; i++) {
    const clamped = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(offset, clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff, true);
    offset += 2;
  }
  return new Blob([buffer], { type: "audio/wav" });
}

/** Decode a recorded browser audio blob and re-encode as 16 kHz mono WAV File. Falls back to original blob on decode errors. */
export async function blobToWavFile(blob: Blob, baseName: string): Promise<File> {
  const Ctx =
    typeof window !== "undefined"
      ? window.AudioContext || (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext
      : undefined;
  if (Ctx) {
    const ctx = new Ctx();
    try {
      const arrayBuf = await blob.arrayBuffer();
      const decoded = await ctx.decodeAudioData(arrayBuf.slice(0));
      const length = decoded.length;
      const mono = new Float32Array(length);
      const channels = decoded.numberOfChannels;
      for (let ch = 0; ch < channels; ch++) {
        const data = decoded.getChannelData(ch);
        for (let i = 0; i < length; i++) mono[i] += data[i] / channels;
      }
      const resampled = resampleMono(mono, decoded.sampleRate, TARGET_RATE);
      const wav = encodeWav(resampled, TARGET_RATE);
      return new File([wav], `${baseName}.wav`, { type: "audio/wav" });
    } catch {
      // Fall back to the browser's recorded container below.
    } finally {
      await ctx.close().catch(() => {});
    }
  }
  const ext = blob.type.includes("ogg") ? "ogg" : blob.type.includes("mp4") ? "m4a" : "webm";
  return new File([blob], `${baseName}.${ext}`, { type: blob.type || "audio/webm" });
}

/** Fetch an attached audio clip with auth headers and return a cached blob URL for <audio controls>. */
export function audioUrl(id: string): Promise<string> {
  let promise = audioUrls.get(id);
  if (!promise) {
    promise = api.audio(id).then((blob) => URL.createObjectURL(blob));
    audioUrls.set(id, promise);
    promise.catch(() => audioUrls.delete(id));
  }
  return promise;
}
