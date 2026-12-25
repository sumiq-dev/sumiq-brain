"use client";

import { useEffect, useRef, useState } from "react";
import { blobToWavFile } from "@/lib/audio";

type SpeechRecognitionLike = {
  continuous: boolean;
  interimResults: boolean;
  lang: string;
  onresult:
    | ((event: { resultIndex: number; results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }> }) => void)
    | null;
  onerror: (() => void) | null;
  start: () => void;
  stop: () => void;
};

type SpeechRecognitionCtor = new () => SpeechRecognitionLike;

function getSpeechRecognition(): SpeechRecognitionCtor | null {
  if (typeof window === "undefined") return null;
  const w = window as unknown as {
    SpeechRecognition?: SpeechRecognitionCtor;
    webkitSpeechRecognition?: SpeechRecognitionCtor;
  };
  return w.SpeechRecognition || w.webkitSpeechRecognition || null;
}

function voiceBaseName(): string {
  const d = new Date();
  const pad = (n: number) => String(n).padStart(2, "0");
  return `voice-${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}-${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}`;
}

function formatClock(seconds: number): string {
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return `${m}:${String(s).padStart(2, "0")}`;
}

export const MicIcon = () => (
  <svg viewBox="0 0 16 16" aria-hidden className="icon">
    <rect x="5.5" y="2" width="5" height="8" rx="2.5" fill="none" stroke="currentColor" strokeWidth="1.4" />
    <path
      d="M3.2 7.8a4.8 4.8 0 0 0 9.6 0M8 12.6v2M5.5 14.6h5"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.4"
      strokeLinecap="round"
    />
  </svg>
);

/**
 * Hybrid voice input button for the chat composer:
 * - On audio-capable models (Antigravity Gemini, OpenAI/local audio models), records a 16 kHz WAV clip
 *   and attaches it natively.
 * - On text-only models (Claude, Codex, text-only local), runs browser SpeechRecognition live dictation
 *   when available and falls back to uploading the WAV clip for server-side Whisper transcription.
 */
export function VoiceInput({
  nativeAudio,
  disabled,
  onAudioFile,
  onTranscript,
  onFail,
}: {
  nativeAudio: boolean;
  disabled: boolean;
  onAudioFile: (file: File) => void;
  onTranscript: (text: string) => void;
  onFail: (e: unknown) => void;
}) {
  const [recording, setRecording] = useState(false);
  const [busy, setBusy] = useState(false);
  const [seconds, setSeconds] = useState(0);

  const recorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const speechRef = useRef<SpeechRecognitionLike | null>(null);
  const spokenRef = useRef<string[]>([]);
  const interimRef = useRef<string>("");
  const nativeAtStartRef = useRef<boolean>(nativeAudio);

  useEffect(() => {
    if (!recording) return;
    setSeconds(0);
    const id = setInterval(() => setSeconds((s) => s + 1), 1000);
    return () => clearInterval(id);
  }, [recording]);

  useEffect(() => {
    return () => {
      try {
        speechRef.current?.stop();
      } catch {
        // ignore
      }
      streamRef.current?.getTracks().forEach((t) => t.stop());
    };
  }, []);

  const start = async () => {
    if (recording || busy || disabled) return;
    if (typeof navigator === "undefined" || !navigator.mediaDevices?.getUserMedia) {
      onFail(new Error("Microphone recording is not available in this browser."));
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;
      chunksRef.current = [];
      spokenRef.current = [];
      interimRef.current = "";
      nativeAtStartRef.current = nativeAudio;

      const mimeType =
        typeof MediaRecorder !== "undefined" && MediaRecorder.isTypeSupported("audio/webm;codecs=opus")
          ? "audio/webm;codecs=opus"
          : typeof MediaRecorder !== "undefined" && MediaRecorder.isTypeSupported("audio/ogg;codecs=opus")
            ? "audio/ogg;codecs=opus"
            : undefined;
      const recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
      recorderRef.current = recorder;

      recorder.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0) chunksRef.current.push(ev.data);
      };

      recorder.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        streamRef.current = null;
        recorderRef.current = null;

        const transcript = [...spokenRef.current, interimRef.current].join(" ").replace(/\s+/g, " ").trim();
        if (!nativeAtStartRef.current && transcript) {
          onTranscript(transcript);
          setBusy(false);
          return;
        }

        const raw = new Blob(chunksRef.current, { type: recorder.mimeType || "audio/webm" });
        chunksRef.current = [];
        if (raw.size === 0) {
          setBusy(false);
          return;
        }
        try {
          const wav = await blobToWavFile(raw, voiceBaseName());
          onAudioFile(wav);
        } catch (e) {
          onFail(e);
        } finally {
          setBusy(false);
        }
      };

      if (!nativeAudio) {
        const SpeechCtor = getSpeechRecognition();
        if (SpeechCtor) {
          try {
            const sr = new SpeechCtor();
            sr.continuous = true;
            sr.interimResults = true;
            sr.lang = navigator.language || "en-US";
            sr.onresult = (ev) => {
              let interim = "";
              for (let i = ev.resultIndex; i < ev.results.length; i++) {
                const res = ev.results[i];
                const part = (res[0]?.transcript || "").trim();
                if (!part) continue;
                if (res.isFinal) spokenRef.current.push(part);
                else interim += (interim ? " " : "") + part;
              }
              interimRef.current = interim;
            };
            sr.onerror = () => {
              // Silent fallback: MediaRecorder audio clip will still upload on stop.
            };
            sr.start();
            speechRef.current = sr;
          } catch {
            speechRef.current = null;
          }
        }
      }

      recorder.start();
      setRecording(true);
    } catch (e) {
      streamRef.current?.getTracks().forEach((t) => t.stop());
      streamRef.current = null;
      onFail(e instanceof Error ? e : new Error("Could not access microphone."));
    }
  };

  const stop = () => {
    if (!recording) return;
    setRecording(false);
    setBusy(true);
    try {
      speechRef.current?.stop();
    } catch {
      // ignore
    }
    speechRef.current = null;
    try {
      recorderRef.current?.stop();
    } catch {
      setBusy(false);
    }
  };

  const modeLabel = nativeAudio
    ? "Record voice message (native audio)"
    : "Record voice message (auto-transcribed for this model)";

  return (
    <button
      type="button"
      className={`attach-button voice-button${recording ? " recording" : ""}`}
      aria-label={recording ? "Stop recording" : modeLabel}
      aria-pressed={recording}
      title={recording ? "Stop recording" : modeLabel}
      disabled={disabled || busy}
      onClick={recording ? stop : start}
    >
      <MicIcon />
      {recording && <span className="voice-timer">{formatClock(seconds)}</span>}
    </button>
  );
}
