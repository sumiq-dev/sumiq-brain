"use client";

import { useEffect, useState } from "react";
import type { Attachment } from "@/lib/api";
import { audioUrl } from "@/lib/audio";
import { fileSize } from "@/lib/format";
import { fullImage, thumbnail } from "@/lib/images";

/** A file in the message box: being uploaded, uploaded, or refused. */
export type Pending = { key: string; name: string; size: number; file?: Attachment; error?: string };

export const PaperclipIcon = () => (
  <svg viewBox="0 0 16 16" aria-hidden className="icon">
    <path
      d="M13 7.5 7.9 12.6a3 3 0 0 1-4.3-4.2l5.3-5.3a2 2 0 0 1 2.9 2.8L6.6 11.1a1 1 0 0 1-1.5-1.4l4.7-4.6"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.4"
      strokeLinecap="round"
      strokeLinejoin="round"
    />
  </svg>
);

/** What the chip says under the name: the size, or why the model can't read the file. */
export function attachmentNote(file: Attachment): string {
  if (file.kind === "image") return `Image · ${fileSize(file.size)}`;
  if (file.kind === "audio")
    return file.chars > 0 ? `Audio · transcribed · ${fileSize(file.size)}` : `Audio · ${fileSize(file.size)}`;
  if (file.kind === "file") return `${fileSize(file.size)} · no readable text`;
  return fileSize(file.size);
}

/** An authenticated blob URL for an attached audio clip; "failed" when it can't be loaded. */
function useAudioSrc(id: string | undefined): string | "failed" | null {
  const [loaded, setLoaded] = useState<{ id: string; src: string } | null>(null);
  useEffect(() => {
    if (!id) return;
    let current = true;
    audioUrl(id)
      .then((src) => current && setLoaded({ id, src }))
      .catch(() => current && setLoaded({ id, src: "failed" }));
    return () => {
      current = false;
    };
  }, [id]);
  return loaded && loaded.id === id ? loaded.src : null;
}

function AudioPlayer({ id, name }: { id: string; name: string }) {
  const src = useAudioSrc(id);
  if (!src || src === "failed") return null;
  return <audio className="attachment-audio" controls preload="metadata" src={src} aria-label={`Play ${name}`} />;
}

/** The address of an attached image's small version once it is loaded; "failed" when it can't be shown. */
function useThumbnail(id: string | undefined): string | "failed" | null {
  const [loaded, setLoaded] = useState<{ id: string; src: string } | null>(null);
  useEffect(() => {
    if (!id) return;
    let current = true;
    thumbnail(id)
      .then((src) => current && setLoaded({ id, src }))
      .catch(() => current && setLoaded({ id, src: "failed" }));
    return () => {
      current = false;
    };
  }, [id]);
  return loaded && loaded.id === id ? loaded.src : null;
}

/** The files waiting in the message box, each with a way to take it out again. */
export function PendingFiles({ files, onRemove }: { files: Pending[]; onRemove: (key: string) => void }) {
  if (!files.length) return null;
  return (
    <ul className="attachments pending" aria-label="Attached files">
      {files.map((f) => (
        <li
          key={f.key}
          className={`attachment${f.file?.kind === "audio" ? " audio" : ""}${f.error ? " failed" : ""}${!f.file && !f.error ? " uploading" : ""}`}
        >
          {f.file?.kind === "image" && <PendingImage id={f.file.id} />}
          <span className="attachment-name" title={f.name}>
            {f.name}
          </span>
          <span className="attachment-note" role={f.error ? "alert" : undefined}>
            {f.error || (f.file ? attachmentNote(f.file) : "Uploading…")}
          </span>
          {f.file?.kind === "audio" && <AudioPlayer id={f.file.id} name={f.name} />}
          <button className="attachment-remove" aria-label={`Remove ${f.name}`} onClick={() => onRemove(f.key)}>
            ×
          </button>
        </li>
      ))}
    </ul>
  );
}

/** A glimpse of an image in the message box: the name beside it says what it is. */
function PendingImage({ id }: { id: string }) {
  const src = useThumbnail(id);
  if (!src || src === "failed") return null;
  return <img className="attachment-peek" src={src} alt="" />;
}

/** An image that went with a message: shown small, opened whole with a click. */
function SentImage({ file, onOpen }: { file: Attachment; onOpen: () => void }) {
  const src = useThumbnail(file.id);
  if (src === "failed") {
    // Not there any more, or not an image the browser can draw: its name, as for any file.
    return (
      <li className="attachment">
        <span className="attachment-name" title={file.name}>
          {file.name}
        </span>
        <span className="attachment-note">{attachmentNote(file)}</span>
      </li>
    );
  }
  return (
    <li className="attachment image">
      <button className="attachment-image" onClick={onOpen} aria-label={`Open image ${file.name}`} title={file.name}>
        {src ? <img src={src} alt={file.name} /> : <span className="attachment-image-wait" aria-hidden />}
      </button>
    </li>
  );
}

/** One attached image, whole, over the page. A click anywhere or Escape closes it. */
function ImageViewer({ file, onClose }: { file: Attachment; onClose: () => void }) {
  const [src, setSrc] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let current = true;
    fullImage(file.id)
      .then((url) => current && setSrc(url))
      .catch(() => current && setFailed(true));
    return () => {
      current = false;
    };
  }, [file.id]);
  useEffect(() => {
    // Before anything else on the page hears it: Escape closes the image, not what is under it.
    const key = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.preventDefault();
      e.stopPropagation();
      onClose();
    };
    document.addEventListener("keydown", key, true);
    return () => document.removeEventListener("keydown", key, true);
  }, [onClose]);
  return (
    <div className="image-viewer" role="dialog" aria-modal="true" aria-label={file.name} onClick={onClose}>
      <button className="image-viewer-close" aria-label="Close image" autoFocus onClick={onClose}>
        ×
      </button>
      {src && <img src={src} alt={file.name} />}
      {!src && <p className="image-viewer-note">{failed ? "This image can't be shown." : "Loading…"}</p>}
      <p className="image-viewer-name">
        {file.name} · {fileSize(file.size)}
      </p>
    </div>
  );
}

/** The files that went with a message, above its text. Images are shown; other files by name. */
export function AttachedFiles({ files }: { files: Attachment[] }) {
  const [shown, setShown] = useState<Attachment | null>(null);
  return (
    <>
      <ul className="attachments" aria-label="Attached files">
        {files.map((f) =>
          f.kind === "image" ? (
            <SentImage key={f.id} file={f} onOpen={() => setShown(f)} />
          ) : f.kind === "audio" ? (
            <li key={f.id} className="attachment audio">
              <span className="attachment-name" title={f.name}>
                {f.name}
              </span>
              <span className="attachment-note">{attachmentNote(f)}</span>
              <AudioPlayer id={f.id} name={f.name} />
            </li>
          ) : (
            <li key={f.id} className="attachment">
              <span className="attachment-name" title={f.name}>
                {f.name}
              </span>
              <span className="attachment-note">{attachmentNote(f)}</span>
            </li>
          ),
        )}
      </ul>
      {shown && <ImageViewer file={shown} onClose={() => setShown(null)} />}
    </>
  );
}
