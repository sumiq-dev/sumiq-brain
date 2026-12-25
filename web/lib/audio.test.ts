import { describe, expect, it } from "vitest";
import type { ProviderInfo, ThreadOptions } from "./api";
import { encodeWav, modelSupportsAudio, resampleMono } from "./audio";

const PROVIDERS: ProviderInfo[] = [
  {
    name: "antigravity-subscription",
    kind: "antigravity",
    label: "Antigravity",
    chat: true,
    available: true,
    reason: null,
    audio: true,
    efforts: ["low", "high"],
    models: [
      { id: "gemini-4-neon", label: "Gemini Neon", audio: true },
      { id: "claude-opus-5-5", label: "Claude Opus 5.5", audio: false },
    ],
  },
  {
    name: "claude-subscription",
    kind: "claude_code",
    label: "Claude",
    chat: true,
    available: true,
    reason: null,
    audio: false,
    efforts: [],
    models: [{ id: "opus", label: "Opus", audio: false }],
  },
  {
    name: "local",
    kind: "openai",
    label: "Local",
    chat: true,
    available: true,
    reason: null,
    audio: false,
    efforts: [],
    models: [
      { id: "gemma4:e2b", label: "gemma4:e2b", audio: true },
      { id: "qwen3:1.7b", label: "qwen3:1.7b", audio: false },
    ],
  },
];

const opts = (provider: string, model: string | null): ThreadOptions => ({
  provider,
  model,
  effort: null,
  web: false,
  files: false,
  shell: false,
  access: "ask",
});

describe("modelSupportsAudio", () => {
  it("detects native audio per model and provider", () => {
    expect(modelSupportsAudio(PROVIDERS, opts("antigravity-subscription", "gemini-4-neon"))).toBe(true);
    expect(modelSupportsAudio(PROVIDERS, opts("antigravity-subscription", "claude-opus-5-5"))).toBe(false);
    expect(modelSupportsAudio(PROVIDERS, opts("antigravity-subscription", null))).toBe(true);
    expect(modelSupportsAudio(PROVIDERS, opts("claude-subscription", "opus"))).toBe(false);
    expect(modelSupportsAudio(PROVIDERS, opts("local", "gemma4:e2b"))).toBe(true);
    expect(modelSupportsAudio(PROVIDERS, opts("local", "qwen3:1.7b"))).toBe(false);
    expect(modelSupportsAudio(PROVIDERS, null)).toBe(false);
  });
});

describe("resampleMono & encodeWav", () => {
  it("resamples mono PCM cleanly", () => {
    const src = new Float32Array([0, 0.5, 1, 0.5]);
    const out = resampleMono(src, 32000, 16000);
    expect(out.length).toBe(2);
    expect(out[0]).toBeCloseTo(0, 5);
    expect(out[1]).toBeCloseTo(1, 5);
  });

  it("writes a valid 16-bit mono PCM WAV header and payload", async () => {
    const samples = new Float32Array([0, 0.5, -0.5, 1]);
    const blob = encodeWav(samples, 16000);
    expect(blob.type).toBe("audio/wav");
    expect(blob.size).toBe(44 + samples.length * 2);
    const buf = await blob.arrayBuffer();
    const bytes = new Uint8Array(buf);
    const ascii = (start: number, len: number) => String.fromCharCode(...bytes.slice(start, start + len));
    expect(ascii(0, 4)).toBe("RIFF");
    expect(ascii(8, 4)).toBe("WAVE");
    expect(ascii(12, 4)).toBe("fmt ");
    expect(ascii(36, 4)).toBe("data");
    const view = new DataView(buf);
    expect(view.getUint16(22, true)).toBe(1); // mono
    expect(view.getUint32(24, true)).toBe(16000); // sample rate
    expect(view.getUint16(34, true)).toBe(16); // 16-bit
    expect(view.getUint32(40, true)).toBe(8); // 4 samples * 2 bytes
  });
});
